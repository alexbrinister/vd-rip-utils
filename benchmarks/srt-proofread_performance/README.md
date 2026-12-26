# `srt-proofread` Performance Benchmark (Accuracy, Cost & Speed)

This directory contains all documentation, charts, aggregate metrics, and reproducible scripts for the cross-provider `srt-proofread` performance benchmark (12 models across OpenAI, Google Gemini, Anthropic Claude, and Meta AI Muse evaluated on accuracy, API cost, wall-clock latency, and token throughput over a stratified 5-episode subset of *Scooby-Doo, Where Are You!* Season 1).

## Documentation

1. **[Experiment Background](experiment-background.md)** — Start here: what Precision, Recall, and Dialogue F1 actually measure vs. end-to-end cue/word accuracy (~98.5%–99.5% word accuracy), why text-only proofreading plateaus, and how our results compare to peer-reviewed ASR literature (with DOIs).
2. **[Performance Benchmark Report & Charts](season1-report.md)** — Full results across 60 completed runs: single-pass accuracy heat map, cost-vs-F1 Pareto frontier, Pass-2 judge comparison (`diff` vs. `full`), **wall-clock latency & throughput (`tok/s`) analysis**, and PostgreSQL spend reconciliation ($77.49 across 478 requests).
3. **[Experiment Setup & Reproduction Guide](experiment-setup.md)** — Exact LiteLLM Proxy + PostgreSQL spend-tracking setup, audit methodology, and step-by-step CLI commands to reproduce the benchmark.

## Scripts, Config & Data

| File | Purpose |
|---|---|
| `images/` | Published charts (`heatmap_single_pass.png`, `pareto_cost_vs_f1.png`, `heatmap_pass2_judges.png`, `speed_and_throughput.png`). |
| `litellm_config.example.yaml` | 12-model LiteLLM Proxy config (OpenAI, Gemini, Claude, Meta Muse) with explicit `model_info` pricing & Postgres spend tracking. |
| `smoke_test_litellm.py` | Phase 0: 1-cue smoke test + `reasoning_effort` capability probe (`low`–`max`) across all 12 models. |
| `run_phase1.py` | Phase 1: Resumable parallel single-pass sweep (40 runs across 4 providers). |
| `run_phase2.py` | Phase 2: Resumable parallel Pass-2 judge sweep via `--from-report` (17 `diff` + 4 `full` runs). |
| `pool_candidates.py` | Phase 3a: Pool unique candidate edits across all completed runs for unbiased manual gold-set auditing. |
| `gold_eval.py` | Phase 3b: Hand-audited 170-error ground-truth evaluator (111 Dialogue + 59 Theme Song) outputting `scored_results.json`. |
| `scored_results.json` | Aggregate numeric metrics (F1, recall, precision, token counts, costs, wall-clock timings) from all 60 completed 5/5 runs (no subtitle transcripts included). |
| `generate_charts.py` | Phase 4: Renders all 4 charts in `images/` from `scored_results.json` (requires `matplotlib` and `numpy`). |

## Regenerating the Published Charts

```bash
python3 benchmarks/srt-proofread_performance/generate_charts.py
```

*(Defaults to `--scored benchmarks/srt-proofread_performance/scored_results.json` and `--out-dir benchmarks/srt-proofread_performance/images`.)*
