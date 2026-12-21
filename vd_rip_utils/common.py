"""Shared utilities for vd-rip-utils (SRT I/O, replacement rules, discovery, ffprobe)."""

from __future__ import annotations

import dataclasses
import difflib
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Iterable

VIDEO_EXTENSIONS = {".mkv", ".mp4", ".m4v", ".mov", ".avi", ".webm"}
DEFAULT_MODEL = Path.home() / ".cache" / "whisper-cpp" / "ggml-large-v3-turbo-q5_0.bin"

ISO639_1_TO_2 = {
    "en": "eng",
    "es": "spa",
    "fr": "fra",
    "de": "deu",
    "it": "ita",
    "pt": "por",
    "ja": "jpn",
    "ko": "kor",
    "zh": "zho",
    "ru": "rus",
    "nl": "nld",
    "pl": "pol",
    "sv": "swe",
    "no": "nor",
    "da": "dan",
    "fi": "fin",
    "auto": "und",
}


@dataclasses.dataclass
class SrtCue:
    index: int
    start_sec: float
    end_sec: float
    text: str


@dataclasses.dataclass
class ReplacementRule:
    pattern: re.Pattern[str]
    replacement: str
    min_start_sec: float | None = None
    max_start_sec: float | None = None
    description: str = ""


def fmt_srt_ts(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def parse_srt_ts(ts: str) -> float:
    clean = ts.strip().replace(".", ",")
    h, m, rest = clean.split(":")
    s, ms = rest.split(",")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def parse_srt(path: Path) -> list[SrtCue]:
    """Parse an SRT file into ordered SrtCue objects, preserving exact timestamps."""
    raw = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip()
    if not raw:
        return []
    cues: list[SrtCue] = []
    for block in re.split(r"\n{2,}", raw):
        lines = [line for line in block.split("\n") if line.strip() != ""]
        if len(lines) < 2:
            continue
        ts_idx = 1 if " --> " in lines[1] else (0 if " --> " in lines[0] else -1)
        if ts_idx == -1:
            continue
        st_str, en_str = lines[ts_idx].split(" --> ", 1)
        # Strip optional WebVTT/ASS positioning trailing tokens after end timestamp
        en_str = en_str.strip().split()[0]
        text = "\n".join(lines[ts_idx + 1 :]).strip()
        cues.append(
            SrtCue(
                index=len(cues) + 1,
                start_sec=parse_srt_ts(st_str),
                end_sec=parse_srt_ts(en_str),
                text=text,
            )
        )
    return cues


def write_srt(cues: list[SrtCue], path: Path) -> None:
    """Write SrtCue objects to a cleanly numbered UTF-8 SRT file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for i, cue in enumerate(cues, 1):
            f.write(f"{i}\n{fmt_srt_ts(cue.start_sec)} --> {fmt_srt_ts(cue.end_sec)}\n{cue.text}\n\n")


def apply_edits_preserving_layout(raw_text: str, edit_map: dict[int, str]) -> str:
    """Apply cue text edits (keyed by 1-based cue index) while preserving exact timestamps & layout."""
    if not edit_map:
        return raw_text
    eol = "\r\n" if "\r\n" in raw_text else "\n"
    lines = raw_text.splitlines(keepends=True)
    out: list[str] = []
    n = len(lines)
    i = 0
    cue_num = 0

    while i < n:
        # Preserve blank separator lines verbatim
        if lines[i].strip() == "":
            out.append(lines[i])
            i += 1
            continue

        # Collect non-blank block
        block_start = i
        while i < n and lines[i].strip() != "":
            i += 1
        block = lines[block_start:i]

        ts_idx = -1
        if len(block) >= 2 and " --> " in block[1]:
            ts_idx = 1
        elif " --> " in block[0]:
            ts_idx = 0

        if ts_idx == -1:
            out.extend(block)
            continue

        cue_num += 1
        if cue_num not in edit_map:
            out.extend(block)
            continue

        # Keep index + timestamp lines verbatim, replace only the cue text lines
        out.extend(block[: ts_idx + 1])
        new_lines = edit_map[cue_num].split("\n")
        last_had_eol = block[-1].endswith(("\n", "\r\n"))
        for idx_l, text_line in enumerate(new_lines):
            if idx_l < len(new_lines) - 1 or last_had_eol:
                out.append(text_line + eol)
            else:
                out.append(text_line)

    return "".join(out)


def make_unified_diff(orig_raw: str, new_raw: str, rel_path: Path) -> str:
    """Generate a POSIX unified diff (patch -p1 compatible) between original and updated SRT text."""
    if orig_raw == new_raw:
        return ""
    rel_posix = rel_path.as_posix()
    orig_lines = orig_raw.splitlines(keepends=True)
    new_lines = new_raw.splitlines(keepends=True)
    # Ensure trailing newline for clean GNU patch handling
    if orig_lines and not orig_lines[-1].endswith(("\n", "\r\n")):
        orig_lines[-1] += "\n"
    if new_lines and not new_lines[-1].endswith(("\n", "\r\n")):
        new_lines[-1] += "\n"
    diff_iter = difflib.unified_diff(
        orig_lines,
        new_lines,
        fromfile=f"a/{rel_posix}",
        tofile=f"b/{rel_posix}",
        n=3,
    )
    return "".join(diff_iter)


def load_replacement_rules(path: Path) -> list[ReplacementRule]:
    """Load and validate regex phrase-replacement rules from a JSON file."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        raw_rules = data.get("rules")
        if not isinstance(raw_rules, list):
            raise ValueError(f"{path}: JSON object must contain a 'rules' list")
    elif isinstance(data, list):
        raw_rules = data
    else:
        raise ValueError(f"{path}: expected a JSON object with 'rules' or a JSON list")

    rules: list[ReplacementRule] = []
    for idx, item in enumerate(raw_rules):
        if not isinstance(item, dict) or "pattern" not in item or "replacement" not in item:
            raise ValueError(f"{path}: rule #{idx + 1} must be an object with 'pattern' and 'replacement'")
        flags_val = 0
        flags_str = str(item.get("flags", ""))
        if "i" in flags_str.lower():
            flags_val |= re.IGNORECASE
        if "m" in flags_str.lower():
            flags_val |= re.MULTILINE
        compiled = re.compile(item["pattern"], flags_val)
        min_s = float(item["min_start_sec"]) if item.get("min_start_sec") is not None else None
        max_s = float(item["max_start_sec"]) if item.get("max_start_sec") is not None else None
        rules.append(
            ReplacementRule(
                pattern=compiled,
                replacement=str(item["replacement"]),
                min_start_sec=min_s,
                max_start_sec=max_s,
                description=str(item.get("description", "")),
            )
        )
    return rules


def apply_replacement_rules(text: str, start_sec: float, rules: list[ReplacementRule]) -> str:
    out = text
    for rule in rules:
        if rule.min_start_sec is not None and start_sec < rule.min_start_sec:
            continue
        if rule.max_start_sec is not None and start_sec > rule.max_start_sec:
            continue
        out = rule.pattern.sub(rule.replacement, out)
    # Collapse horizontal spaces per line while preserving intentional multi-line cues
    lines = [re.sub(r"[ \t]{2,}", " ", line).strip() for line in out.split("\n")]
    return "\n".join(line for line in lines if line)


def is_ignored_video(path: Path, backup_suffix: str) -> bool:
    if path.suffix.lower() not in VIDEO_EXTENSIONS:
        return True
    if ".remux.tmp" in path.name:
        return True
    if backup_suffix and path.stem.endswith(backup_suffix):
        return True
    return False


def discover_videos(
    inputs: Iterable[str], *, recursive: bool, backup_suffix: str = "_no-srt"
) -> list[tuple[Path, Path]]:
    """Return sorted list of (absolute_video_path, relative_path) tuples."""
    found: list[tuple[Path, Path]] = []
    seen: set[Path] = set()
    for raw in inputs:
        p = Path(raw).expanduser().resolve()
        if not p.exists():
            raise FileNotFoundError(f"Input path does not exist: {raw}")
        if p.is_file():
            if not is_ignored_video(p, backup_suffix) and p not in seen:
                seen.add(p)
                found.append((p, Path(p.name)))
        elif p.is_dir():
            iterator = p.rglob("*") if recursive else p.iterdir()
            for child in sorted(iterator):
                if child.is_file() and not is_ignored_video(child, backup_suffix):
                    resolved = child.resolve()
                    if resolved not in seen:
                        seen.add(resolved)
                        found.append((resolved, child.relative_to(p)))
    return found


def discover_srts(
    inputs: Iterable[str], *, recursive: bool, backup_suffix: str = ".orig"
) -> list[tuple[Path, Path]]:
    """Return sorted list of (absolute_srt_path, relative_path) tuples."""
    found: list[tuple[Path, Path]] = []
    seen: set[Path] = set()
    for raw in inputs:
        p = Path(raw).expanduser().resolve()
        if not p.exists():
            raise FileNotFoundError(f"Input path does not exist: {raw}")
        if p.is_file():
            if p.suffix.lower() == ".srt" and not (backup_suffix and p.stem.endswith(backup_suffix)):
                if p not in seen:
                    seen.add(p)
                    found.append((p, Path(p.name)))
        elif p.is_dir():
            iterator = p.rglob("*.srt") if recursive else p.glob("*.srt")
            for child in sorted(iterator):
                if not child.is_file():
                    continue
                if backup_suffix and child.stem.endswith(backup_suffix):
                    continue
                resolved = child.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    found.append((resolved, child.relative_to(p)))
    return found


def ffprobe_info(path: Path, *, count_packets: bool = False) -> dict:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-show_chapters",
        "-of",
        "json",
    ]
    if count_packets:
        cmd.append("-count_packets")
    cmd.append(str(path))
    out = subprocess.check_output(cmd, text=True)
    return json.loads(out)


def check_dependencies(binaries: Iterable[str]) -> None:
    missing = [b for b in binaries if shutil.which(b) is None]
    if missing:
        raise RuntimeError(f"Missing required system tools on PATH: {', '.join(missing)}")
