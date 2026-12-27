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


PASS2_DIFF_SYSTEM_PROMPT = """You are a meticulous second-pass subtitle quality judge auditing edits proposed by an initial ASR proofreader.

For each candidate edit, you are given surrounding read-only context cues, the [ORIGINAL] ASR text, the [PASS1] proposed text, and Pass 1's reason.

DECISION RULES:
1. Return action "keep" if Pass 1 fixed a genuine phonetic ASR/OCR error accurately without dropping words, pulling text from adjacent cues, or altering valid proper nouns/catchphrases/lyrics.
2. Return action "revert" if Pass 1 made a false correction (e.g., changed a valid character/place name, broke a real song lyric or catchphrase, made unnecessary grammar/punctuation churn, or hallucinated unrelated words).
3. Return action "revise" if Pass 1 identified a real error in the cue, but its replacement is flawed (e.g., dropped leading/trailing words, copied words from an adjacent cue, or picked the wrong spelling/word). Provide the COMPLETE corrected cue text in "text".
4. Preserve speaker slang, stuttering, and character voice verbatim. Never move dialogue across cue boundaries.
5. Return ONLY a JSON object matching this exact schema:
   {"decisions": [{"id": <int>, "action": "keep" | "revert" | "revise", "text": "<complete text if revise, else empty string>", "reason": "<brief reason>"}]}
"""

PASS2_DIFF_JSON_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "subtitle_proofread_pass2_decisions",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "decisions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "integer"},
                            "action": {"type": "string", "enum": ["keep", "revert", "revise"]},
                            "text": {"type": "string"},
                            "reason": {"type": "string"},
                        },
                        "required": ["id", "action", "text", "reason"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["decisions"],
            "additionalProperties": False,
        },
    },
}

PASS2_FULL_SYSTEM_PROMPT = """You are a meticulous second-pass subtitle proofreader auditing an entire ASR transcript after an initial proofreader (Pass 1) has already proposed edits.

In the [EDITABLE] section:
- Cues untouched by Pass 1 appear as: [id] <text>
- Cues modified by Pass 1 appear as: [id] ORIGINAL: <original ASR text> | PASS1: <Pass 1 proposed text>

STRICT RULES:
1. Review every Pass 1 edit skeptically:
   - If Pass 1 made a mistake (corrupted a valid proper noun/lyric/catchphrase, dropped words, copied words from an adjacent cue, or did unnecessary stylistic polish), REVERT it by returning an edit for that ID with "text" set to the exact ORIGINAL text.
   - If Pass 1 spotted a real error but its fix is partially wrong, return an edit for that ID with the corrected COMPLETE cue text.
   - If Pass 1's edit is already accurate, do NOT return that ID.
2. Also inspect untouched cues and return edits ONLY for clear phonetic ASR/OCR errors or proper-noun misspellings that Pass 1 missed.
3. NEVER edit cues in [CONTEXT ONLY], NEVER paraphrase or modernize slang/catchphrases, and ALWAYS return the COMPLETE cue text without pulling text from or dropping text into adjacent cues.
4. Return ONLY a JSON object with this exact schema:
   {"edits": [{"id": <int>, "text": "<final complete cue text>", "reason": "<brief reason>"}]}
   If Pass 1's output needs no changes, return: {"edits": []}
"""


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


def _salvage_truncated_array(raw: str, key: str, required_keys: tuple[str, ...]) -> dict | None:
    """Recover complete JSON objects from a truncated array response (e.g., max_tokens or recitation filter)."""
    m = re.search(rf'"{re.escape(key)}"\s*:\s*\[', raw)
    if not m:
        return None
    decoder = json.JSONDecoder()
    pos = m.end()
    items: list[dict] = []
    n = len(raw)
    trunc_id: int | None = None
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
            trunc_id = _extract_truncated_edit_id(raw[pos:])
            break
        if isinstance(obj, dict) and all(k in obj for k in required_keys):
            items.append(obj)
        pos = end_pos
    if not items:
        return None
    out: dict = {key: items}
    if trunc_id is not None:
        out["_truncated_id"] = trunc_id
    return out


