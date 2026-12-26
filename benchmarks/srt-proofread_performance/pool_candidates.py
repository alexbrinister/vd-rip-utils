#!/usr/bin/env python3
"""Phase 3a: Pool every unique candidate cue edited across all runs for manual gold-standard auditing."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
from vd_rip_utils import common


def get_provider(stem: str) -> str:
    if "gpt-" in stem:
        return "openai"
    if "gemini-" in stem:
        return "gemini"
    if "claude-" in stem:
        return "anthropic"
    if "muse-" in stem:
        return "meta"
    return "other"


def main() -> int:
    p = argparse.ArgumentParser(description="Pool unique candidate edits across benchmark runs.")
    p.add_argument("--subset-dir", required=True)
    p.add_argument("--runs-dir", required=True)
    p.add_argument("--out", required=True, help="Output text file listing pooled candidates.")
    args = p.parse_args()

    subset_dir = Path(args.subset_dir).expanduser().resolve()
    runs_dir = Path(args.runs_dir).expanduser().resolve()
    raw_cues = {f.name: {c.index: c for c in common.parse_srt(f)} for f in sorted(subset_dir.glob("*.srt"))}
    expected_eps = len(raw_cues)

    complete_runs = {}
    for rf in sorted(runs_dir.glob("*.json")):
        if rf.name.endswith("_retry.json") or rf.name.endswith("_partial_resume.json"):
            continue
        data = json.loads(rf.read_text(encoding="utf-8"))
        if isinstance(data, list) and len(data) == expected_eps:
            complete_runs[rf.stem] = data

    by_cue: dict[tuple[str, int], Counter] = defaultdict(Counter)
    providers_by_cue: dict[tuple[str, int], set[str]] = defaultdict(set)

    for stem, data in complete_runs.items():
        if not stem.startswith("p1_"):
            continue
        prov = get_provider(stem)
        for entry in data:
            ep = Path(entry["file"]).name
            for e in entry.get("edits", []):
                cid = int(e["cue_id"])
                by_cue[(ep, cid)][e["new_text"]] += 1
                providers_by_cue[(ep, cid)].add(prov)

    for stem, data in complete_runs.items():
        if not stem.startswith("p2_"):
            continue
        for entry in data:
            ep = Path(entry["file"]).name
            for e in entry.get("edits", []):
                cid = int(e["cue_id"])
                if (ep, cid) not in by_cue:
                    by_cue[(ep, cid)][e["new_text"]] += 0

    def is_theme(ep: str, cid: int) -> bool:
        c = raw_cues[ep][cid]
        return c.start_sec < 70.0 or c.start_sec > 1255.0

    dial_cues = sorted(k for k in by_cue if not is_theme(*k))
    theme_cues = sorted(k for k in by_cue if is_theme(*k))

    lines: list[str] = []
    for section, keys in (("DIALOGUE", dial_cues), ("THEME", theme_cues)):
        lines.append(f"================ {section} ({len(keys)} cues) ================")
        for ep, cid in keys:
            c = raw_cues[ep][cid]
            cnts = by_cue[(ep, cid)]
            tot_p1 = sum(cnts.values())
            provs = sorted(providers_by_cue[(ep, cid)])
            lines.append(f"{ep} #{cid:3d} [p1_votes={tot_p1:2d}, provs={len(provs)}:{','.join(provs)}]")
            lines.append(f"  ORIG: {c.text}")
            for txt, n in cnts.most_common(5):
                lines.append(f"  [{n:2d}] {txt}")

    out_path = Path(args.out).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Pooled {len(by_cue)} unique cues ({len(dial_cues)} Dialogue, {len(theme_cues)} Theme) across {len(complete_runs)} runs -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
