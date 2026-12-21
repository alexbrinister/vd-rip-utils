"""srt-proofread: Conservative ASR subtitle proofreading via deterministic rules + OpenAI-compatible LLM."""

from __future__ import annotations

import argparse
import dataclasses
import difflib
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from . import __version__
from .common import (
    SrtCue,
    apply_edits_preserving_layout,
    apply_replacement_rules,
    discover_srts,
    fmt_srt_ts,
    load_replacement_rules,
    make_unified_diff,
    parse_srt,
    write_srt,
)

SYSTEM_PROMPT = """You are a conservative subtitle proofreader fixing Automatic Speech Recognition (ASR) and OCR errors.

STRICT RULES:
1. Only edit cues with clear phonetic ASR mishearings, proper-noun/character-name misspellings, obvious homophones, or garbled OCR artifacts.
2. NEVER paraphrase, polish grammar, modernize slang, or remove character voice, stuttering, or catchphrases (e.g., keep "Like, zoinks, Scoob!", "gonna", "ain't").
3. NEVER edit cues in the [CONTEXT ONLY] sections—only return edits for cue IDs in the [EDITABLE] section.
4. ALWAYS return the COMPLETE cue text for that cue ID—NEVER return only a changed word/phrase fragment, and NEVER move or copy dialogue from an adjacent cue into this cue ID.
5. Keep every replacement phonetically close to the original words. When in doubt, do NOT edit.
6. Return ONLY a JSON object with this exact schema:
   {"edits": [{"id": <int>, "text": "<corrected complete cue text>", "reason": "<brief reason>"}]}
   If no edits are needed, return: {"edits": []}
"""


RESPONSE_JSON_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "subtitle_proofread_edits",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "edits": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "integer"},
                            "text": {"type": "string"},
                            "reason": {"type": "string"},
                        },
                        "required": ["id", "text", "reason"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["edits"],
            "additionalProperties": False,
        },
    },
}


@dataclasses.dataclass
class ProposedEdit:
    cue_id: int
    start_sec: float
    end_sec: float
    old_text: str
    new_text: str
    reason: str
    source: str  # "rules" or "llm"


def load_context_data(context_path: Path | None, show_name: str | None) -> dict:
    """Load optional show/episode context from a JSON or plain-text file."""
    ctx: dict = {}
    if context_path is not None:
        raw = context_path.read_text(encoding="utf-8")
        if context_path.suffix.lower() == ".json":
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError(f"{context_path}: context JSON must be an object")
            ctx = parsed
        else:
            ctx = {"notes": raw.strip()}
    if show_name:
        ctx["show"] = show_name
    return ctx


def read_nfo_context(srt_path: Path) -> str:
    """Best-effort read of Kodi/tinyMediaManager .nfo metadata next to an SRT (or parent dir)."""
    parts: list[str] = []
    candidates = [
        srt_path.with_suffix(".nfo"),
        srt_path.parent.parent / f"{srt_path.stem}.nfo",
    ]
    for nfo in candidates:
        if nfo.exists():
            try:
                root = ET.parse(nfo).getroot()
                title = (root.findtext("title") or "").strip()
                plot = (root.findtext("plot") or "").strip()
                actors = [
                    (a.findtext("name") or "").strip()
                    for a in root.findall("actor")
                    if (a.findtext("name") or "").strip()
                ]
                if title:
                    parts.append(f"Episode title (from .nfo): {title}")
                if plot:
                    parts.append(f"Episode synopsis (from .nfo): {plot}")
                if actors:
                    parts.append(f"Cast (from .nfo): {', '.join(actors[:15])}")
                break
            except ET.ParseError:
                pass

    for tv_nfo in (srt_path.parent / "tvshow.nfo", srt_path.parent.parent / "tvshow.nfo"):
        if tv_nfo.exists():
            try:
                root = ET.parse(tv_nfo).getroot()
                show_title = (root.findtext("title") or "").strip()
                if show_title:
                    parts.insert(0, f"Series (from tvshow.nfo): {show_title}")
                break
            except ET.ParseError:
                pass
    return "\n".join(parts)