def extract_json_object(raw: str, *, salvage_key: str = "edits") -> dict:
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
    req_keys = ("id", "action") if salvage_key == "decisions" else ("id", "text")
    salvaged = _salvage_truncated_array(s, salvage_key, req_keys)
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
    reasoning_effort: str | None = None,
    response_schema: dict | None = None,
    salvage_key: str = "edits",
    compat_state: dict | None = None,
    usage_out: dict | None = None,
) -> dict:
    """Send a chat completion request to any OpenAI-compatible HTTP endpoint."""
    url = f"{api_base.rstrip('/')}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    state = compat_state if compat_state is not None else {}
    schema = response_schema if response_schema is not None else RESPONSE_JSON_SCHEMA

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
        if reasoning_effort and not state.get("omit_reasoning_effort"):
            body["reasoning_effort"] = reasoning_effort
        rf_mode = state.get("response_format_mode", "json_schema")
        if rf_mode == "json_schema":
            body["response_format"] = schema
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
        for _ in range(6):
            payload = _build_payload()
            try:
                resp_json = _post(payload)
                break
            except urllib.error.HTTPError as err:
                body_txt = err.read().decode("utf-8", errors="replace")[:500]
                body_low = body_txt.lower()
                # Retry cleanly when models/servers reject optional parameters
                if err.code in (400, 422):
                    if "temperature" in payload and "temperature" in body_low:
                        state["omit_temperature"] = True
                        continue
                    if "reasoning_effort" in payload and (
                        "reasoning_effort" in body_low or "reasoning" in body_low or "thinking" in body_low
                    ):
                        state["omit_reasoning_effort"] = True
                        print(
                            f"Warning: {model} rejected reasoning_effort={reasoning_effort!r}; retrying without it.",
                            file=sys.stderr,
                        )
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
        finish_reason = choices[0].get("finish_reason")
        content = choices[0].get("message", {}).get("content") or ""
        if not content.strip():
            last_parse_err = RuntimeError(
                f"Empty content from {model} (finish_reason={finish_reason!r}; try smaller --chunk-size or lower --reasoning-effort)"
            )
            if parse_attempt == 0:
                continue
            raise last_parse_err
        try:
            return extract_json_object(content, salvage_key=salvage_key)
        except (ValueError, json.JSONDecodeError) as exc:
            last_parse_err = exc
            # If the provider truncated mid-edit (e.g., copyright recitation filter on a long song cue),
            # raise immediately so the caller can lock the offending cue ID rather than repeating the same failure.
            if _extract_truncated_edit_id(content) is not None or finish_reason in ("content_filter", "recitation"):
                raise
            if parse_attempt == 0:
                continue
    raise last_parse_err or RuntimeError(f"Failed to parse JSON response from {url}")


def _extract_truncated_edit_id(text: str) -> int | None:
    """Return the last cue ID seen in a truncated JSON edit/decision snippet, if any."""
    matches = re.findall(r'"id"\s*:\s*(\d+)', text)
    return int(matches[-1]) if matches else None


def change_ratio(old: str, new: str) -> float:
    """Return fraction of text changed (0.0 = identical, 1.0 = completely different)."""
    return 1.0 - difflib.SequenceMatcher(None, old.lower(), new.lower()).ratio()


def _norm_tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def _contains_subseq(haystack: list[str], needle: list[str]) -> bool:
    if not needle or len(needle) > len(haystack):
        return False
    m = len(needle)
    return any(haystack[i : i + m] == needle for i in range(len(haystack) - m + 1))


def edit_violates_guardrails(
    orig_text: str,
    new_text: str,
    max_change_ratio: float | None,
    *,
    prev_text: str | None = None,
    next_text: str | None = None,
) -> bool:
    """Return True if an LLM edit looks like a paraphrase, boundary copy, edge drop, or fragment truncation."""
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

    orig_toks = _norm_tokens(orig_text)
    new_toks = _norm_tokens(new_text)

    # Reject copying a >=3-word prefix from prev_text or suffix from next_text that wasn't in orig_text
    if len(new_toks) >= len(orig_toks) + 2 and len(new_toks) >= 3:
        if prev_text:
            prev_toks = _norm_tokens(prev_text)
            head = new_toks[:3]
            if _contains_subseq(prev_toks, head) and not _contains_subseq(orig_toks, head):
                return True
        if next_text:
            next_toks = _norm_tokens(next_text)
            tail = new_toks[-3:]
            if _contains_subseq(next_toks, tail) and not _contains_subseq(orig_toks, tail):
                return True

    # Reject dropping >=3 contiguous untouched words from the very start or end of a >=6-word cue
    if len(orig_toks) >= 6 and len(orig_toks) - len(new_toks) >= 3:
        opcodes = difflib.SequenceMatcher(None, orig_toks, new_toks).get_opcodes()
        if opcodes:
            first_tag, i1, i2, j1, j2 = opcodes[0]
            if first_tag == "delete" and i1 == 0 and (i2 - i1) >= 3:
                return True
            last_tag, i1, i2, j1, j2 = opcodes[-1]
            if last_tag == "delete" and i2 == len(orig_toks) and (i2 - i1) >= 3:
                return True

    return False


