"""diff2patch: Convert srt-proofread --diff output into a GNU patch (-p1) compatible unified diff."""

from __future__ import annotations

import argparse
import dataclasses
import re
import sys
from pathlib import Path

from . import __version__
from .common import apply_edits_preserving_layout, make_unified_diff, parse_srt

FILE_HEADER_RE = re.compile(r"^---\s+(?:\[\d+/\d+\]\s+)?(.+?)\s+\(\d+\s+edit\(s\)\)\s+---\s*$")
CUE_HEADER_RE = re.compile(r"^\s*#\s*(\d+)\s+\[[^\]]+\]\s*\(.*\)\s*$")


@dataclasses.dataclass
class ParsedDiffEdit:
    cue_id: int
    old_text: str
    new_text: str


def parse_human_diff(text: str) -> dict[str, list[ParsedDiffEdit]]:
    """Parse srt-proofread --diff output into {relative_file_path: [ParsedDiffEdit, ...]}."""
    by_file: dict[str, list[ParsedDiffEdit]] = {}
    current_file: str | None = None
    lines = text.replace("\r\n", "\n").splitlines()
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        m_file = FILE_HEADER_RE.match(line)
        if m_file:
            current_file = m_file.group(1).strip()
            by_file.setdefault(current_file, [])
            i += 1
            continue

        m_cue = CUE_HEADER_RE.match(line)
        if m_cue and current_file is not None:
            cue_id = int(m_cue.group(1))
            i += 1
            old_lines: list[str] = []
            new_lines: list[str] = []
            state: str | None = None

            while i < n:
                cur = lines[i]
                if FILE_HEADER_RE.match(cur) or CUE_HEADER_RE.match(cur):
                    break
                if cur.startswith("  (guardrails rejected"):
                    i += 1
                    break
                if cur.startswith("    - "):
                    state = "old"
                    old_lines.append(cur[6:])
                elif cur.startswith("    + "):
                    state = "new"
                    new_lines.append(cur[6:])
                elif state == "old" and not cur.startswith("    + "):
                    old_lines.append(cur)
                elif state == "new":
                    new_lines.append(cur)
                i += 1

            if old_lines or new_lines:
                by_file[current_file].append(
                    ParsedDiffEdit(
                        cue_id=cue_id,
                        old_text="\n".join(old_lines).strip(),
                        new_text="\n".join(new_lines).strip(),
                    )
                )
            continue

        i += 1

    return by_file


def resolve_srt_path(srt_dir: Path, rel_name: str) -> tuple[Path, Path]:
    rel = Path(rel_name)
    cand = srt_dir / rel
    if cand.is_file():
        return cand, rel
    flat = srt_dir / rel.name
    if flat.is_file():
        return flat, Path(rel.name)
    raise FileNotFoundError(f"Could not find SRT file '{rel_name}' under {srt_dir}")


def convert_diff_to_patch(
    diff_text: str,
    srt_dir: Path,
    *,
    strict: bool = False,
) -> tuple[str, list[str]]:
    """Convert human --diff output to a POSIX unified diff against SRT files on disk.

    Returns (unified_patch_text, warnings).
    """
    parsed = parse_human_diff(diff_text)
    patches: list[str] = []
    warnings: list[str] = []

    for rel_name, edits in parsed.items():
        if not edits:
            continue
        srt_path, rel_path = resolve_srt_path(srt_dir, rel_name)
        raw_text = srt_path.read_text(encoding="utf-8-sig")
        cues_by_id = {c.index: c for c in parse_srt(srt_path)}

        edit_map: dict[int, str] = {}
        for e in edits:
            cue = cues_by_id.get(e.cue_id)
            if cue is None:
                msg = f"{rel_name} #{e.cue_id}: cue ID not found in {srt_path}"
                if strict:
                    raise ValueError(msg)
                warnings.append(msg)
                continue
            if e.old_text and cue.text.strip() != e.old_text.strip():
                msg = (
                    f"{rel_name} #{e.cue_id}: source text mismatch "
                    f"(expected {e.old_text!r}, found {cue.text!r})"
                )
                if strict:
                    raise ValueError(msg)
                warnings.append(msg)
                continue
            edit_map[e.cue_id] = e.new_text

        if edit_map:
            new_raw = apply_edits_preserving_layout(raw_text, edit_map)
            patch_str = make_unified_diff(raw_text, new_raw, rel_path)
            if patch_str:
                patches.append(patch_str)

    return "".join(patches), warnings


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="diff2patch",
        description="Convert srt-proofread --diff output into a GNU patch (-p1) compatible POSIX unified diff.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument(
        "diff_file",
        nargs="?",
        default="-",
        help="Path to saved srt-proofread --diff output (or '-' to read from stdin).",
    )
    p.add_argument(
        "--srt-dir",
        required=True,
        help="Directory containing the original .srt files referenced by the diff.",
    )
    p.add_argument(
        "-o",
        "--output",
        default="-",
        help="Output .patch file path (or '-' to write to stdout).",
    )
    p.add_argument(
        "--strict",
        action="store_true",
        help="Fail instead of warning if any cue ID or expected source text does not match disk.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.diff_file == "-":
        diff_text = sys.stdin.read()
    else:
        diff_text = Path(args.diff_file).expanduser().read_text(encoding="utf-8")

    srt_dir = Path(args.srt_dir).expanduser().resolve()
    patch_text, warnings = convert_diff_to_patch(diff_text, srt_dir, strict=args.strict)

    for w in warnings:
        print(f"Warning: {w}", file=sys.stderr)

    if args.output == "-":
        sys.stdout.write(patch_text)
    else:
        out_path = Path(args.output).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(patch_text, encoding="utf-8")
        print(f"Wrote patch to {out_path}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
