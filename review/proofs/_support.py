"""Shared helpers for the review proofs.

How to read a proof
-------------------
Every ``test_<ID>_...`` method asserts the behaviour the tool *should* have, so on
the reviewed commit it FAILS (= the problem is reproduced) and it passes once the
problem is fixed. ``self.control(...)`` checks the experiment itself (the fixture is
valid, the normal case works). A failed control raises ``ControlFailed``, which
unittest reports as an ERROR, never as a FAILURE. So a FAILURE always means "the
finding is real" and an ERROR always means "this proof is broken".

Safety
------
* Nothing here talks to a real provider: LLM traffic goes to a mock on 127.0.0.1.
* HOME and the working directory point at a temp folder, and OPENAI*/SRT_PROOFREAD*/
  LITELLM* variables are removed, so your own keys and .env files are never read.
* All media and subtitles are synthetic.

Set VDRIP_REPO=/path/to/checkout to run the same proofs against another checkout.
"""

from __future__ import annotations

import builtins
import contextlib
import dataclasses
import http.server
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
REPO = Path(os.environ.get("VDRIP_REPO") or Path(__file__).resolve().parents[2]).resolve()
BENCH = REPO / "benchmarks" / "srt-proofread_performance"
sys.path.insert(0, str(REPO))

from vd_rip_utils import common, diff2patch, makesub, muxsub, srt_proofread  # noqa: E402

_PRIVATE_PREFIXES = ("OPENAI", "SRT_PROOFREAD", "LITELLM", "ANTHROPIC", "GEMINI", "META_API")
BELMA_RULES = {"rules": [{"pattern": r"\bBelma\b", "replacement": "Velma"}]}


class ControlFailed(Exception):
    """The experiment is invalid (reported as ERROR, not as a reproduced finding)."""


@dataclasses.dataclass
class Result:
    rc: object
    out: str
    err: str

    @property
    def text(self) -> str:
        return self.out + self.err


def ts(sec: float) -> str:
    ms = round(sec * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def srt(texts: list[str], step: float = 1.0, dur: float = 0.8) -> str:
    return "".join(f"{i}\n{ts((i - 1) * step)} --> {ts((i - 1) * step + dur)}\n{t}\n\n" for i, t in enumerate(texts, 1))


def edits(*pairs: tuple[int, str]) -> dict:
    return {"edits": [{"id": i, "text": t, "reason": "r"} for i, t in pairs]}


class MockLLM:
    """OpenAI-compatible server. ``fn(n, body)`` returns (status, content, finish_reason). Status 0 drops the connection."""

    def __init__(self, fn):
        self.requests: list[tuple[dict, dict]] = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
                outer.requests.append((body, dict(self.headers)))
                status, content, finish = fn(len(outer.requests), body)
                if not status:
                    return
                if status == 200:
                    text = content if content is None or isinstance(content, str) else json.dumps(content)
                    payload = {
                        "choices": [{"message": {"content": text}, "finish_reason": finish}],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                    }
                else:
                    payload = {"error": {"message": content}}
                raw = json.dumps(payload).encode()
                with contextlib.suppress(BrokenPipeError, ConnectionResetError):  # client may be gone
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)

            def log_message(self, *args):
                pass

        self._srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self._srv.server_address[1]}/v1"

    def close(self):
        self._srv.shutdown()
        self._srv.server_close()


