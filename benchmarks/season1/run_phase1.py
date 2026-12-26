#!/usr/bin/env python3
"""Phase 1: Resumable parallel single-pass sweep (12 models x reasoning_effort) across 4 providers."""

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

PROVIDER_QUEUES = {
    "openai": [
        ("gpt-6-luna", "low", 400),
        ("gpt-6-luna", "medium", 400),
        ("gpt-6-luna", "high", 400),
        ("gpt-6.2-sol", "low", 400),
        ("gpt-6.2-sol", "medium", 400),
        ("gpt-6.2-sol", "high", 400),
        ("gpt-6.3-astra", "low", 400),
        ("gpt-6.3-astra", "medium", 400),
        ("gpt-6.3-astra", "high", 400),
        ("gpt-6.3-astra", "xhigh", 400),
    ],
    "gemini": [
        ("gemini-4-helium", "low", 400),
        ("gemini-4-helium", "medium", 400),
        ("gemini-4-helium", "high", 400),
        ("gemini-4-neon", "low", 400),
        ("gemini-4-neon", "medium", 400),
        ("gemini-4-neon", "high", 400),
        ("gemini-4-neon", "xhigh", 400),
        ("gemini-4-carbon", "low", 400),
        ("gemini-4-carbon", "medium", 400),
        # Use chunk-size 120 on Carbon@high so thinking traces stay within output token caps
        ("gemini-4-carbon", "high", 120),
    ],
    "anthropic": [
        ("claude-haiku-5-5", "low", 400),
        ("claude-haiku-5-5", "medium", 400),
        ("claude-haiku-5-5", "high", 400),
        ("claude-sonnet-5-5", "low", 400),
        ("claude-sonnet-5-5", "medium", 400),
        ("claude-sonnet-5-5", "high", 400),
        ("claude-opus-5-6", "low", 400),
        ("claude-opus-5-6", "medium", 400),
        ("claude-opus-5-6", "high", 400),
        ("claude-opus-5-6", "max", 400),
    ],
    "meta": [
        ("muse-ember", "low", 400),
        ("muse-ember", "medium", 400),
        ("muse-ember", "high", 400),
        ("muse-spark", "low", 400),
        ("muse-spark", "medium", 400),
        ("muse-spark", "high", 400),
        ("muse-wonder", "low", 400),
        ("muse-wonder", "medium", 400),
        ("muse-wonder", "high", 400),
        ("muse-wonder", "xhigh", 400),
    ],
}


def est_cost(model: str, report_data: list[dict]) -> tuple[float, int, int, int, int, int]:
    pin, pout = PRICING[model]
    in_tok = sum(e.get("usage", {}).get("prompt_tokens", 0) for e in report_data)
    out_tok = sum(e.get("usage", {}).get("completion_tokens", 0) for e in report_data)
    reas_tok = sum(e.get("usage", {}).get("reasoning_tokens", 0) for e in report_data)
    edits = sum(len(e.get("edits", [])) for e in report_data)
    rej = sum(e.get("rejected", 0) for e in report_data)
    return in_tok / 1e6 * pin + out_tok / 1e6 * pout, in_tok, out_tok, reas_tok, edits, rej