def build_chunk_prompt(
    cues: list[SrtCue],
    start_idx: int,
    end_idx: int,
    overlap: int,
    context_block: str,
    skip_ids: set[int] | None = None,
) -> str:
    sections: list[str] = []
    if context_block:
        sections.append(f"SHOW & EPISODE CONTEXT:\n{context_block}")

    pre_start = max(0, start_idx - overlap)
    if pre_start < start_idx:
        pre_lines = [f"[{c.index}] {c.text}" for c in cues[pre_start:start_idx]]
        sections.append("[CONTEXT ONLY - DO NOT EDIT]\n" + "\n".join(pre_lines))

    locked = skip_ids or set()
    edit_lines = [
        f"[{c.index}] (LOCKED - DO NOT EDIT) {c.text}" if c.index in locked else f"[{c.index}] {c.text}"
        for c in cues[start_idx:end_idx]
    ]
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
    reasoning_effort: str | None = None,
    compat_state: dict | None = None,
    usage_out: dict | None = None,
) -> tuple[list[ProposedEdit], int]:
    """Run chunked sparse-patch proofreading; returns (proposed_edits, rejected_count)."""
    proposed: list[ProposedEdit] = []
    rejected = 0
    seen_ids: set[int] = set()
    cue_by_id = {c.index: c for c in cues}
    pos_by_id = {c.index: i for i, c in enumerate(cues)}
    state = compat_state if compat_state is not None else {}

    for start_idx in range(0, len(cues), chunk_size):
        end_idx = min(len(cues), start_idx + chunk_size)
        sub_start = start_idx
        skip_ids: set[int] = set()
        for _ in range(4):
            if sub_start >= end_idx:
                break
            allowed_ids = {c.index for c in cues[sub_start:end_idx]}
            user_prompt = build_chunk_prompt(
                cues, sub_start, end_idx, overlap, context_block, skip_ids=skip_ids
            )
            try:
                result = call_openai_compatible(
                    api_base=api_base,
                    api_key=api_key,
                    model=model,
                    system_prompt=SYSTEM_PROMPT,
                    user_prompt=user_prompt,
                    temperature=temperature,
                    timeout=timeout,
                    reasoning_effort=reasoning_effort,
                    compat_state=state,
                    usage_out=usage_out,
                )
            except ValueError as exc:
                bad_id = _extract_truncated_edit_id(str(exc))
                if bad_id is not None and bad_id in allowed_ids and bad_id not in skip_ids:
                    skip_ids.add(bad_id)
                    print(
                        f"Warning: response truncated mid-edit on cue #{bad_id} "
                        f"(likely provider recitation/content filter); retrying chunk with cue #{bad_id} locked.",
                        file=sys.stderr,
                        flush=True,
                    )
                    continue
                raise

            allowed_editable = allowed_ids - skip_ids
            raw_edits = result.get("edits", [])
            if isinstance(raw_edits, list):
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

                    if cid not in allowed_editable or cid in seen_ids or not new_text:
                        rejected += 1
                        continue
                    orig_cue = cue_by_id[cid]
                    if new_text == orig_cue.text:
                        continue

                    pos = pos_by_id[cid]
                    prev_text = cues[pos - 1].text if pos > 0 else None
                    next_text = cues[pos + 1].text if pos + 1 < len(cues) else None

                    # Guardrail: reject paraphrases, adjacent-line shifts/copies, edge drops, and truncations
                    if edit_violates_guardrails(
                        orig_cue.text,
                        new_text,
                        max_change_ratio,
                        prev_text=prev_text,
                        next_text=next_text,
                    ):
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

            trunc_id = result.get("_truncated_id")
            if isinstance(trunc_id, int) and trunc_id in pos_by_id and pos_by_id[trunc_id] + 1 < end_idx:
                next_pos = pos_by_id[trunc_id] + 1
                if next_pos > sub_start:
                    print(
                        f"Warning: response truncated mid-edit on cue #{trunc_id} after salvaging "
                        f"{len(raw_edits) if isinstance(raw_edits, list) else 0} edit(s); "
                        f"continuing chunk from cue #{cues[next_pos].index}.",
                        file=sys.stderr,
                        flush=True,
                    )
                    sub_start = next_pos
                    continue
            break
    return proposed, rejected


