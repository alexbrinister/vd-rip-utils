# Season 1 Cross-Provider Benchmark Suite

Reproducible scripts and aggregate metrics for the `srt-proofread` cross-provider benchmark documented in:
- **[Benchmark Report & Heat Maps](../../docs/benchmarks/season1-report.md)**
- **[Experiment Setup & LiteLLM/PostgreSQL Guide](../../docs/benchmarks/experiment-setup.md)**

## Files
| File | Purpose |
|---|---|
| `litellm_config.example.yaml` | 12-model LiteLLM Proxy config (OpenAI, Gemini, Claude, Meta Muse) with explicit `model_info` pricing & Postgres spend tracking. |
| `smoke_test_litellm.py` | Phase 0: 1-cue smoke test + `reasoning_effort` capability probe (`low`–`max`) across all 12 models. |
| `run_phase1.py` | Phase 1: Resumable parallel single-pass sweep (40 runs across 4 providers). |
| `run_phase2.py` | Phase 2: Resumable parallel Pass-2 judge sweep via `--from-report` (17 `diff` + 4 `full` runs). |
| `pool_candidates.py` | Phase 3a: Pool unique candidate edits across all completed runs for unbiased manual gold-set auditing. |
| `gold_eval.py` | Phase 3b: Hand-audited 170-error ground-truth evaluator (111 Dialogue + 59 Theme Song) outputting `scored_results.json`. |
| `scored_results.json` | Aggregate numeric metrics (F1, recall, precision, token counts, costs, timings) from all 60 completed 5/5 runs (no subtitle transcripts included). |
| `generate_charts.py` | Phase 4: Renders `heatmap_single_pass.png`, `pareto_cost_vs_f1.png`, and `heatmap_pass2_judges.png` from `scored_results.json` (requires `matplotlib` and `numpy`). |

## Regenerating the Published Charts

```bash
python3 benchmarks/season1/generate_charts.py \
  --scored benchmarks/season1/scored_results.json \
  --out-dir docs/benchmarks/images
```