def format_context_block(ctx: dict, srt_path: Path, *, use_nfo: bool) -> str:
    lines: list[str] = []
    if ctx.get("show"):
        lines.append(f"Show: {ctx['show']}")
    if ctx.get("characters"):
        chars = ctx["characters"]
        if isinstance(chars, list):
            lines.append(f"Characters / Proper Nouns: {', '.join(str(c) for c in chars)}")
        else:
            lines.append(f"Characters / Proper Nouns: {chars}")
    if ctx.get("terms"):
        terms = ctx["terms"]
        if isinstance(terms, list):
            lines.append(f"Recurring Terms / Catchphrases: {', '.join(str(t) for t in terms)}")
        else:
            lines.append(f"Recurring Terms / Catchphrases: {terms}")
    if ctx.get("notes"):
        lines.append(f"Notes: {ctx['notes']}")

    episodes = ctx.get("episodes")
    if isinstance(episodes, dict):
        ep_entry = episodes.get(srt_path.stem) or episodes.get(srt_path.name)
        if isinstance(ep_entry, str):
            lines.append(f"Episode info ({srt_path.stem}): {ep_entry}")
        elif isinstance(ep_entry, dict):
            if ep_entry.get("title"):
                lines.append(f"Episode title: {ep_entry['title']}")
            if ep_entry.get("synopsis"):
                lines.append(f"Episode synopsis: {ep_entry['synopsis']}")
            if ep_entry.get("characters"):
                lines.append(f"Guest characters: {', '.join(str(c) for c in ep_entry['characters'])}")

    if use_nfo:
        nfo_text = read_nfo_context(srt_path)
        if nfo_text:
            lines.append(nfo_text)

    return "\n".join(lines).strip()


def _salvage_truncated_edits(raw: str) -> dict | None:
    """Recover complete edit objects from a truncated JSON response (e.g., max_tokens or recitation filter)."""
    m = re.search(r'"edits"\s*:\s*\[', raw)
    if not m:
        return None
    decoder = json.JSONDecoder()
    pos = m.end()
    edits: list[dict] = []
    n = len(raw)
    while pos < n:
        while pos < n and raw[pos] in " \t\r\n,":
            pos += 1
        if pos >= n or raw[pos] == "]":
            break
        if raw[pos] != "{":
            break
        try:
            obj, end_pos = decoder.raw_decode(raw, pos)
        except json.JSONDecodeError:
            break
        if isinstance(obj, dict) and "id" in obj and "text" in obj:
            edits.append(obj)
        pos = end_pos
    return {"edits": edits} if edits else None


def extract_json_object(raw: str) -> dict:
    """Extract a JSON object from an LLM response (handling optional ```json fences and truncation)."""
    s = raw.strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    # Fallback: locate outermost {...}
    first = s.find("{")
    last = s.rfind("}")
    if first != -1 and last > first:
        try:
            obj = json.loads(s[first : last + 1])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    salvaged = _salvage_truncated_edits(s)
    if salvaged is not None:
        return salvaged
    raise ValueError(f"Model did not return a valid JSON object: {raw[:200]!r}")