def build_pass2_diff_prompt(
    orig_cues: list[SrtCue],
    pos_by_id: dict[int, int],
    batch_edits: list[ProposedEdit],
    context_window: int,
    context_block: str,
) -> str:
    sections: list[str] = []
    if context_block:
        sections.append(f"SHOW & EPISODE CONTEXT:\n{context_block}")

    blocks: list[str] = []
    for edit in batch_edits:
        pos = pos_by_id[edit.cue_id]
        lines = [f"--- CANDIDATE CUE #{edit.cue_id} ---"]
        pre_start = max(0, pos - context_window)
        for c in orig_cues[pre_start:pos]:
            lines.append(f"  [CONTEXT {c.index}] {c.text}")
        lines.append(f"  [ORIGINAL {edit.cue_id}] {edit.old_text}")
        lines.append(f"  [PASS1    {edit.cue_id}] {edit.new_text}")
        lines.append(f"  [PASS1 REASON] {edit.reason}")
        post_end = min(len(orig_cues), pos + 1 + context_window)
        for c in orig_cues[pos + 1 : post_end]:
            lines.append(f"  [CONTEXT {c.index}] {c.text}")
        blocks.append("\n".join(lines))

    sections.append("[CANDIDATE EDITS TO AUDIT]\n" + "\n\n".join(blocks))
    return "\n\n".join(sections)


def review_edits_with_pass2_diff(
    orig_cues: list[SrtCue],
    pass1_edits: list[ProposedEdit],
    *,
    context_block: str,
    api_base: str,
    api_key: str | None,
    model: str,
    chunk_size: int,
    context_window: int,
    temperature: float | None,
    timeout: float,
    max_change_ratio: float | None,
    reasoning_effort: str | None = None,
    compat_state: dict | None = None,
    usage_out: dict | None = None,
) -> tuple[list[ProposedEdit], dict[str, int]]:
    """Pass 2 (diff/judge mode): audit Pass 1's proposed edits with keep/revert/revise decisions."""
    stats = {"kept": 0, "reverted": 0, "revised": 0, "rejected": 0}
    if not pass1_edits:
        return [], stats

    pos_by_id = {c.index: i for i, c in enumerate(orig_cues)}
    orig_by_id = {c.index: c for c in orig_cues}
    state = compat_state if compat_state is not None else {}
    decisions_by_id: dict[int, dict] = {}

    for start_idx in range(0, len(pass1_edits), chunk_size):
        batch = pass1_edits[start_idx : start_idx + chunk_size]
        allowed_ids = {e.cue_id for e in batch}
        user_prompt = build_pass2_diff_prompt(orig_cues, pos_by_id, batch, context_window, context_block)
        result = call_openai_compatible(
            api_base=api_base,
            api_key=api_key,
            model=model,
            system_prompt=PASS2_DIFF_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            temperature=temperature,
            timeout=timeout,
            reasoning_effort=reasoning_effort,
            response_schema=PASS2_DIFF_JSON_SCHEMA,
            salvage_key="decisions",
            compat_state=state,
            usage_out=usage_out,
        )
        raw_decisions = result.get("decisions", [])
        if not isinstance(raw_decisions, list):
            continue
        for item in raw_decisions:
            if not isinstance(item, dict):
                stats["rejected"] += 1
                continue
            try:
                cid = int(item["id"])
                action = str(item["action"]).strip().lower()
            except (KeyError, TypeError, ValueError):
                stats["rejected"] += 1
                continue
            if cid not in allowed_ids or cid in decisions_by_id or action not in ("keep", "revert", "revise"):
                stats["rejected"] += 1
                continue
            decisions_by_id[cid] = {
                "action": action,
                "text": str(item.get("text", "")).strip(),
                "reason": str(item.get("reason", "")).strip(),
            }

    reviewed: list[ProposedEdit] = []
    for edit in pass1_edits:
        dec = decisions_by_id.get(edit.cue_id)
        if dec is None or dec["action"] == "keep":
            stats["kept"] += 1
            reviewed.append(edit)
            continue
        if dec["action"] == "revert":
            stats["reverted"] += 1
            continue
        # action == "revise"
        new_text = dec["text"]
        orig_cue = orig_by_id[edit.cue_id]
        if not new_text or new_text == edit.new_text:
            stats["kept"] += 1
            reviewed.append(edit)
            continue
        if new_text == orig_cue.text:
            stats["reverted"] += 1
            continue
        pos = pos_by_id[edit.cue_id]
        prev_text = orig_cues[pos - 1].text if pos > 0 else None
        next_text = orig_cues[pos + 1].text if pos + 1 < len(orig_cues) else None
        if edit_violates_guardrails(
            orig_cue.text,
            new_text,
            max_change_ratio,
            prev_text=prev_text,
            next_text=next_text,
        ):
            stats["rejected"] += 1
            stats["kept"] += 1
            reviewed.append(edit)
            continue
        stats["revised"] += 1
        p2_reason = dec["reason"] or "pass2 revision"
        reviewed.append(
            dataclasses.replace(
                edit,
                new_text=new_text,
                reason=f"{edit.reason}; pass2: {p2_reason}",
                source=f"{edit.source}+pass2",
            )
        )
    return reviewed, stats