def run_provider_queue(provider: str, jobs: list[tuple[str, str, int]], args: argparse.Namespace, expected_eps: int) -> dict:
    runs_dir = Path(args.runs_dir).expanduser().resolve()
    prov_usd = 0.0
    failures = []
    for model, effort, chunk_size in jobs:
        run_id = f"p1_{model}_{effort}"
        rep_path = runs_dir / f"{run_id}.json"
        patch_path = runs_dir / f"{run_id}.patch"
        err_path = runs_dir / f"{run_id}.stderr"

        if rep_path.exists():
            try:
                existing = json.loads(rep_path.read_text(encoding="utf-8"))
                if len(existing) == expected_eps:
                    usd, in_t, out_t, reas_t, edits, rej = est_cost(model, existing)
                    prov_usd += usd
                    print(
                        f"[SKIP {provider:9s}] {run_id:30s} | {expected_eps}/{expected_eps} | "
                        f"edits={edits:3d} rej={rej:2d} | ${usd:.4f}",
                        flush=True,
                    )
                    continue
            except Exception:
                pass

        t0 = time.monotonic()
        cmd = [
            args.srt_proofread,
            str(Path(args.subset_dir).expanduser().resolve()),
            "--patch",
            "--api-base", args.api_base,
            "--env-file", str(Path(args.env_file).expanduser().resolve()),
            "--api-key-env", args.api_key_env,
            "--model", model,
            "--reasoning-effort", effort,
            "--chunk-size", str(chunk_size),
            "--timeout", str(args.timeout),
            "--context", str(Path(args.context).expanduser().resolve()),
            "--report", str(rep_path),
        ]
        with patch_path.open("w", encoding="utf-8") as fout, err_path.open("w", encoding="utf-8") as ferr:
            proc = subprocess.run(cmd, stdout=fout, stderr=ferr)

        dt = time.monotonic() - t0
        if rep_path.exists():
            data = json.loads(rep_path.read_text(encoding="utf-8"))
            usd, in_t, out_t, reas_t, edits, rej = est_cost(model, data)
            prov_usd += usd
            status = "OK" if (proc.returncode == 0 and len(data) == expected_eps) else f"PARTIAL({len(data)}/{expected_eps},rc={proc.returncode})"
            if status != "OK":
                failures.append((run_id, status))
            print(
                f"[{status:4s} {provider:9s}] {run_id:30s} | {len(data)}/{expected_eps} ({dt:5.1f}s) | "
                f"edits={edits:3d} rej={rej:2d} | in={in_t:6,d} out={out_t:6,d}(r={reas_t:6,d}) | ${usd:.4f}",
                flush=True,
            )
        else:
            failures.append((run_id, f"NO_REPORT(rc={proc.returncode})"))
            print(f"[FAIL {provider:9s}] {run_id:30s} | rc={proc.returncode} ({dt:.1f}s)", flush=True)

    return {"provider": provider, "usd": prov_usd, "failures": failures}


def main() -> int:
    p = argparse.ArgumentParser(description="Run Phase 1 single-pass model x reasoning_effort sweep.")
    p.add_argument("--subset-dir", required=True, help="Directory of raw benchmark .srt files.")
    p.add_argument("--runs-dir", required=True, help="Directory to store per-run JSON reports, patches, and logs.")
    p.add_argument("--context", required=True, help="Path to show context JSON.")
    p.add_argument("--api-base", default="http://127.0.0.1:4000/v1")
    p.add_argument("--env-file", default="~/.config/litellm/.env")
    p.add_argument("--api-key-env", default="LITELLM_MASTER_KEY")
    p.add_argument("--srt-proofread", default=DEFAULT_SRT_PROOFREAD)
    p.add_argument("--timeout", type=int, default=600)
    args = p.parse_args()

    subset_dir = Path(args.subset_dir).expanduser().resolve()
    runs_dir = Path(args.runs_dir).expanduser().resolve()
    runs_dir.mkdir(parents=True, exist_ok=True)
    expected_eps = len(list(subset_dir.glob("*.srt")))
    if not expected_eps:
        raise SystemExit(f"No .srt files found in {subset_dir}")

    t_all = time.monotonic()
    print(f"Starting Phase 1 sweep: 40 runs across 4 providers on {expected_eps} episodes...", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(run_provider_queue, prov, q, args, expected_eps) for prov, q in PROVIDER_QUEUES.items()]
        summaries = [f.result() for f in futs]

    tot_usd = sum(s["usd"] for s in summaries)
    all_fail = [f for s in summaries for f in s["failures"]]
    print(f"\n=== Phase 1 Complete in {(time.monotonic() - t_all)/60:.1f}m | Est. Total: ${tot_usd:.2f} ===", flush=True)
    for s in summaries:
        print(f"  {s['provider']:10s}: ${s['usd']:.2f} | failures={s['failures']}", flush=True)
    return 1 if all_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