def call_openai_compatible(
    *,
    api_base: str,
    api_key: str | None,
    model: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float | None,
    timeout: float,
    compat_state: dict | None = None,
    usage_out: dict | None = None,
) -> dict:
    """Send a chat completion request to any OpenAI-compatible HTTP endpoint."""
    url = f"{api_base.rstrip('/')}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    state = compat_state if compat_state is not None else {}

    def _build_payload() -> dict:
        body: dict = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if temperature is not None and not state.get("omit_temperature"):
            body["temperature"] = temperature
        rf_mode = state.get("response_format_mode", "json_schema")
        if rf_mode == "json_schema":
            body["response_format"] = RESPONSE_JSON_SCHEMA
        elif rf_mode == "json_object":
            body["response_format"] = {"type": "json_object"}
        return body

    def _post(body: dict) -> dict:
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    last_parse_err: Exception | None = None
    for parse_attempt in range(2):
        resp_json: dict | None = None
        for _ in range(5):
            payload = _build_payload()
            try:
                resp_json = _post(payload)
                break
            except urllib.error.HTTPError as err:
                body_txt = err.read().decode("utf-8", errors="replace")[:500]
                # Retry cleanly when models/servers reject optional parameters
                if err.code in (400, 422):
                    if "temperature" in payload and "temperature" in body_txt.lower():
                        state["omit_temperature"] = True
                        continue
                    rf_mode = state.get("response_format_mode", "json_schema")
                    if "response_format" in payload and rf_mode == "json_schema":
                        state["response_format_mode"] = "json_object"
                        continue
                    if "response_format" in payload and rf_mode == "json_object":
                        state["response_format_mode"] = "none"
                        continue
                raise RuntimeError(f"HTTP {err.code} from {url}: {body_txt}") from err

        if resp_json is None:
            raise RuntimeError(f"Failed to obtain response from {url}")

        if usage_out is not None:
            u = resp_json.get("usage") or {}
            usage_out["requests"] = usage_out.get("requests", 0) + 1
            usage_out["prompt_tokens"] = usage_out.get("prompt_tokens", 0) + int(u.get("prompt_tokens") or 0)
            usage_out["completion_tokens"] = usage_out.get("completion_tokens", 0) + int(u.get("completion_tokens") or 0)
            usage_out["total_tokens"] = usage_out.get("total_tokens", 0) + int(u.get("total_tokens") or 0)
            p_det = u.get("prompt_tokens_details") or {}
            c_det = u.get("completion_tokens_details") or {}
            usage_out["cached_tokens"] = usage_out.get("cached_tokens", 0) + int(p_det.get("cached_tokens") or 0)
            usage_out["reasoning_tokens"] = usage_out.get("reasoning_tokens", 0) + int(c_det.get("reasoning_tokens") or 0)

        choices = resp_json.get("choices") or []
        if not choices:
            raise RuntimeError(f"Empty choices in response from {url}")
        content = choices[0].get("message", {}).get("content", "")
        try:
            return extract_json_object(content)
        except (ValueError, json.JSONDecodeError) as exc:
            last_parse_err = exc
            if parse_attempt == 0:
                continue
    raise last_parse_err or RuntimeError(f"Failed to parse JSON response from {url}")


def change_ratio(old: str, new: str) -> float:
    """Return fraction of text changed (0.0 = identical, 1.0 = completely different)."""
    return 1.0 - difflib.SequenceMatcher(None, old.lower(), new.lower()).ratio()


def edit_violates_guardrails(orig_text: str, new_text: str, max_change_ratio: float | None) -> bool:
    """Return True if an LLM edit looks like a paraphrase, line-shift, or fragment truncation."""
    if max_change_ratio is None:
        return False
    orig_words = orig_text.split()
    new_words = new_text.split()
    n_orig = len(orig_words)
    n_new = len(new_words)

    # Reject fragment truncation (e.g., returning only 'the warlock Anthos' for an 8-word sentence)
    if n_orig >= 4 and n_new < max(2, int(n_orig * 0.60)):
        return True

    # Reject line-shift expansion (e.g., pulling an entire adjacent sentence into a 1-4 word cue)
    if n_new > max(n_orig + 3, int(n_orig * 1.60)):
        return True

    # Reject high edit distance (allow slightly more slack on 2-3 word cues for single-name fixes)
    ratio = change_ratio(orig_text, new_text)
    if n_orig >= 4 and ratio > max_change_ratio:
        return True
    if 2 <= n_orig <= 3 and ratio > max(max_change_ratio, 0.55):
        return True

    return False


def build_chunk_prompt(
    cues: list[SrtCue],
    start_idx: int,
    end_idx: int,
    overlap: int,
    context_block: str,
) -> str:
    sections: list[str] = []
    if context_block:
        sections.append(f"SHOW & EPISODE CONTEXT:\n{context_block}")

    pre_start = max(0, start_idx - overlap)
    if pre_start < start_idx:
        pre_lines = [f"[{c.index}] {c.text}" for c in cues[pre_start:start_idx]]
        sections.append("[CONTEXT ONLY - DO NOT EDIT]\n" + "\n".join(pre_lines))

    edit_lines = [f"[{c.index}] {c.text}" for c in cues[start_idx:end_idx]]
    sections.append("[EDITABLE - RETURN JSON EDITS ONLY FOR THESE IDS]\n" + "\n".join(edit_lines))

    post_end = min(len(cues), end_idx + overlap)
    if end_idx < post_end:
        post_lines = [f"[{c.index}] {c.text}" for c in cues[end_idx:post_end]]
        sections.append("[CONTEXT ONLY - DO NOT EDIT]\n" + "\n".join(post_lines))

    return "\n\n".join(sections)