def build_pass2_full_chunk_prompt(
    orig_cues: list[SrtCue],
    pass1_by_id: dict[int, ProposedEdit],
    start_idx: int,
    end_idx: int,
    overlap: int,
    context_block: str,
) -> str:
    sections: list[str] = []
    if context_block:
        sections.append(f"SHOW & EPISODE CONTEXT:\n{context_block}")

    def _fmt_ctx(c: SrtCue) -> str:
        e = pass1_by_id.get(c.index)
        return f"[{c.index}] {e.new_text if e else c.text}"

    def _fmt_edit(c: SrtCue) -> str:
        e = pass1_by_id.get(c.index)
        if e is not None:
            return f"[{c.index}] ORIGINAL: {c.text} | PASS1: {e.new_text}"
        return f"[{c.index}] {c.text}"

    pre_start = max(0, start_idx - overlap)
    if pre_start < start_idx:
        sections.append("[CONTEXT ONLY - DO NOT EDIT]\n" + "\n".join(_fmt_ctx(c) for c in orig_cues[pre_start:start_idx]))

    sections.append(
        "[EDITABLE - RETURN JSON EDITS ONLY FOR CUES THAT NEED REVERTING, REVISING, OR MISSED FIXES]\n"
        + "\n".join(_fmt_edit(c) for c in orig_cues[start_idx:end_idx])
    )

    post_end = min(len(orig_cues), end_idx + overlap)
    if end_idx < post_end:
        sections.append("[CONTEXT ONLY - DO NOT EDIT]\n" + "\n".join(_fmt_ctx(c) for c in orig_cues[end_idx:post_end]))

    return "\n\n".join(sections)


