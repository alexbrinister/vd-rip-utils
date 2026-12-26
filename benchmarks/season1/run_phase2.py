#!/usr/bin/env python3
"""Phase 2: Resumable parallel Pass-2 judge benchmark via --from-report across 4 flagship judges."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import subprocess
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SRT_PROOFREAD = str(REPO_ROOT / "bin" / "srt-proofread")

PRICING = {
    "gpt-6.3-astra": (8.00, 40.00),
    "gemini-4-neon": (3.00, 15.00),
    "gemini-4-carbon": (4.00, 20.00),
    "claude-opus-5-6": (4.00, 20.00),
    "muse-wonder": (4.00, 20.00),
}

FROZEN_P1 = [
    ("luna", "p1_gpt-6-luna_medium.json"),
    ("helium", "p1_gemini-4-helium_medium.json"),
    ("haiku", "p1_claude-haiku-5-5_medium.json"),
    ("ember", "p1_muse-ember_medium.json"),
]

PROVIDER_QUEUES = {
    "openai": [
        *[("diff", "gpt-6.3-astra", "xhigh", p1_name, p1_file, 40) for p1_name, p1_file in FROZEN_P1],
        ("full", "gpt-6.3-astra", "xhigh", "luna", "p1_gpt-6-luna_medium.json", 400),
    ],
    "anthropic": [
        *[("diff", "claude-opus-5-6", "max", p1_name, p1_file, 40) for p1_name, p1_file in FROZEN_P1],
        ("full", "claude-opus-5-6", "max", "luna", "p1_gpt-6-luna_medium.json", 400),
    ],
    "meta": [
        *[("diff", "muse-wonder", "xhigh", p1_name, p1_file, 40) for p1_name, p1_file in FROZEN_P1],
        ("full", "muse-wonder", "xhigh", "luna", "p1_gpt-6-luna_medium.json", 400),
    ],
    "gemini": [
        # Smaller diff batch size (15) prevents Carbon@high from hitting output length caps
        *[("diff", "gemini-4-carbon", "high", p1_name, p1_file, 15) for p1_name, p1_file in FROZEN_P1],
        ("diff", "gemini-4-neon", "xhigh", "luna", "p1_gpt-6-luna_medium.json", 40),
        ("full", "gemini-4-carbon", "high", "luna", "p1_gpt-6-luna_medium.json", 100),
    ],
}


def est_p2_cost(model: str, data: list[dict]) -> tuple[float, int, int, int, dict]:
    pin, pout = PRICING[model]
    in_t = sum(e.get("pass2_usage", {}).get("prompt_tokens", 0) for e in data)
    out_t = sum(e.get("pass2_usage", {}).get("completion_tokens", 0) for e in data)
    reas_t = sum(e.get("pass2_usage", {}).get("reasoning_tokens", 0) for e in data)
    agg = {"kept": 0, "reverted": 0, "revised": 0, "added": 0, "rejected": 0}
    for e in data:
        st = e.get("pass2_stats") or {}
        for k in agg:
            agg[k] += int(st.get(k, 0))
    return in_t / 1e6 * pin + out_t / 1e6 * pout, in_t, out_t, reas_t, agg


def run_provider_queue(provider: str, jobs: list[tuple], args: argparse.Namespace, all_eps: list[str]) -> dict:
    subset_dir = Path(args.subset_dir).expanduser().resolve()
    runs_dir = Path(args.runs_dir).expanduser().resolve()
    expected_eps = len(all_eps)
    prov_usd = 0.0
    failures = []

    for mode, judge_model, effort, p1_name, p1_file, p2_chunk in jobs:
        run_id = f"p2_{mode}_{p1_name}_by_{judge_model}_{effort}"
        rep_path = runs_dir / f"{run_id}.json"
        patch_path = runs_dir / f"{run_id}.patch"
        err_path = runs_dir / f"{run_id}.stderr"

        existing_entries = []
        if rep_path.exists():
            try:
                existing_entries = json.loads(rep_path.read_text(encoding="utf-8"))
                if len(existing_entries) == expected_eps:
                    usd, in_t, out_t, reas_t, agg = est_p2_cost(judge_model, existing_entries)
                    prov_usd += usd
                    print(f"[SKIP {provider:9s}] {run_id:45s} | {expected_eps}/{expected_eps} | {agg} | ${usd:.4f}", flush=True)
                    continue
            except Exception:
                existing_entries = []

        done_names = {Path(e["file"]).name for e in existing_entries}
        missing_eps = [ep for ep in all_eps if ep not in done_names]
        run_inputs = [str(subset_dir / ep) for ep in missing_eps] if existing_entries else [str(subset_dir)]
        run_rep_path = runs_dir / f"{run_id}_partial_resume.json" if existing_entries else rep_path

        t0 = time.monotonic()
        cmd = [
            args.srt_proofread,
            *run_inputs,
            "--patch",
            "--from-report", str(runs_dir / p1_file),
            "--api-base", args.api_base,
            "--env-file", str(Path(args.env_file).expanduser().resolve()),
            "--api-key-env", args.api_key_env,
            "--pass2-model", judge_model,
            "--pass2-mode", mode,
            "--pass2-reasoning-effort", effort,
            "--pass2-chunk-size", str(p2_chunk),
            "--timeout", str(args.timeout),
            "--context", str(Path(args.context).expanduser().resolve()),
            "--report", str(run_rep_path),
        ]
        with patch_path.open("w", encoding="utf-8") as fout, err_path.open("w", encoding="utf-8") as ferr:
            proc = subprocess.run(cmd, stdout=fout, stderr=ferr)

        dt = time.monotonic() - t0
        if run_rep_path.exists():
            new_data = json.loads(run_rep_path.read_text(encoding="utf-8"))
            if existing_entries:
                merged = {Path(e["file"]).name: e for e in existing_entries}
                for e in new_data:
                    merged[Path(e["file"]).name] = e
                data = [merged[k] for k in sorted(merged)]
                rep_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
                run_rep_path.unlink(missing_ok=True)
            else:
                data = new_data
            usd, in_t, out_t, reas_t, agg = est_p2_cost(judge_model, data)
            prov_usd += usd
            status = "OK" if (proc.returncode == 0 and len(data) == expected_eps) else f"PARTIAL({len(data)}/{expected_eps},rc={proc.returncode})"
            if status != "OK":
                failures.append((run_id, status))
            print(
                f"[{status:4s} {provider:9s}] {run_id:45s} | {len(data)}/{expected_eps} ({dt:5.1f}s) | "
                f"k={agg['kept']:3d} rev={agg['reverted']:2d} mod={agg['revised']:2d} add={agg['added']:2d} | "
                f"in={in_t:6,d} out={out_t:6,d}(r={reas_t:6,d}) | ${usd:.4f}",
                flush=True,
            )
        else:
            failures.append((run_id, f"NO_REPORT(rc={proc.returncode})"))
            print(f"[FAIL {provider:9s}] {run_id:45s} | rc={proc.returncode} ({dt:.1f}s)", flush=True)

    return {"provider": provider, "usd": prov_usd, "failures": failures}


def main() -> int:
    p = argparse.ArgumentParser(description="Run Phase 2 Pass-2 judge benchmark over frozen Phase 1 reports.")
    p.add_argument("--subset-dir", required=True)
    p.add_argument("--runs-dir", required=True)
    p.add_argument("--context", required=True)
    p.add_argument("--api-base", default="http://127.0.0.1:4000/v1")
    p.add_argument("--env-file", default="~/.config/litellm/.env")
    p.add_argument("--api-key-env", default="LITELLM_MASTER_KEY")
    p.add_argument("--srt-proofread", default=DEFAULT_SRT_PROOFREAD)
    p.add_argument("--timeout", type=int, default=600)
    args = p.parse_args()

    subset_dir = Path(args.subset_dir).expanduser().resolve()
    all_eps = sorted(p.name for p in subset_dir.glob("*.srt"))
    if not all_eps:
        raise SystemExit(f"No .srt files found in {subset_dir}")

    t_all = time.monotonic()
    print(f"Starting Phase 2 (21 judge runs) across 4 providers on {len(all_eps)} episodes...", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(run_provider_queue, prov, q, args, all_eps) for prov, q in PROVIDER_QUEUES.items()]
        summaries = [f.result() for f in futs]

    tot_usd = sum(s["usd"] for s in summaries)
    all_fail = [f for s in summaries for f in s["failures"]]
    print(f"\n=== Phase 2 Complete in {(time.monotonic() - t_all)/60:.1f}m | Est. Total: ${tot_usd:.2f} ===", flush=True)
    for s in summaries:
        print(f"  {s['provider']:10s}: ${s['usd']:.2f} | failures={s['failures']}", flush=True)
    return 1 if all_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