def proofread_cues_with_llm(
    cues: list[SrtCue],
    *,
    context_block: str,
    api_base: str,
    api_key: str | None,
    model: str,
    chunk_size: int,
    overlap: int,
    temperature: float | None,
    timeout: float,
    max_change_ratio: float | None,
    compat_state: dict | None = None,
    usage_out: dict | None = None,
) -> tuple[list[ProposedEdit], int]:
    """Run chunked sparse-patch proofreading; returns (proposed_edits, rejected_count)."""
    proposed: list[ProposedEdit] = []
    rejected = 0
    seen_ids: set[int] = set()
    cue_by_id = {c.index: c for c in cues}
    state = compat_state if compat_state is not None else {}

    for start_idx in range(0, len(cues), chunk_size):
        end_idx = min(len(cues), start_idx + chunk_size)
        allowed_ids = {c.index for c in cues[start_idx:end_idx]}
        user_prompt = build_chunk_prompt(cues, start_idx, end_idx, overlap, context_block)

        result = call_openai_compatible(
            api_base=api_base,
            api_key=api_key,
            model=model,
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_prompt,
            temperature=temperature,
            timeout=timeout,
            compat_state=state,
            usage_out=usage_out,
        )
        raw_edits = result.get("edits", [])
        if not isinstance(raw_edits, list):
            continue

        for item in raw_edits:
            if not isinstance(item, dict):
                rejected += 1
                continue
            try:
                cid = int(item["id"])
                new_text = str(item["text"]).strip()
            except (KeyError, TypeError, ValueError):
                rejected += 1
                continue
            reason = str(item.get("reason", "")).strip() or "ASR/OCR correction"

            if cid not in allowed_ids or cid in seen_ids or not new_text:
                rejected += 1
                continue
            orig_cue = cue_by_id[cid]
            if new_text == orig_cue.text:
                continue

            # Guardrail: reject paraphrases, adjacent-line shifts, and fragment truncations
            if edit_violates_guardrails(orig_cue.text, new_text, max_change_ratio):
                rejected += 1
                continue

            seen_ids.add(cid)
            proposed.append(
                ProposedEdit(
                    cue_id=cid,
                    start_sec=orig_cue.start_sec,
                    end_sec=orig_cue.end_sec,
                    old_text=orig_cue.text,
                    new_text=new_text,
                    reason=reason,
                    source="llm",
                )
            )
    return proposed, rejected


def interactive_review(edits: list[ProposedEdit], filename: str) -> list[ProposedEdit]:
    """Prompt user interactively to accept, reject, or hand-edit each proposed change."""
    accepted: list[ProposedEdit] = []
    accept_all = False
    for idx, edit in enumerate(edits, 1):
        if accept_all:
            accepted.append(edit)
            continue
        print(f"\n[{filename} | {idx}/{len(edits)}] Cue #{edit.cue_id} ({fmt_srt_ts(edit.start_sec)}) [{edit.source}]")
        print(f"  - {edit.old_text}")
        print(f"  + {edit.new_text}")
        if edit.reason:
            print(f"  reason: {edit.reason}")
        while True:
            ans = input("  Apply? [y]es / [n]o / [e]dit / [a]ll / [q]uit: ").strip().lower()
            if ans in ("y", "yes", ""):
                accepted.append(edit)
                break
            if ans in ("n", "no"):
                break
            if ans in ("e", "edit"):
                custom = input("  New text: ").strip()
                if custom:
                    accepted.append(dataclasses.replace(edit, new_text=custom, reason="manual edit"))
                break
            if ans in ("a", "all"):
                accept_all = True
                accepted.append(edit)
                break
            if ans in ("q", "quit"):
                return accepted
    return accepted


def print_edits_diff(edits: list[ProposedEdit], label: str, *, stream=None) -> None:
    out = stream if stream is not None else sys.stdout
    if not edits:
        print(f"{label}: no changes proposed.", file=out)
        return
    print(f"--- {label} ({len(edits)} edit(s)) ---", file=out)
    for e in edits:
        print(f"  #{e.cue_id:>3d} [{fmt_srt_ts(e.start_sec)}] ({e.source}: {e.reason})", file=out)
        print(f"    - {e.old_text}", file=out)
        print(f"    + {e.new_text}", file=out)


