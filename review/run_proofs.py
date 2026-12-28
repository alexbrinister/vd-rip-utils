#!/usr/bin/env python3
"""Run the review proofs and print one line per finding.

    python3 review/run_proofs.py                    # this checkout
    python3 review/run_proofs.py --only SEC1 MUX1   # selected findings
    python3 review/run_proofs.py --repo /path/to/x  # another checkout (e.g. after applying fixes)
    python3 review/run_proofs.py -v                 # also print the evidence

REPRODUCED = the problem exists. FIXED = the desired behaviour was observed.
BROKEN = the proof itself failed to run and says nothing about the finding.
Exit code: 0 unless a proof is BROKEN; with --expect-fixed also 1 if any problem is still there.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import inspect
import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent / "proofs"
sys.dont_write_bytecode = True


def _flatten(suite):
    for t in suite:
        yield from _flatten(t) if isinstance(t, unittest.TestSuite) else [t]


def _finding(test) -> str:
    return re.match(r"test_([A-Z0-9]+?\d+)_", test._testMethodName)[1]


def run_class(module: str, cls: str, only: list[str]) -> None:
    """Child process: run one test class and print JSON."""
    sys.path.insert(0, str(HERE))
    tests = [t for t in _flatten(unittest.defaultTestLoader.loadTestsFromName(f"{module}.{cls}")) if not only or _finding(t) in only]
    result = unittest.TestResult()
    rows = []
    for t in tests:
        f, e, s = len(result.failures), len(result.errors), len(result.skipped)
        t.run(result)
        fails, errs, skips = result.failures[f:], result.errors[e:], result.skipped[s:]
        state = "BROKEN" if errs else "REPRODUCED" if fails else "SKIPPED" if skips else "FIXED"
        notes = [re.sub(r"\s+", " ", x[1].strip().splitlines()[-1])[:260] if not skips else x[1] for x in (errs or fails or skips)]
        if fails and not errs:
            notes = [re.sub(r"\s+", " ", x[1][x[1].rfind("AssertionError") :])[16:276] for x in fails]
        rows.append({"id": _finding(t), "state": state, "title": inspect.getdoc(getattr(t, t._testMethodName)).splitlines()[0], "notes": notes})
    print(json.dumps(rows))


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repo", help="checkout to test (default: the one containing this script)")
    p.add_argument("--only", nargs="+", default=[], metavar="ID")
    p.add_argument("--expect-fixed", action="store_true")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("-j", "--jobs", type=int, default=min(4, os.cpu_count() or 1))
    p.add_argument("--child", nargs=2, help=argparse.SUPPRESS)
    a = p.parse_args()
    if a.child:
        run_class(*a.child, a.only)
        return 0
    env = {**os.environ, **({"VDRIP_REPO": str(Path(a.repo).resolve())} if a.repo else {})}
    work = [(f.stem, c) for f in sorted(HERE.glob("test_*.py")) for c in re.findall(r"^class (\w+)\(ProofCase\)", f.read_text(), flags=re.M)]
    only = ["--only", *a.only] if a.only else []

    def child(job):
        r = subprocess.run([sys.executable, __file__, "--child", *job, *only], env=env, capture_output=True, text=True)
        try:
            return json.loads(r.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            return [{"id": job[1], "state": "BROKEN", "title": f"{job[0]}.{job[1]} did not run", "notes": [r.stderr.strip()[-400:]]}]

    with concurrent.futures.ThreadPoolExecutor(a.jobs) as pool:
        rows = [r for rs in pool.map(child, work) for r in rs]
    for r in rows:
        print(f"{r['state']:10s} {r['id']:7s} {r['title']}")
        for n in r["notes"] if a.verbose or r["state"] in ("BROKEN", "SKIPPED") else []:
            print(f"{'':19s}- {n}")
    count = {s: sum(r["state"] == s for r in rows) for s in ("REPRODUCED", "FIXED", "SKIPPED", "BROKEN")}
    print("\n" + ", ".join(f"{n} {s}" for s, n in count.items() if n) + f"  ({len(rows)} findings, repo: {a.repo or HERE.parents[1]})")
    return 1 if count["BROKEN"] or (a.expect_fixed and count["REPRODUCED"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