def review_cues_with_pass2_full(
    orig_cues: list[SrtCue],
    pass1_edits: list[ProposedEdit],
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
    reasoning_effort: str | None = None,
    compat_state: dict | None = None,
    usage_out: dict | None = None,
) -> tuple[list[ProposedEdit], dict[str, int]]:
    """Pass 2 (full mode): audit entire episode with Pass 1 diffs inline (revert, revise, or add missed fixes)."""
    stats = {"kept": 0, "reverted": 0, "revised": 0, "added": 0, "rejected": 0}
    pass1_by_id = {e.cue_id: e for e in pass1_edits}
    orig_by_id = {c.index: c for c in orig_cues}
    pos_by_id = {c.index: i for i, c in enumerate(orig_cues)}
    state = compat_state if compat_state is not None else {}

    final_by_id: dict[int, ProposedEdit] = dict(pass1_by_id)
    seen_p2_ids: set[int] = set()

    for start_idx in range(0, len(orig_cues), chunk_size):
        end_idx = min(len(orig_cues), start_idx + chunk_size)
        allowed_ids = {c.index for c in orig_cues[start_idx:end_idx]}
        user_prompt = build_pass2_full_chunk_prompt(orig_cues, pass1_by_id, start_idx, end_idx, overlap, context_block)
        result = call_openai_compatible(
            api_base=api_base,
            api_key=api_key,
            model=model,
            system_prompt=PASS2_FULL_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            temperature=temperature,
            timeout=timeout,
            reasoning_effort=reasoning_effort,
            compat_state=state,
            usage_out=usage_out,
        )
        raw_edits = result.get("edits", [])
        if not isinstance(raw_edits, list):
            continue

        for item in raw_edits:
            if not isinstance(item, dict):
                stats["rejected"] += 1
                continue
            try:
                cid = int(item["id"])
                new_text = str(item["text"]).strip()
            except (KeyError, TypeError, ValueError):
                stats["rejected"] += 1
                continue
            reason = str(item.get("reason", "")).strip() or "pass2 audit"

            if cid not in allowed_ids or cid in seen_p2_ids or not new_text:
                stats["rejected"] += 1
                continue
            orig_cue = orig_by_id[cid]
            p1_edit = pass1_by_id.get(cid)
            current_text = p1_edit.new_text if p1_edit else orig_cue.text
            if new_text == current_text:
                continue

            seen_p2_ids.add(cid)

            # Explicit revert to original ASR text (always allowed without guardrails)
            if new_text == orig_cue.text:
                if cid in final_by_id:
                    del final_by_id[cid]
                    stats["reverted"] += 1
                continue

            pos = pos_by_id[cid]
            prev_text = orig_cues[pos - 1].text if pos > 0 else None
            next_text = orig_cues[pos + 1].text if pos + 1 < len(orig_cues) else None
            if edit_violates_guardrails(
                orig_cue.text,
                new_text,
                max_change_ratio,
                prev_text=prev_text,
                next_text=next_text,
            ):
                stats["rejected"] += 1
                continue

            if p1_edit is not None:
                stats["revised"] += 1
                final_by_id[cid] = dataclasses.replace(
                    p1_edit,
                    new_text=new_text,
                    reason=f"{p1_edit.reason}; pass2: {reason}",
                    source=f"{p1_edit.source}+pass2",
                )
            else:
                stats["added"] += 1
                final_by_id[cid] = ProposedEdit(
                    cue_id=cid,
                    start_sec=orig_cue.start_sec,
                    end_sec=orig_cue.end_sec,
                    old_text=orig_cue.text,
                    new_text=new_text,
                    reason=reason,
                    source="pass2",
                )

    # Count Pass-1 edits that survived unchanged
    for cid, p1_edit in pass1_by_id.items():
        cur = final_by_id.get(cid)
        if cur is not None and cur.new_text == p1_edit.new_text:
            stats["kept"] += 1

    reviewed = [e for _, e in sorted(final_by_id.items())]
    return reviewed, stats


