#!/usr/bin/env python3
"""Phase 3b: Score benchmark runs against the hand-audited Season 1 5-episode gold standard.

Scoring categories per edited cue:
  - TP (true_fix): Cue is a genuine ASR/proper-noun error AND the model's edit satisfies the gold pattern.
  - WRONG_FIX: Cue is a genuine error, BUT the model's edit failed to fix it or guessed the wrong word.
  - POLISH: Benign capitalization / punctuation / hyphenation polish (neither rewarded nor penalized).
  - REGRESSION: Harmful / false edit on a cue that did not need changing.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
from vd_rip_utils import common

PRICING = {
    "gpt-6-luna": (0.10, 0.50),
    "gpt-6.2-sol": (2.00, 10.00),
    "gpt-6.3-astra": (8.00, 40.00),
    "gemini-4-helium": (1.50, 7.50),
    "gemini-4-neon": (3.00, 15.00),
    "gemini-4-carbon": (4.00, 20.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-6": (4.00, 20.00),
    "muse-ember": (0.10, 0.50),
    "muse-spark": (1.25, 4.25),
    "muse-wonder": (4.00, 20.00),
}

DIALOGUE_GOLD: dict[tuple[str, int], str] = {
    # E01
    ("E01.srt", 17): r"where'?d he go",
    ("E01.srt", 28): r"hyde-?white",
    ("E01.srt", 42): r"\bwickles\b",
    ("E01.srt", 51): r"\bwickles\b",
    ("E01.srt", 60): r"let'?s see|like,?\s*see",
    ("E01.srt", 73): r"hyde[- ]white",
    ("E01.srt", 77): r"\bscoob\b",
    ("E01.srt", 82): r"\b(shag|shaggy)\b",
    ("E01.srt", 106): r"\bby\s+scooby\b",
    ("E01.srt", 134): r"\bvelma\b",
    ("E01.srt", 138): r"\b(already|ever)\b",
    ("E01.srt", 169): r"\blike,?\s*do something\b",
    ("E01.srt", 184): r"\bwickles\b",
    ("E01.srt", 186): r"\bwickles\b",
    ("E01.srt", 200): r"\bwickles\b",
    ("E01.srt", 201): r"\bwickles\b",
    # E02
    ("E02.srt", 43): r"\bmap\b",
    ("E02.srt", 57): r"\bspooky\b",
    ("E02.srt", 60): r"\bmovies\b",
    ("E02.srt", 64): r"\bzoinks\b",
    ("E02.srt", 84): r"\bscared stiff\b",
    ("E02.srt", 98): r"\bphantom\b",
    ("E02.srt", 115): r"\b(fellas|velma|fred)\b",
    ("E02.srt", 135): r"saw[- ]?(?:'?em[- ]?|a[- ]?man[- ]?|man[- ]?)?in[- ]?two",
    ("E02.srt", 159): r"suit of armor",
    ("E02.srt", 160): r"\band\b.*old spring|\ban old spring\b",
    ("E02.srt", 164): r"\bif we can't\b",
    ("E02.srt", 168): r"find him.*lure him",
    ("E02.srt", 175): r"\bnose\b",
    ("E02.srt", 179): r"\brin tin tin\b",
    ("E02.srt", 180): r"\blassie\b",
    ("E02.srt", 193): r"\bphantom\b",
    ("E02.srt", 209): r"\bafter it\b",
    ("E02.srt", 223): r"\brope\b",
    ("E02.srt", 225): r"\btrick mirrors\b",
    ("E02.srt", 231): r"scooby'?s bark",
    # E07
    ("E07.srt", 36): r"roll '?em",
    ("E07.srt", 40): r"\bCandy\b",
    ("E07.srt", 41): r"\bCandy\b",
    ("E07.srt", 45): r"\bheard\b",
    ("E07.srt", 47): r"scooby-?doo|rooby-?roo",
    ("E07.srt", 54): r"\bape[- ]?(?:thing|man)\b|\bthat ape packing\b",
    ("E07.srt", 58): r"\blassie\b",
    ("E07.srt", 67): r"\bhead\b",
    ("E07.srt", 106): r"\bclue\b",
    ("E07.srt", 108): r"scooby-?(?:dooby-?)?doo|rooby-?roo",
    ("E07.srt", 112): r"yeah,?\s*clue",
    ("E07.srt", 123): r"stick '?em up",
    ("E07.srt", 126): r"stick '?em up",
    ("E07.srt", 127): r"stick '?em up",
    ("E07.srt", 130): r"stick '?em up",
    ("E07.srt", 131): r"\bfowl play\b",
    ("E07.srt", 137): r"\bshaggy\b",
    ("E07.srt", 142): r"\bbrother\b",
    ("E07.srt", 149): r"\bvanish",
    ("E07.srt", 150): r"\bvanished\b",
    ("E07.srt", 155): r"he'?ll get away",
    ("E07.srt", 157): r"\bluck\b",
    ("E07.srt", 159): r"\bfreddy\b",
    ("E07.srt", 163): r"\bpulley\b",
    ("E07.srt", 195): r"\bscooby\b",
    ("E07.srt", 217): r"ring,?\s*rong",
    ("E07.srt", 218): r"\bcinch\b",
    ("E07.srt", 264): r"\bgangway\b",
    ("E07.srt", 282): r"\bsurprise\b",
    # E11
    ("E11.srt", 14): r"\bfranken castle\b",
    ("E11.srt", 22): r"\bfortune teller\b",
    ("E11.srt", 23): r"\blet'?s stop\b",
    ("E11.srt", 44): r"\bmeet your doom\b",
    ("E11.srt", 46): r"moon is (?:full|round)",
    ("E11.srt", 50): r"\bpad for ghosts\b",
    ("E11.srt", 61): r"\bvampire bat\b",
    ("E11.srt", 63): r"didn'?t make it",
    ("E11.srt", 80): r"who'?s there",
    ("E11.srt", 84): r"\bfred\b",
    ("E11.srt", 99): r"did(?:n'?t| not) heed",
    ("E11.srt", 100): r"\bduck,?\s*velma\b",
    ("E11.srt", 101): r"^(?:they'?d )?be around here somewhere",
    ("E11.srt", 110): r"\b(raggy|shaggy)\b",
    ("E11.srt", 129): r"scooby[- ]?snacks",
    ("E11.srt", 146): r"\bwe'?ll get you out\b",
    ("E11.srt", 158): r"\blead from now on\b",
    ("E11.srt", 168): r"franken[- ]?crypt",
    ("E11.srt", 182): r"you'?re igor",
    ("E11.srt", 185): r"\braggy\b",
    ("E11.srt", 196): r"scooby-?doo|rooby-?[rd]oo",
    ("E11.srt", 217): r"\bsleep\b",
    ("E11.srt", 246): r"\bmutt\b",
    ("E11.srt", 255): r"\bfranken jewels\b",
    ("E11.srt", 257): r"\btheir dog\b",
    ("E11.srt", 267): r"(?:scooby|rooby)-?(?:dooby|rooby)-?(?:doo|roo)",
    # E16
    ("E16.srt", 32): r"\bcosgood\b",
    ("E16.srt", 37): r"\bodd\b",
    ("E16.srt", 39): r"\b(norval|norville|norble)\b",
    ("E16.srt", 41): r"\bprovid(?:ed|ing|in')\b",
    ("E16.srt", 66): r"chain-?rattling",
    ("E16.srt", 70): r"\bbolted\b",
    ("E16.srt", 76): r"\bsimple\b",
    ("E16.srt", 79): r"\bsigned\b",
    ("E16.srt", 111): r"\bbrave\b",
    ("E16.srt", 119): r"\bzoinks\b",
    ("E16.srt", 135): r"\bscooby\b",
    ("E16.srt", 142): r"\b(kook|spook)\b",
    ("E16.srt", 162): r"\bcobweb",
    ("E16.srt", 172): r"\bfainted\b",
    ("E16.srt", 173): r"\bgrab\b",
    ("E16.srt", 180): r"\braggy\b",
    ("E16.srt", 216): r"\b(daph|daphne)\b",
    ("E16.srt", 222): r"(?:i|we) can'?t reverse it|like,?\s*in reverse",
    ("E16.srt", 223): r"\bflying washing machine\b",
    ("E16.srt", 249): r"\bscooby-?doo\b",
}

DIALOGUE_POLISH: set[tuple[str, int]] = {
    ("E01.srt", 8), ("E01.srt", 9), ("E01.srt", 40), ("E01.srt", 88), ("E01.srt", 89),
    ("E01.srt", 90), ("E01.srt", 91), ("E01.srt", 92), ("E01.srt", 102), ("E01.srt", 114),
    ("E01.srt", 152), ("E01.srt", 153), ("E01.srt", 154), ("E01.srt", 173), ("E01.srt", 174),
    ("E01.srt", 195), ("E01.srt", 199), ("E01.srt", 202),
    ("E02.srt", 15), ("E02.srt", 22), ("E02.srt", 34), ("E02.srt", 55), ("E02.srt", 117),
    ("E02.srt", 119), ("E02.srt", 120), ("E02.srt", 122), ("E02.srt", 129), ("E02.srt", 153),
    ("E07.srt", 14), ("E07.srt", 113), ("E07.srt", 156), ("E07.srt", 167), ("E07.srt", 168),
    ("E07.srt", 170), ("E07.srt", 172),
    ("E11.srt", 47), ("E11.srt", 108), ("E11.srt", 159), ("E11.srt", 183), ("E11.srt", 205),
    ("E16.srt", 35), ("E16.srt", 51), ("E16.srt", 75), ("E16.srt", 177), ("E16.srt", 232),
    ("E16.srt", 242), ("E16.srt", 244),
}

THEME_GOLD: dict[tuple[str, int], str] = {
    ("E01.srt", 1): r"scooby[- ]?dooby[- ]?doo",
    ("E01.srt", 2): r"shiver.*mystery to solve",
    ("E01.srt", 3): r"if you come through",
    ("E01.srt", 5): r"scooby-?dooby-?doo.*willing",
    ("E01.srt", 6): r"scooby-?doo",
    ("E01.srt", 7): r"know (?:we|you)'?ll catch",
    ("E01.srt", 211): r"\bi can see\b",
    ("E01.srt", 212): r"mystery to solve",
    ("E01.srt", 213): r"don'?t hold back",
    ("E01.srt", 215): r"scooby-?dooby-?doo",
    ("E02.srt", 1): r"scooby-?dooby-?doo",
    ("E02.srt", 3): r"scooby-?dooby-?doo",
    ("E02.srt", 5): r"scooby-?doo",
    ("E02.srt", 6): r"\bsliver\b",
    ("E02.srt", 7): r"fooling me",
    ("E02.srt", 8): r"shiver",
    ("E02.srt", 9): r"mystery to solve",
    ("E02.srt", 10): r"scooby[- ]?doo\b,?\s*if you come through",
    ("E02.srt", 11): r"scooby[- ]?dooby[- ]?doo",
    ("E02.srt", 13): r"count on you,?\s*scooby-?doo",
    ("E02.srt", 14): r"know (?:we|you)'?ll catch",
    ("E02.srt", 234): r"scooby-?dooby-?doo",
    ("E02.srt", 236): r"scooby-?dooby-?doo",
    ("E02.srt", 240): r"\bi can see\b",
    ("E02.srt", 241): r"way you shake",
    ("E02.srt", 242): r"solve,?\s*so,?\s*scooby-?doo|solve,?\s*scooby-?doo",
    ("E02.srt", 246): r"scooby-?dooby-?doo",
    ("E07.srt", 1): r"scooby[- ]?dooby[- ]?doo",
    ("E07.srt", 2): r"can see.*shiver",
    ("E07.srt", 3): r"mystery to solve",
    ("E07.srt", 4): r"be ready",
    ("E07.srt", 9): r"scooby-?dooby-?doo",
    ("E07.srt", 10): r"willing",
    ("E07.srt", 12): r"know (?:we|you)'?ll catch",
    ("E07.srt", 289): r"pretending.*sliver",
    ("E07.srt", 290): r"\bi can see\b",
    ("E07.srt", 291): r"solve,?\s*so,?\s*scooby-?doo",
    ("E07.srt", 292): r"don'?t hold back",
    ("E07.srt", 293): r"scooby-?dooby-?doo,?\s*(?:here|where) are you",
    ("E11.srt", 1): r"scooby[- ]?dooby[- ]?doo",
    ("E11.srt", 2): r"can see.*shiver",
    ("E11.srt", 4): r"(?:to solve,?\s*)?so,?\s*scooby-?doo,?\s*be ready",
    ("E11.srt", 6): r"if you come through",
    ("E11.srt", 10): r"willing",
    ("E11.srt", 11): r"count on you,?\s*scooby-?doo",
    ("E11.srt", 12): r"know (?:we|you)'?ll catch",
    ("E11.srt", 268): r"fooling me.*i can see",
    ("E11.srt", 269): r"solve,?\s*so,?\s*scooby-?doo",
    ("E11.srt", 270): r"don'?t hold back",
    ("E11.srt", 272): r"scooby-?dooby-?doo",
    ("E16.srt", 1): r"scooby[- ]?dooby[- ]?doo",
    ("E16.srt", 2): r"can see.*shiver",
    ("E16.srt", 3): r"mystery to solve",
    ("E16.srt", 4): r"be ready",
    ("E16.srt", 10): r"willing",
    ("E16.srt", 251): r"you'?ve? got a sliver|you got a sliver",
    ("E16.srt", 252): r"\bi can see\b",
    ("E16.srt", 253): r"mystery to solve",
    ("E16.srt", 255): r"scooby-?dooby-?doo,?\s*(?:here|where) are you",
}

THEME_POLISH: set[tuple[str, int]] = {
    ("E01.srt", 4), ("E01.srt", 214), ("E01.srt", 217),
    ("E02.srt", 245), ("E02.srt", 248), ("E02.srt", 249),
    ("E07.srt", 6), ("E07.srt", 7), ("E07.srt", 11), ("E07.srt", 287), ("E07.srt", 288), ("E07.srt", 294),
    ("E11.srt", 7), ("E11.srt", 9), ("E11.srt", 275),
    ("E16.srt", 7), ("E16.srt", 9), ("E16.srt", 11), ("E16.srt", 250), ("E16.srt", 254), ("E16.srt", 256),
}


def score_cue(ep: str, cid: int, new_text: str, is_theme: bool) -> str:
    key = (ep, cid)
    gold_map = THEME_GOLD if is_theme else DIALOGUE_GOLD
    polish_set = THEME_POLISH if is_theme else DIALOGUE_POLISH
    if key in gold_map:
        if key in (("E07.srt", 40), ("E07.srt", 41)):
            return "TP" if "Candy" in new_text else "WRONG_FIX"
        return "TP" if re.search(gold_map[key], new_text, re.IGNORECASE) else "WRONG_FIX"
    if key == ("E16.srt", 132):
        return "REGRESSION" if "normal" in new_text.lower() else "POLISH"
    if key in polish_set:
        return "POLISH"
    return "REGRESSION"


def main() -> int:
    p = argparse.ArgumentParser(description="Score completed benchmark runs against the Season 1 gold set.")
    p.add_argument("--subset-dir", required=True)
    p.add_argument("--runs-dir", required=True)
    p.add_argument("--out", required=True, help="Output path for scored_results.json.")
    args = p.parse_args()

    subset_dir = Path(args.subset_dir).expanduser().resolve()
    runs_dir = Path(args.runs_dir).expanduser().resolve()
    raw_cues = {f.name: {c.index: c for c in common.parse_srt(f)} for f in sorted(subset_dir.glob("*.srt"))}
    expected_eps = len(raw_cues)

    def is_theme(ep: str, cid: int) -> bool:
        c = raw_cues[ep][cid]
        return c.start_sec < 70.0 or c.start_sec > 1255.0

    results = []
    for rf in sorted(runs_dir.glob("*.json")):
        if rf.name.endswith("_retry.json") or rf.name.endswith("_partial_resume.json"):
            continue
        data = json.loads(rf.read_text(encoding="utf-8"))
        if not isinstance(data, list) or len(data) != expected_eps:
            continue

        stem = rf.stem
        is_p2 = stem.startswith("p2_")
        if is_p2:
            p1_tag, judge_eff = stem.split("_by_")
            j_model, j_eff = judge_eff.rsplit("_", 1)
            p2_mode, p1_short = p1_tag.split("_")[1], p1_tag.split("_")[2]
            p1_map = {"luna": "gpt-6-luna", "helium": "gemini-4-helium", "haiku": "claude-haiku-5-5", "ember": "muse-ember"}
            p1_model = p1_map[p1_short]
            p1_data = json.loads((runs_dir / f"p1_{p1_model}_medium.json").read_text(encoding="utf-8"))
            pin1, pout1 = PRICING[p1_model]
            p1_cost = sum(e.get("usage", {}).get("prompt_tokens", 0) for e in p1_data) / 1e6 * pin1 + sum(
                e.get("usage", {}).get("completion_tokens", 0) for e in p1_data
            ) / 1e6 * pout1
            pin2, pout2 = PRICING[j_model]
            p2_in = sum(e.get("pass2_usage", {}).get("prompt_tokens", 0) for e in data)
            p2_out = sum(e.get("pass2_usage", {}).get("completion_tokens", 0) for e in data)
            p2_reas = sum(e.get("pass2_usage", {}).get("reasoning_tokens", 0) for e in data)
            p2_cost = p2_in / 1e6 * pin2 + p2_out / 1e6 * pout2
            elapsed = sum(e.get("pass2_elapsed_sec", 0) for e in data)
            rej = sum((e.get("pass2_stats") or {}).get("rejected", 0) for e in data)
            meta = {
                "phase": "p2", "mode": p2_mode, "p1_model": p1_model, "model": j_model, "effort": j_eff,
                "p1_cost": p1_cost, "p2_cost": p2_cost, "cost": p1_cost + p2_cost,
                "in_tok": p2_in, "out_tok": p2_out, "reas_tok": p2_reas,
            }
        else:
            _, rest = stem.split("p1_", 1)
            model, eff = rest.rsplit("_", 1)
            pin, pout = PRICING[model]
            in_t = sum(e.get("usage", {}).get("prompt_tokens", 0) for e in data)
            out_t = sum(e.get("usage", {}).get("completion_tokens", 0) for e in data)
            reas_t = sum(e.get("usage", {}).get("reasoning_tokens", 0) for e in data)
            cost = in_t / 1e6 * pin + out_t / 1e6 * pout
            elapsed = sum(e.get("elapsed_sec", 0) for e in data)
            rej = sum(e.get("rejected", 0) for e in data)
            meta = {
                "phase": "p1", "mode": "single", "p1_model": model, "model": model, "effort": eff,
                "p1_cost": cost, "p2_cost": 0.0, "cost": cost,
                "in_tok": in_t, "out_tok": out_t, "reas_tok": reas_t,
            }

        counts = {k: 0 for k in ("d_tp", "d_wrong", "d_polish", "d_reg", "t_tp", "t_wrong", "t_polish", "t_reg")}
        for entry in data:
            ep = Path(entry["file"]).name
            for e in entry.get("edits", []):
                cid = int(e["cue_id"])
                th = is_theme(ep, cid)
                verdict = score_cue(ep, cid, e["new_text"], th)
                p_key = "t" if th else "d"
                v_map = {"TP": "tp", "WRONG_FIX": "wrong", "POLISH": "polish", "REGRESSION": "reg"}
                counts[f"{p_key}_{v_map[verdict]}"] += 1

        def _f1(tp: int, bad: int, tot: int) -> tuple[float, float, float]:
            rec = tp / tot if tot else 0.0
            prc = tp / (tp + bad) if (tp + bad) else 0.0
            f1 = 2 * prc * rec / (prc + rec) if (prc + rec) else 0.0
            return round(rec, 4), round(prc, 4), round(f1, 4)

        d_rec, d_prc, d_f1 = _f1(counts["d_tp"], counts["d_wrong"] + counts["d_reg"], len(DIALOGUE_GOLD))
        t_rec, t_prc, t_f1 = _f1(counts["t_tp"], counts["t_wrong"] + counts["t_reg"], len(THEME_GOLD))
        _, _, all_f1 = _f1(
            counts["d_tp"] + counts["t_tp"],
            counts["d_wrong"] + counts["d_reg"] + counts["t_wrong"] + counts["t_reg"],
            len(DIALOGUE_GOLD) + len(THEME_GOLD),
        )
        results.append({
            "run_id": stem, **meta, "elapsed_sec": round(elapsed, 1), "guardrail_rej": rej,
            **counts, "d_rec": d_rec, "d_prec": d_prc, "d_f1": d_f1,
            "t_rec": t_rec, "t_prec": t_prc, "t_f1": t_f1, "all_f1": all_f1,
        })

    out_path = Path(args.out).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"Scored {len(results)} complete runs -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