def parse_dotenv(path: Path) -> dict[str, str]:
    """Parse a standard .env file into a dict without modifying os.environ."""
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if not key:
            continue
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            quote = val[0]
            val = val[1:-1]
            if quote == '"':
                val = val.replace("\\n", "\n").replace('\\"', '"').replace("\\\\", "\\")
        else:
            # Strip inline comments on unquoted values (e.g., KEY=value # comment)
            val = re.sub(r"\s+#.*$", "", val).strip()
        values[key] = val
    return values


def load_dotenv_vars(*, env_file: Path | None = None, enabled: bool = True) -> dict[str, str]:
    """Load variables from .env file(s). Real os.environ always takes precedence over these.

    Search order when env_file is not explicitly provided (later entries override earlier ones):
      1. ~/.config/vd-rip-utils/.env
      2. <repo_root>/.env
      3. ./.env (current working directory)
    """
    if not enabled:
        return {}
    if env_file is not None:
        if not env_file.exists():
            raise FileNotFoundError(f".env file not found: {env_file}")
        return parse_dotenv(env_file)

    repo_root = Path(__file__).resolve().parent.parent
    candidates = [
        Path.home() / ".config" / "vd-rip-utils" / ".env",
        repo_root / ".env",
        Path.cwd() / ".env",
    ]
    merged: dict[str, str] = {}
    seen: set[Path] = set()
    for cand in candidates:
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if resolved in seen or not resolved.is_file():
            continue
        seen.add(resolved)
        merged.update(parse_dotenv(resolved))
    return merged


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="srt-proofread",
        description="Proofread .srt subtitles with deterministic regex rules and/or an OpenAI-compatible LLM (timestamps preserved).",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("inputs", nargs="+", help="One or more .srt files and/or directories.")
    p.add_argument("-r", "--recursive", action="store_true", help="Recursively scan input directories.")

    out_grp = p.add_argument_group("Output & review modes")
    mode = out_grp.add_mutually_exclusive_group(required=True)
    mode.add_argument("--in-place", action="store_true", help="Update .srt files in place (with optional backup).")
    mode.add_argument("-o", "--output-dir", help="Write proofread .srt files to this directory.")
    mode.add_argument(
        "--patch",
        action="store_true",
        help="Write a GNU patch (-p1) compatible POSIX unified diff to stdout (reasons printed to stderr).",
    )
    mode.add_argument("--diff", action="store_true", help="Preview proposed edits as a human-readable summary.")

    out_grp.add_argument(
        "--backup-suffix",
        default=".orig",
        help="Backup suffix in --in-place mode (e.g., E01.orig.srt).",
    )
    out_grp.add_argument("--no-backup", action="store_true", help="Disable backup creation in --in-place mode.")
    out_grp.add_argument("-i", "--interactive", action="store_true", help="Interactively approve/reject each edit.")
    out_grp.add_argument("-q", "--quiet", action="store_true", help="Suppress stderr reason summaries in --patch mode.")
    out_grp.add_argument("--report", default=None, help="Write a JSON audit log of all proposed/applied edits to this path.")

    llm_grp = p.add_argument_group("OpenAI-compatible LLM endpoint")
    llm_grp.add_argument(
        "--api-base",
        default=None,
        help="Base URL of an OpenAI-compatible API (env/.env: SRT_PROOFREAD_API_BASE; fallback: http://localhost:8080/v1).",
    )
    llm_grp.add_argument(
        "--model",
        default=None,
        help="Model name sent to the API endpoint (env/.env: SRT_PROOFREAD_MODEL; fallback: local).",
    )
    llm_grp.add_argument(
        "--api-key-env",
        default="OPENAI_API_KEY",
        help="Environment / .env variable holding the API bearer token (optional for local servers).",
    )
    llm_grp.add_argument(
        "--env-file",
        default=None,
        help="Explicit path to a .env file (default: auto-loads ~/.config/vd-rip-utils/.env, <repo>/.env, ./.env).",
    )
    llm_grp.add_argument(
        "--no-env-file",
        action="store_true",
        help="Disable automatic loading of .env files.",
    )
    llm_grp.add_argument("--chunk-size", type=int, default=60, help="Editable cues per LLM request.")
    llm_grp.add_argument("--overlap", type=int, default=5, help="Read-only context cues before/after each chunk.")
    llm_grp.add_argument("--temperature", type=float, default=0.0, help="Sampling temperature.")
    llm_grp.add_argument("--timeout", type=float, default=120.0, help="HTTP request timeout in seconds.")
    llm_grp.add_argument(
        "--max-change-ratio",
        type=float,
        default=0.50,
        help="Reject LLM edits changing more than this fraction of a cue, plus fragment truncations and adjacent-line expansions.",
    )
    llm_grp.add_argument("--allow-large-edits", action="store_true", help="Disable the --max-change-ratio guardrail.")

    ctx_grp = p.add_argument_group("Context & deterministic rules")
    ctx_grp.add_argument("--replacements", default=None, help="JSON regex ruleset applied in Pass 1 before the LLM.")
    ctx_grp.add_argument(
        "--rules-only",
        action="store_true",
        help="Run Pass 1 (--replacements) only without calling any LLM endpoint.",
    )
    ctx_grp.add_argument(
        "--context",
        default=None,
        help="Path to show/episode context file (.json or .txt) with cast names, terms, and optional episode synopses.",
    )
    ctx_grp.add_argument("--show", default=None, help="Show/movie title hint passed to the LLM.")
    ctx_grp.add_argument(
        "--nfo",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Auto-load Kodi/tinyMediaManager .nfo metadata if present alongside the SRT.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.rules_only and not args.replacements:
        parser.error("--rules-only requires --replacements")

    backup_suffix = "" if args.no_backup else args.backup_suffix
    srts = discover_srts(args.inputs, recursive=args.recursive, backup_suffix=backup_suffix)
    if not srts:
        print("No matching .srt files found.", file=sys.stderr)
        return 1

    rules = load_replacement_rules(Path(args.replacements).expanduser().resolve()) if args.replacements else []
    ctx_data = load_context_data(Path(args.context).expanduser().resolve() if args.context else None, args.show)

    env_file = Path(args.env_file).expanduser().resolve() if args.env_file else None
    dotenv_vars = load_dotenv_vars(env_file=env_file, enabled=not args.no_env_file)

    def _get_env(var_name: str) -> str | None:
        return os.environ.get(var_name) or dotenv_vars.get(var_name)

    api_base = args.api_base or _get_env("SRT_PROOFREAD_API_BASE") or "http://localhost:8080/v1"
    model = args.model or _get_env("SRT_PROOFREAD_MODEL") or "local"
    api_key = _get_env(args.api_key_env)
    max_ratio = None if args.allow_large_edits else args.max_change_ratio

    out_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else None
    report_entries: list[dict] = []
    compat_state: dict = {}
    total_edits = 0
    failed = 0

    for idx, (srt_path, rel_path) in enumerate(srts, 1):
        label = f"[{idx}/{len(srts)}] {rel_path}"
        t_start = time.monotonic()
        file_usage: dict = {}
        try:
            orig_cues = parse_srt(srt_path)
            working_cues = [dataclasses.replace(c) for c in orig_cues]
            edits_for_file: list[ProposedEdit] = []

            # Pass 1: Deterministic JSON regex rules
            if rules:
                for cue in working_cues:
                    updated = apply_replacement_rules(cue.text, cue.start_sec, rules)
                    if updated and updated != cue.text:
                        edits_for_file.append(
                            ProposedEdit(
                                cue_id=cue.index,
                                start_sec=cue.start_sec,
                                end_sec=cue.end_sec,
                                old_text=cue.text,
                                new_text=updated,
                                reason="deterministic rule",
                                source="rules",
                            )
                        )
                        cue.text = updated

            # Pass 2: OpenAI-compatible LLM sparse-patch proofreading
            rejected = 0
            if not args.rules_only:
                ctx_block = format_context_block(ctx_data, srt_path, use_nfo=args.nfo)
                llm_edits, rejected = proofread_cues_with_llm(
                    working_cues,
                    context_block=ctx_block,
                    api_base=api_base,
                    api_key=api_key,
                    model=model,
                    chunk_size=args.chunk_size,
                    overlap=args.overlap,
                    temperature=args.temperature,
                    timeout=args.timeout,
                    max_change_ratio=max_ratio,
                    compat_state=compat_state,
                    usage_out=file_usage,
                )
                edits_for_file.extend(llm_edits)

            # Merge edits on the same cue ID against original text for clean review
            merged_by_id: dict[int, ProposedEdit] = {}
            orig_by_id = {c.index: c for c in orig_cues}
            for e in edits_for_file:
                if e.cue_id in merged_by_id:
                    prev = merged_by_id[e.cue_id]
                    merged_by_id[e.cue_id] = ProposedEdit(
                        cue_id=e.cue_id,
                        start_sec=e.start_sec,
                        end_sec=e.end_sec,
                        old_text=orig_by_id[e.cue_id].text,
                        new_text=e.new_text,
                        reason=f"{prev.reason}; {e.reason}",
                        source=f"{prev.source}+{e.source}",
                    )
                else:
                    merged_by_id[e.cue_id] = e
            final_edits = [
                e for _, e in sorted(merged_by_id.items()) if e.new_text != orig_by_id[e.cue_id].text
            ]

            def _make_report_entry() -> dict:
                entry = {
                    "file": str(srt_path),
                    "model": None if args.rules_only else model,
                    "cue_count": len(orig_cues),
                    "edits": [dataclasses.asdict(e) for e in final_edits],
                    "rejected": rejected,
                    "elapsed_sec": round(time.monotonic() - t_start, 3),
                }
                if file_usage:
                    entry["usage"] = file_usage
                return entry

            if args.diff:
                print_edits_diff(final_edits, label)
                if rejected:
                    print(f"  (guardrails rejected {rejected} invalid/oversized LLM edit(s))")
                if args.report:
                    report_entries.append(_make_report_entry())
                continue

            if args.patch:
                if final_edits:
                    orig_raw = srt_path.read_text(encoding="utf-8-sig")
                    edit_map = {e.cue_id: e.new_text for e in final_edits}
                    new_raw = apply_edits_preserving_layout(orig_raw, edit_map)
                    patch_str = make_unified_diff(orig_raw, new_raw, rel_path)
                    if patch_str:
                        sys.stdout.write(patch_str)
                        sys.stdout.flush()
                if not args.quiet:
                    print_edits_diff(final_edits, label, stream=sys.stderr)
                    if rejected:
                        print(f"  (guardrails rejected {rejected} invalid/oversized LLM edit(s))", file=sys.stderr)
                total_edits += len(final_edits)
                if args.report:
                    report_entries.append(_make_report_entry())
                continue

            if args.interactive and final_edits:
                final_edits = interactive_review(final_edits, str(rel_path))

            # Apply approved edits onto original immutable timestamps
            edit_map = {e.cue_id: e.new_text for e in final_edits}
            out_cues = [
                dataclasses.replace(c, text=edit_map.get(c.index, c.text))
                for c in orig_cues
            ]

            if args.in_place:
                if final_edits:
                    if backup_suffix:
                        backup_path = srt_path.with_name(f"{srt_path.stem}{backup_suffix}{srt_path.suffix}")
                        if not backup_path.exists():
                            shutil.copy2(srt_path, backup_path)
                    write_srt(out_cues, srt_path)
                dest_note = "in-place"
            else:
                assert out_dir is not None
                dst = out_dir / rel_path
                write_srt(out_cues, dst)
                dest_note = str(dst)

            total_edits += len(final_edits)
            rej_note = f", rejected={rejected}" if rejected else ""
            print(f"{label} | applied={len(final_edits)}{rej_note} -> {dest_note}", flush=True)

            if args.report:
                report_entries.append(_make_report_entry())
        except Exception as exc:
            print(f"{label} -> FAILED: {exc}", file=sys.stderr, flush=True)
            failed += 1

    if args.report:
        rep_path = Path(args.report).expanduser().resolve()
        rep_path.parent.mkdir(parents=True, exist_ok=True)
        rep_path.write_text(json.dumps(report_entries, indent=2), encoding="utf-8")
        out_stream = sys.stderr if args.patch else sys.stdout
        print(f"Saved edit report: {rep_path}", file=out_stream)

    if not args.diff and not args.patch:
        print(f"\nDone: {total_edits} total edit(s) applied across {len(srts) - failed}/{len(srts)} file(s).")
    elif args.patch and not args.quiet:
        print(
            f"\nGenerated patch with {total_edits} edit(s) across {len(srts) - failed}/{len(srts)} file(s). "
            f"Apply inside your SRT directory with: patch -p1 < changes.patch",
            file=sys.stderr,
        )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