def load_pass1_report(report_path: Path) -> tuple[dict[str, list[dict]], dict[str, list[dict]]]:
    """Load frozen Pass-1 edits from a --report JSON file, indexed by resolved path and basename."""
    raw = json.loads(report_path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"{report_path}: report JSON must be a list of file entries")
    by_full: dict[str, list[dict]] = {}
    by_name: dict[str, list[dict]] = {}
    for entry in raw:
        if not isinstance(entry, dict) or "file" not in entry:
            continue
        edits = entry.get("edits") or []
        if not isinstance(edits, list):
            continue
        fp = str(Path(entry["file"]).expanduser().resolve())
        by_full[fp] = edits
        by_name[Path(entry["file"]).name] = edits
    return by_full, by_name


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
    llm_grp.add_argument(
        "--reasoning-effort",
        default=None,
        help="Optional reasoning_effort sent to reasoning models (e.g., none, minimal, low, medium, high, xhigh, max; env/.env: SRT_PROOFREAD_REASONING_EFFORT).",
    )
    llm_grp.add_argument("--timeout", type=float, default=120.0, help="HTTP request timeout in seconds.")
    llm_grp.add_argument(
        "--max-change-ratio",
        type=float,
        default=0.50,
        help="Reject LLM edits changing more than this fraction of a cue, plus fragment truncations, edge word drops, and adjacent-cue copies.",
    )
    llm_grp.add_argument("--allow-large-edits", action="store_true", help="Disable the --max-change-ratio guardrail.")

    p2_grp = p.add_argument_group("Optional second-pass judge / audit")
    p2_grp.add_argument(
        "--pass2-model",
        default=None,
        help="Model name for an optional second pass to audit Pass 1 edits (env/.env: SRT_PROOFREAD_PASS2_MODEL). Frontier or cross-family models work best as judges.",
    )
    p2_grp.add_argument(
        "--pass2-mode",
        choices=("diff", "full"),
        default="diff",
        help="Pass 2 scope: 'diff' audits only Pass 1's candidate edits with surrounding context (cheap, precision-focused); 'full' audits the whole transcript with Pass 1 diffs inline (precision + recall).",
    )
    p2_grp.add_argument(
        "--pass2-api-base",
        default=None,
        help="OpenAI-compatible base URL for Pass 2 (env/.env: SRT_PROOFREAD_PASS2_API_BASE; defaults to --api-base).",
    )
    p2_grp.add_argument(
        "--pass2-api-key-env",
        default=None,
        help="Environment / .env variable holding Pass 2's API bearer token (defaults to --api-key-env).",
    )
    p2_grp.add_argument(
        "--pass2-reasoning-effort",
        default=None,
        help="Optional reasoning_effort for Pass 2 (e.g., high, xhigh, max; env/.env: SRT_PROOFREAD_PASS2_REASONING_EFFORT).",
    )
    p2_grp.add_argument(
        "--pass2-temperature",
        type=float,
        default=None,
        help="Sampling temperature for Pass 2 (defaults to --temperature).",
    )
    p2_grp.add_argument(
        "--pass2-context",
        type=int,
        default=3,
        help="Read-only context cues shown before/after each Pass 1 candidate edit in --pass2-mode diff.",
    )
    p2_grp.add_argument(
        "--pass2-chunk-size",
        type=int,
        default=None,
        help="Batch size for Pass 2 (defaults to 40 candidate edits in 'diff' mode, or --chunk-size in 'full' mode).",
    )
    p2_grp.add_argument(
        "--from-report",
        default=None,
        help="Load frozen Pass 1 edits from a saved --report JSON file and run only Pass 2 (requires --pass2-model).",
    )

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
    reasoning_effort = args.reasoning_effort or _get_env("SRT_PROOFREAD_REASONING_EFFORT")
    max_ratio = None if args.allow_large_edits else args.max_change_ratio

    pass2_model = args.pass2_model or _get_env("SRT_PROOFREAD_PASS2_MODEL")
    pass2_api_base = args.pass2_api_base or _get_env("SRT_PROOFREAD_PASS2_API_BASE") or api_base
    pass2_api_key = _get_env(args.pass2_api_key_env) if args.pass2_api_key_env else api_key
    pass2_reasoning_effort = args.pass2_reasoning_effort or _get_env("SRT_PROOFREAD_PASS2_REASONING_EFFORT")
    pass2_temperature = args.pass2_temperature if args.pass2_temperature is not None else args.temperature

    if args.from_report and not pass2_model:
        parser.error("--from-report requires --pass2-model (or SRT_PROOFREAD_PASS2_MODEL)")

    frozen_by_full: dict[str, list[dict]] = {}
    frozen_by_name: dict[str, list[dict]] = {}
    if args.from_report:
        frozen_by_full, frozen_by_name = load_pass1_report(Path(args.from_report).expanduser().resolve())

    out_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else None
    report_entries: list[dict] = []
    compat_state: dict = {}
    pass2_compat_state: dict = {}
    total_edits = 0
    failed = 0

    for idx, (srt_path, rel_path) in enumerate(srts, 1):
        label = f"[{idx}/{len(srts)}] {rel_path}"
        t_start = time.monotonic()
        file_usage: dict = {}
        pass2_usage: dict = {}
        pass2_stats: dict[str, int] | None = None
        pass2_elapsed: float | None = None
        try:
            orig_cues = parse_srt(srt_path)
            orig_by_id = {c.index: c for c in orig_cues}
            working_cues = [dataclasses.replace(c) for c in orig_cues]
            edits_for_file: list[ProposedEdit] = []
            rejected = 0
            ctx_block = format_context_block(ctx_data, srt_path, use_nfo=args.nfo)

            if args.from_report:
                raw_frozen = frozen_by_full.get(str(srt_path.resolve()))
                if raw_frozen is None:
                    raw_frozen = frozen_by_name.get(srt_path.name, [])
                for item in raw_frozen:
                    cid = int(item["cue_id"])
                    if cid not in orig_by_id:
                        continue
                    orig_cue = orig_by_id[cid]
                    new_text = str(item["new_text"])
                    if new_text != orig_cue.text:
                        edits_for_file.append(
                            ProposedEdit(
                                cue_id=cid,
                                start_sec=orig_cue.start_sec,
                                end_sec=orig_cue.end_sec,
                                old_text=orig_cue.text,
                                new_text=new_text,
                                reason=str(item.get("reason", "pass1")),
                                source=str(item.get("source", "llm")),
                            )
                        )
            else:
                # Pass 1a: Deterministic JSON regex rules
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

                # Pass 1b: OpenAI-compatible LLM sparse-patch proofreading
                if not args.rules_only:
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
                        reasoning_effort=reasoning_effort,
                        compat_state=compat_state,
                        usage_out=file_usage,
                    )
                    edits_for_file.extend(llm_edits)

            # Merge Pass 1 edits on the same cue ID against original text
            merged_by_id: dict[int, ProposedEdit] = {}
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
            pass1_edits = [
                e for _, e in sorted(merged_by_id.items()) if e.new_text != orig_by_id[e.cue_id].text
            ]
            final_edits = pass1_edits

            # Optional Pass 2: judge / audit Pass 1 output
            if pass2_model:
                t_p2 = time.monotonic()
                if args.pass2_mode == "diff":
                    p2_chunk = args.pass2_chunk_size or 40
                    final_edits, pass2_stats = review_edits_with_pass2_diff(
                        orig_cues,
                        pass1_edits,
                        context_block=ctx_block,
                        api_base=pass2_api_base,
                        api_key=pass2_api_key,
                        model=pass2_model,
                        chunk_size=p2_chunk,
                        context_window=args.pass2_context,
                        temperature=pass2_temperature,
                        timeout=args.timeout,
                        max_change_ratio=max_ratio,
                        reasoning_effort=pass2_reasoning_effort,
                        compat_state=pass2_compat_state,
                        usage_out=pass2_usage,
                    )
                else:
                    p2_chunk = args.pass2_chunk_size or args.chunk_size
                    final_edits, pass2_stats = review_cues_with_pass2_full(
                        orig_cues,
                        pass1_edits,
                        context_block=ctx_block,
                        api_base=pass2_api_base,
                        api_key=pass2_api_key,
                        model=pass2_model,
                        chunk_size=p2_chunk,
                        overlap=args.overlap,
                        temperature=pass2_temperature,
                        timeout=args.timeout,
                        max_change_ratio=max_ratio,
                        reasoning_effort=pass2_reasoning_effort,
                        compat_state=pass2_compat_state,
                        usage_out=pass2_usage,
                    )
                pass2_elapsed = round(time.monotonic() - t_p2, 3)

            def _make_report_entry() -> dict:
                entry: dict = {
                    "file": str(srt_path),
                    "model": None if (args.rules_only or args.from_report) else model,
                    "reasoning_effort": None if (args.rules_only or args.from_report) else reasoning_effort,
                    "cue_count": len(orig_cues),
                    "edits": [dataclasses.asdict(e) for e in final_edits],
                    "rejected": rejected,
                    "elapsed_sec": round(time.monotonic() - t_start, 3),
                }
                if file_usage:
                    entry["usage"] = file_usage
                if pass2_model:
                    entry["pass1_edits"] = [dataclasses.asdict(e) for e in pass1_edits]
                    entry["pass2_model"] = pass2_model
                    entry["pass2_mode"] = args.pass2_mode
                    entry["pass2_reasoning_effort"] = pass2_reasoning_effort
                    entry["pass2_stats"] = pass2_stats
                    entry["pass2_elapsed_sec"] = pass2_elapsed
                    if pass2_usage:
                        entry["pass2_usage"] = pass2_usage
                return entry

            def _pass2_note() -> str:
                if not pass2_stats:
                    return ""
                parts = [f"kept={pass2_stats['kept']}", f"reverted={pass2_stats['reverted']}", f"revised={pass2_stats['revised']}"]
                if "added" in pass2_stats:
                    parts.append(f"added={pass2_stats['added']}")
                if pass2_stats.get("rejected"):
                    parts.append(f"rejected={pass2_stats['rejected']}")
                return f"pass2({args.pass2_mode}): " + ", ".join(parts)

            if args.diff:
                print_edits_diff(final_edits, label)
                if rejected:
                    print(f"  (guardrails rejected {rejected} invalid/oversized LLM edit(s))")
                if pass2_stats:
                    print(f"  ({_pass2_note()})")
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
                    if pass2_stats:
                        print(f"  ({_pass2_note()})", file=sys.stderr)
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
            p2_note = f" | {_pass2_note()}" if pass2_stats else ""
            print(f"{label} | applied={len(final_edits)}{rej_note}{p2_note} -> {dest_note}", flush=True)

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