class ProofCase(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="vdrip_proof_")
        self.addCleanup(self._td.cleanup)
        self.tmp = Path(self._td.name).resolve()
        (self.tmp / "home").mkdir()
        (self.tmp / "cwd").mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith(_PRIVATE_PREFIXES)}
        env["HOME"] = str(self.tmp / "home")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        old = os.getcwd()
        os.chdir(self.tmp / "cwd")
        self.addCleanup(os.chdir, old)

    # -- experiment validity -------------------------------------------------
    def control(self, ok: object, msg: str) -> None:
        if not ok:
            raise ControlFailed(msg)

    def need(self, *tools: str) -> None:
        missing = [t for t in tools if shutil.which(t) is None]
        if missing:
            self.skipTest(f"needs {', '.join(missing)} on PATH")

    # -- running the tools ---------------------------------------------------
    def cli(self, module, *args, inputs: list[str] | None = None) -> Result:
        """Run a tool's main() in-process with captured output (and scripted input())."""
        out, err = io.StringIO(), io.StringIO()
        answers = iter(inputs or [])
        self.prompts: list[str] = []

        def fake_input(prompt: str = "") -> str:
            self.prompts.append(prompt)
            return next(answers)

        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.object(
            builtins, "input", fake_input
        ):
            try:
                rc = module.main([str(a) for a in args])
            except SystemExit as exc:
                rc = f"SystemExit({exc.code})"
            except (Exception, KeyboardInterrupt) as exc:
                rc = f"{type(exc).__name__}: {exc}"
        return Result(rc, out.getvalue(), err.getvalue())

    def rules_file(self, data: object = None) -> Path:
        p = self.tmp / "rules.json"
        p.write_text(json.dumps(BELMA_RULES if data is None else data), encoding="utf-8")
        return p

    def proofread_rules(self, *args) -> Result:
        """srt-proofread with deterministic rules only (Belma -> Velma)."""
        return self.cli(srt_proofread, *args, "--rules-only", "--replacements", self.rules_file(), "--no-env-file")

    def proofread_llm(self, llm: MockLLM, *args, inputs=None) -> Result:
        return self.cli(srt_proofread, *args, "--api-base", llm.base, "--no-env-file", "--no-nfo", inputs=inputs)

    def llm(self, fn) -> MockLLM:
        server = MockLLM(fn)
        self.addCleanup(server.close)
        return server

    # -- files ---------------------------------------------------------------
    def folder(self, name: str, files: dict[str, str | bytes] | None = None) -> Path:
        d = self.tmp / name
        d.mkdir(parents=True, exist_ok=True)
        for fn, content in (files or {}).items():
            p = d / fn
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        return d

    def isolated_package(self) -> Path:
        """Copy of the tools without the repo's own .env (which may hold a real key)."""
        dst = self.tmp / "pkg"
        if not dst.exists():
            shutil.copytree(REPO / "vd_rip_utils", dst / "vd_rip_utils", ignore=shutil.ignore_patterns("__pycache__"))
        return dst

    def subprocess_cli(self, tool: str, *args, cwd: Path | None = None, env: dict | None = None, **kw):
        code = f"import sys; sys.path.insert(0, {str(self.isolated_package())!r}); from vd_rip_utils import {tool} as t; raise SystemExit(t.main())"
        return subprocess.run(
            [sys.executable, "-c", code, *map(str, args)],
            cwd=cwd or self.tmp / "cwd", env={**os.environ, **(env or {})},
            capture_output=True, text=True, timeout=60, **kw,
        )

    # -- media ---------------------------------------------------------------
    def ff(self, *args) -> None:
        r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-nostdin", *map(str, args)], capture_output=True, text=True)
        self.control(r.returncode == 0, f"could not build the test fixture: {r.stderr[:300]}")

    def video(self, path: Path, *, size="160x120", dur=2, v="libx264", a="aac", langs=(None,), extra=()) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        inputs, maps, meta = [], ["-map", "0:v"], []
        for i, lang in enumerate(langs):
            inputs += ["-f", "lavfi", "-i", f"sine=frequency={440 + 90 * i}:duration={dur}"]
            maps += ["-map", f"{i + 1}:a"]
            if lang:
                meta += [f"-metadata:s:a:{i}", f"language={lang}"]
        speed = ["-preset", "ultrafast"] if v in ("libx264", "libx265") else []
        self.ff("-f", "lavfi", "-i", f"color=c=black:s={size}:r=10:d={dur}", *inputs, *maps, "-c:v", v, *speed,
                "-pix_fmt", "yuv420p", "-c:a", a, *meta, *extra, path)
        return path

    def streams(self, path: Path, kind: str) -> list[dict]:
        return [s for s in common.ffprobe_info(path, count_packets=True)["streams"] if s["codec_type"] == kind]

    def width(self, path: Path) -> int:
        return self.streams(path, "video")[0]["width"]

    def embedded_srt(self, path: Path, index: int = 0) -> str:
        r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", f"0:s:{index}", "-c:s", "copy",
                            "-f", "srt", "-"], capture_output=True, text=True, encoding="utf-8")
        return r.stdout


def add_dolby_vision(mp4: bytes, entry: bytes = b"avc1") -> bytes:
    """Put a Dolby Vision profile 8.1 record (dvvC box) into an MP4 whose moov box comes last."""
    data = bytearray(mp4)

    def path_to(start: int, end: int, *names: bytes) -> list[int] | None:
        while start < end:
            size, name = struct.unpack(">I4s", data[start : start + 8])
            if name == names[0]:
                rest = [] if len(names) == 1 else path_to(start + (16 if name == b"stsd" else 8), start + size, *names[1:])
                if rest is not None:
                    return [start, *rest]
            start += size
        return None

    size_at = lambda pos: struct.unpack(">I", data[pos : pos + 4])[0]
    boxes = path_to(0, len(data), b"moov", b"trak", b"mdia", b"minf", b"stbl", b"stsd", entry)
    if not boxes or boxes[0] + size_at(boxes[0]) != len(data):
        raise ControlFailed("unexpected MP4 layout")
    record = struct.pack(">I4sBBH", 32, b"dvvC", 1, 0, 8 << 9 | 3 << 3 | 0b101) + b"\x10" + bytes(19)
    end = boxes[-1] + size_at(boxes[-1])
    data[end:end] = record
    for pos in boxes:
        data[pos : pos + 4] = struct.pack(">I", size_at(pos) + len(record))
    return bytes(data)


def gnu_patch(folder: Path, patch_text: str, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(["patch", "-p1", "--batch", *extra], cwd=folder, input=patch_text.encode("utf-8"), capture_output=True)
