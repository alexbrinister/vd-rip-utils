# `srt-proofread` Cross-Provider Performance Benchmark Report (Season 1)

> **Experimental Scope & Caveats:** Evaluated on a fixed, stratified 5-episode subset of *Scooby-Doo, Where Are You!* Season 1 (`E01`, `E02`, `E07`, `E11`, `E16` — **1,292 cues**, ~28.5% of the 17-episode season) generated offline by `makesub` (`whisper.cpp` `ggml-large-v3-turbo-q5_0` + Cross-Attention DTW on 1969 mono AC-3 DVD audio). All 270 unique candidate cues touched by any run were **audited by hand** into a frozen ground-truth set of **111 Dialogue ASR errors** and **59 Theme-Song ASR errors** (no LLM-as-judge circularity). All API traffic routed through a local LiteLLM Proxy backed by PostgreSQL `"LiteLLM_SpendLogs"` (pricing snapshot: Dec 2026). See [experiment-background.md](experiment-background.md) for what these metrics measure (and how `90.1%` Dialogue F1 translates to ~98.5%–99.5% end-to-end word accuracy), [experiment-setup.md](experiment-setup.md) for full reproduction steps, and [README.md](README.md) for all benchmark scripts and raw scored metrics in this folder.

---

## Executive Summary

1. **Single-pass mid/flagship models dominate Two-Pass Judging on *both* quality and cost.**
   - Pass-2 `diff` judging works well for *precision* (`gemini-4-carbon@high` eliminated **24/25** Pass-1 bad edits across 4 budget models; `claude-opus-5-6@max` eliminated **23/25**), **but** budget models' real bottleneck is **recall** (`gpt-6-luna@medium` missed ~60% of dialogue errors that `diff` mode never sees).
   - Spending **$0.14** on single-pass `gpt-6.2-sol@medium` (**77.4% Dialogue F1**) or **$0.44** on `gpt-6.3-astra@medium` (**86.3% Dialogue F1**, 1 bad edit) crushes `gpt-6-luna` + `gemini-4-carbon@high` diff judging (**$4.10**, **58.6% Dialogue F1**) and `gpt-6-luna` + `claude-opus-5-6@max` diff judging (**$2.27**, **57.3% Dialogue F1**).
   - Even Pass-2 **`full` mode** (`luna@medium` + `astra@xhigh` = **$2.60**, **89.4% F1**, 9 bad edits) scored **worse** than direct single-pass `astra@xhigh` (**$1.91**, **90.0% F1**, 4 bad edits) because Pass-1 noise anchored the judge.
2. **Modulating `--reasoning-effort` is the single highest-ROI lever on budget models.**
   - Raising `gpt-6-luna` from `medium` → `high` added **+12.1 Dialogue F1** (48.1% → **60.2%**) and cut bad edits by **58%** (12 → 5) for just **+$0.012** (total **$0.026** for 5 episodes, or **~$0.09/season**).
   - Raising `gemini-4-helium` from `low` → `high` jumped from **50.0% → 82.5% Dialogue F1** while maintaining **100.0% precision (0 bad edits)** at every effort level.
3. **Wall-clock latency is governed by reasoning-token verbosity, not raw generation speed (`tok/s`).**
   - Across the 40 single-pass runs, wall time spans **179×** (**16s** to **47.8 min** for 5 episodes). Meta Muse generates tokens fastest (**269–348 tok/s**), yet `gpt-6.3-astra` (**~80 tok/s**) finishes **4.5×–10× faster** than `gemini-4-carbon@high` and `claude-opus-5-6@max` at equal accuracy because its reasoning traces are orders of magnitude more concise.
4. **Recommended Configurations by Budget Tier** *(extrapolated to a full 17-episode season = 3.51×)*:
   - **Ultra-budget (~$0.09/season):** `gpt-6-luna` at `--reasoning-effort high` (**60.2% D-F1**, 90.9% prec).
   - **Best overall value (~$0.50–$1.55/season):** `gpt-6.2-sol@medium` (**77.4% D-F1**, ~$0.49/season), `gemini-4-carbon@low` (**85.7% D-F1**, ~$0.82/season), or `gpt-6.3-astra@medium` (**86.3% D-F1**, **98.8% prec**, 91s, ~$1.55/season).
   - **Zero-regression production (~$1.60–$3.80/season):** `gemini-4-helium@high` (**82.5% D-F1**, **0 bad edits**) or `gemini-4-neon@high` (**88.4% D-F1**, **0 bad edits**).
   - **Absolute accuracy ceiling:** `gemini-4-neon@xhigh` (**93.1% D-F1 / 95.2% Overall F1**, ~$12.60/season), `gpt-6.3-astra@xhigh` (**90.0% D-F1**, fastest & half the cost at ~$6.70/season), or `gemini-4-carbon@high` (**90.1% D-F1**, **100.0% precision on both Dialogue & Theme Song**, ~$21/season).

---

## 1. Single-Pass Heat Map (12 Models × Reasoning Effort)

![Single-Pass Dialogue F1 and Cost Heat Map](images/heatmap_single_pass.png)

### Key Observations by Provider
- **Google Gemini 4 (`helium`, `neon`, `carbon`):** Highest precision across the board—**0 bad Dialogue edits (100.0% precision)** on `helium@low/med/high`, `neon@med/high`, and `carbon@high`. `gemini-4-neon@xhigh` achieved the highest score in the entire benchmark (**93.1% Dialogue F1**, 91.0% recall, 99.2% Theme F1). Caveat: `carbon@high` generates very large thinking traces (~240k reasoning tokens across 5 eps), exhausting default output caps at `--chunk-size 400` and requiring `--chunk-size 120` (and tops out at `high` in LiteLLM).
- **OpenAI GPT-6 (`luna`, `sol`, `astra`):** Best speed- and cost-efficiency along the curve. `gpt-6.3-astra@medium` hit **86.3% Dialogue F1** (98.8% prec, 1 bad edit) in **91 seconds** for **$0.44**—matching `claude-opus-5-6@max` (**86.3%**, 914s, **$2.32**) at **5.2× lower cost** and **10× faster latency**. Caveat: Astra also produced the most benign capitalization/punctuation polish (24–29 cues/5 eps), and OpenAI's recitation filter occasionally truncates multi-line copyrighted song cues (handled cleanly by `srt-proofread`'s truncation salvage).
- **Anthropic Claude 5 (`haiku-5-5`, `sonnet-5-5`, `opus-5-6`):** Stark tier gap. `haiku-5-5` (20–29% F1) and `sonnet-5-5` (28–46% F1; emitted **0 reasoning tokens** at `low`/`medium` via LiteLLM) were far too conservative on ASR repairs, whereas `claude-opus-5-6@max` surged to **86.3% Dialogue F1** (98.8% prec, 98.3% Theme F1) and proved the **#1 cost-adjusted Pass-2 judge**.
- **Meta AI Muse (`ember`, `spark`, `wonder`):** Strong precision on Wonder (`muse-wonder@xhigh` achieved **100.0% precision / 0 bad edits** at **78.7% D-F1** for $1.50; `muse-ember@low` beat `gpt-6-luna@low` at $0.008 with 50.6% vs 41.6% D-F1), but trailed OpenAI and Gemini on recall at higher budgets.

---

## 2. Cost vs. Quality Pareto Frontier

![Cost vs Dialogue F1 Pareto Frontier](images/pareto_cost_vs_f1.png)

Every point along the single-pass Pareto frontier (sorted from cheapest to highest accuracy):

| Tier | Configuration | Dialogue F1 | Recall | Precision | Bad Edits | Theme F1 | Cost (5 eps) | Est. Full Season (17 eps) | Time (5 eps) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Ultra-budget | `gpt-6-luna@low` | 41.6% | 27.9% | 81.6% | 7 | 47.7% | $0.006 | ~$0.02 | 55s |
| Ultra-budget | `muse-ember@low` | 50.6% | 35.1% | 90.7% | 4 | 44.4% | $0.008 | ~$0.03 | 36s |
| Ultra-budget | `gpt-6-luna@high` | **60.2%** | 45.1% | 90.9% | 5 | 91.7% | **$0.026** | **~$0.09** | 300s |
| Budget-mid | `gpt-6.2-sol@low` | 73.1% | 61.3% | 90.7% | 7 | 93.7% | $0.087 | ~$0.31 | 61s |
| Sweet spot | `gpt-6.2-sol@medium` | **77.4%** | 64.9% | 96.0% | 3 | 95.6% | **$0.139** | **~$0.49** | 119s |
| Sweet spot | `gemini-4-carbon@low` | **85.7%** | 78.4% | 94.6% | 5 | 93.7% | **$0.233** | **~$0.82** | 77s |
| Sweet spot | `gpt-6.3-astra@medium` | **86.3%** | 76.6% | **98.8%** | **1** | 95.6% | **$0.443** | **~$1.55** | 91s |
| Production | `gpt-6.3-astra@high` | **87.6%** | 79.3% | 97.8% | 2 | 96.5% | **$0.745** | **~$2.62** | 195s |
| Zero-error | `gemini-4-neon@high` | **88.4%** | 79.3% | **100.0%** | **0** | 95.6% | **$1.078** | **~$3.79** | 448s |
| Ceiling | `gpt-6.3-astra@xhigh` | **90.0%** | 84.7% | 95.9% | 4 | 95.6% | **$1.907** | **~$6.70** | 640s |
| Ceiling | `gemini-4-neon@xhigh` | **93.1%** | **91.0%** | 95.3% | 5 | 99.2% | **$3.578** | **~$12.57** | 1,609s |

*(Honorable mentions just off the frontier: `gemini-4-carbon@high` hit **90.1% Dialogue F1** with **0 bad edits** and **100.0% Theme F1** at $5.98; `gemini-4-helium@high` hit **82.5% Dialogue F1** with **0 bad edits** at $0.45.)*

---

## 3. Pass-2 Judge Benchmark (`--from-report`, `diff` vs. `full`)

![Pass-2 Judge Comparison Heat Map](images/heatmap_pass2_judges.png)

### Judge Ranking (Auditing Frozen Budget Pass-1 Edits — 25 Total Pass-1 Bad Edits Across 4 Models)
1. **`gemini-4-carbon@high` (#1 by Pure Accuracy — 96% Bad-Edit Cleanup):** Swept #1 on F1 across Luna (**58.6%**, bad edits **12 → 0**, **100.0% prec**), Haiku (**33.1%**, **6 → 0**, **100.0% prec**), and Ember (**53.6%**, **7 → 1**, **97.6% prec**), leaving just **1 bad edit** across all 4 runs—at **$13.93** total (20–34 min/run).
2. **`claude-opus-5-6@max` (#1 Cost-Adjusted Judge — 92% Bad-Edit Cleanup):** Nearly tied Carbon—cutting bad edits **12 → 1** on Luna (97.8% prec), **7 → 0** on Ember (100.0% prec), and **6 → 1** on Haiku (95.5% prec), leaving just **2 bad edits** total—at **less than half Carbon's cost** (**$6.03** total).
3. **`gemini-4-neon@xhigh` (Tested on `gpt-6-luna@med`):** **57.5% F1** (bad edits **12 → 3**, 93.9% prec, **$2.87**)—edges out Opus on F1 (+0.2%) at slightly higher cost.
4. **`gpt-6.3-astra@xhigh` (#1 Budget Judge — 72% Bad-Edit Cleanup):** Cut bad edits **12 → 3**, **7 → 1**, **6 → 2** at just **$3.27** total across all 4 runs (4× cheaper than Carbon, 2× cheaper than Opus).
5. **`muse-wonder@xhigh` (#5 — 36% Bad-Edit Cleanup):** Too deferential—rubber-stamped most Pass-1 mistakes (**12 → 9** on Luna, **7 → 4** on Ember, 0 changes on Helium) at **$3.69** total.

*(Note on `p2_full_luna_by_gemini-4-carbon_high`: Completed 3/5 episodes—`E01`, `E02`, `E07`—at **$6.90** and 83 minutes before hitting `finish_reason='length'` on `E16` even at `--pass2-chunk-size 100`. Because single-pass `carbon@high` finished all 5 episodes for $5.98 with 0 bad edits, `full` mode on Carbon was not retried.)*

> **Bottom line on Pass 2:** Even the #1 judge (`gemini-4-carbon@high`, 96% bad-edit cleanup) costs **$2.44–$4.46** in `diff` mode just to bring a budget Pass-1 run to **33–59% Dialogue F1** because `diff` mode cannot recover missed recall. In `full` mode, passing a noisy Pass-1 transcript to a frontier model costs **more** than running the frontier model directly and slightly *reduces* precision due to anchoring bias. Spend the budget on a single pass of `gpt-6.2-sol@medium` ($0.14), `gpt-6.3-astra@medium/high` ($0.44–$0.75), or `gemini-4-neon@high` ($1.08) instead—reserving `--pass2-mode diff` for auditing an existing local/free Pass-1 run when you want extra precision without re-scanning.

---

## 4. Speed, Latency & Throughput Performance

Because `srt-proofread --report` records exact wall-clock `elapsed_sec` (`time.monotonic()`), output tokens, and reasoning tokens for every episode, we can evaluate **execution speed** alongside accuracy and cost. Across all 40 single-pass runs (processed sequentially across the 5 benchmark episodes), total wall time spans **179×**—from **16.0s** (`claude-sonnet-5-5@low`, 3.2s/ep) to **47.8 min** (`gemini-4-carbon@high`, 9.6 min/ep).

![Wall-Clock Latency vs Dialogue F1 and Median Generation Throughput](images/speed_and_throughput.png)

### Speed–Accuracy Frontier & Key Configurations

| Configuration | Dialogue F1 | Wall Time (5 eps) | Sec / Episode | Est. Full Season (17 eps) | Output Tok (Reasoning) | Effective Speed | Cost (5 eps) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `claude-sonnet-5-5@low` | 27.6% | **16.0s** | 3.2s | ~0.9 min | 2,119 *(0)* | 132.4 tok/s | $0.077 |
| `muse-ember@low` | 50.6% | **36.2s** | 7.2s | ~2.1 min | 12,361 *(9,405)* | **341.5 tok/s** | $0.008 |
| `muse-wonder@low` | 71.3% | **48.6s** | 9.7s | ~2.8 min | 13,759 *(9,515)* | **283.1 tok/s** | $0.349 |
| `gpt-6.2-sol@low` | 73.1% | **60.9s** | 12.2s | ~3.6 min | 5,073 *(0)* | 83.3 tok/s | $0.087 |
| `gpt-6.3-astra@low` | 85.6% | **69.2s** | 13.8s | ~4.0 min | 6,020 *(50)* | 87.0 tok/s | $0.385 |
| `gemini-4-carbon@low` | 85.7% | **77.3s** | 15.5s | ~4.5 min | 6,999 *(0)* | 90.5 tok/s | $0.233 |
| **`gpt-6.3-astra@medium`** | **86.3%** | **90.8s** | **18.2s** | **~5.3 min** | **7,452 *(1,184)*** | **82.1 tok/s** | **$0.443** |
| `gpt-6.2-sol@medium` | 77.4% | **118.9s** | 23.8s | ~7.0 min | 10,231 *(4,495)* | 86.0 tok/s | $0.138 |
| `gpt-6.3-astra@high` | 87.6% | **195.1s** | 39.0s | ~11.4 min | 15,009 *(8,357)* | 76.9 tok/s | $0.745 |
| `gemini-4-helium@high` | 82.5% | **221.8s** | 44.4s | ~13.0 min | 55,823 *(48,975)* | 251.7 tok/s | $0.454 |
| `muse-wonder@xhigh` | 78.7% | **277.6s** | 55.5s | ~16.2 min | 71,371 *(66,256)* | **257.1 tok/s** | $1.501 |
| `gpt-6-luna@high` | 60.2% | **300.2s** | 60.0s | ~17.6 min | 47,864 *(43,675)* | 159.4 tok/s | $0.026 |
| `gemini-4-neon@high` | 88.4% | **448.2s** | 89.6s | ~26.2 min | 67,221 *(60,462)* | 150.0 tok/s | $1.078 |
| **`gpt-6.3-astra@xhigh`** | **90.0%** | **640.4s** | **128.1s** | **~37.5 min** | **44,067 *(36,657)*** | **68.8 tok/s** | **$1.907** |
| `claude-opus-5-6@max` | 86.3% | **913.9s** | 182.8s | ~53.5 min | 110,221 *(101,215)* | 120.6 tok/s | $2.316 |
| `gemini-4-neon@xhigh` | **93.1%** | **1,609.3s** | 321.9s | ~94.2 min | 233,869 *(225,914)* | 145.3 tok/s | $3.578 |
| `gemini-4-carbon@high` | 90.1% | **2,868.9s** | 573.8s | ~167.8 min | 293,025 *(285,777)* | 102.1 tok/s | $5.975 |

### Key Performance Takeaways
1. **Raw generation speed (`tok/s`) and wall-clock latency tell opposite stories.**
   - **Meta Muse** leads raw serving throughput (`muse-ember` **348 tok/s** median, `muse-wonder` **269 tok/s**), followed by `claude-haiku-5-5` (**251 tok/s**) and `gemini-4-helium` (**250 tok/s**), while `gpt-6.3-astra` is the slowest raw generator (**80 tok/s** median).
   - **Yet `gpt-6.3-astra` dominates the high-accuracy speed frontier** because its thinking traces are dramatically shorter:
     - `gpt-6.3-astra@medium` (**86.3% D-F1**) needed just **1,184 reasoning tokens** → **91s (1.5 min)**, whereas `claude-opus-5-6@max` (identical **86.3% D-F1**) emitted **101,215 reasoning tokens** (85× more) → **914s (15.2 min)** (**10× slower** despite 1.5× higher `tok/s`).
     - `gpt-6.3-astra@xhigh` (**90.0% D-F1**) emitted **36,657 reasoning tokens** → **640s (10.7 min)**, vs. `gemini-4-carbon@high` (**90.1% D-F1**) emitting **285,777 reasoning tokens** → **2,869s (47.8 min)** (**4.5× slower**).
2. **Overhead relative to offline Whisper transcription (`makesub`):**
   - Local transcription of Season 1 with `makesub` (`ggml-large-v3-turbo-q5_0` + Cross-Attention DTW on an NVIDIA GTX 1060 via Vulkan) took **36.3 minutes across 17 episodes (~2.1 min/episode, or ~10.7 min for 5 episodes)**.
   - Sweet-spot single-pass models (`gemini-4-carbon@low`, `gpt-6.3-astra@medium`, `gpt-6.2-sol@medium`, `gpt-6.3-astra@high`) add only **15–39 sec/episode** (~12%–30% overhead on top of local transcription).
   - By contrast, `gemini-4-neon@xhigh` (**5.4 min/ep**) and `gemini-4-carbon@high` (**9.6 min/ep**) take **2.5× to 4.5× longer than local Whisper transcription itself**, becoming the dominant pipeline bottleneck.
3. **Pass-2 judge latency & sequential execution note:**
   - Pass-2 `diff` judging with thinking-heavy judges is also slow: `gemini-4-carbon@high` took **20–34 minutes** (`1,178s–2,028s`) just to audit Pass-1 diffs, and `claude-opus-5-6@max` took **5.7–13.5 minutes** (`341s–808s`)—again slower than running a stronger single-pass model directly.
   - All wall times above reflect `srt-proofread`'s current **sequential** per-file execution. Processing episodes concurrently across files would reduce batch wall time roughly linearly up to provider rate limits (~4–5× faster on a 5-episode batch).

---

## 5. Actual Spend Reconciliation (PostgreSQL `"LiteLLM_SpendLogs"`)

Queried directly from the local PostgreSQL `litellm` database across the entire experiment (Phase 0 smoke tests + all 40 Phase-1 runs + all 17 Pass-2 `diff` runs + 3.6 Pass-2 `full` runs + Carbon's retried length-truncation episodes):

| Provider | Model | Requests | Prompt Tokens | Completion Tokens | Postgres Spend (USD) |
|---|---|---:|---:|---:|---:|
| **Google Gemini** | `gemini/gemini-4-carbon` | 104 | 306,256 | 1,713,292 | $35.2402 |
| | `gemini/gemini-4-neon` | 36 | 136,256 | 534,952 | $8.3740 |
| | `gemini/gemini-4-helium` | 21 | 70,388 | 90,945 | $0.7877 |
| *Gemini Subtotal* | | *161* | *512,900* | *2,339,189* | ***$44.4019*** |
| **Anthropic Claude** | `anthropic/claude-opus-5-6` | 62 | 260,571 | 612,920 | $13.2872 |
| | `anthropic/claude-sonnet-5-5` | 25 | 84,101 | 17,242 | $0.3406 |
| | `anthropic/claude-haiku-5-5` | 25 | 84,101 | 84,009 | $0.0504 |
| *Anthropic Subtotal* | | *112* | *428,773* | *714,171* | ***$13.6782*** |
| **OpenAI** | `openai/gpt-6.3-astra` | 61 | 161,559 | 201,276 | $9.6167 |
| | `openai/gpt-6.2-sol` | 26 | 58,390 | 38,805 | $0.5263 |
| | `openai/gpt-6-luna` | 25 | 54,621 | 80,264 | $0.0469 |
| *OpenAI Subtotal* | | *112* | *274,570* | *320,345* | ***$10.1899*** |
| **Meta AI Muse** | `meta/muse-wonder-1.0` | 51 | 164,361 | 390,374 | $8.4225 |
| | `meta/muse-spark-1.3` | 21 | 55,834 | 159,788 | $0.7489 |
| | `meta/muse-ember-1.1` | 21 | 55,834 | 78,830 | $0.0450 |
| *Meta Subtotal* | | *93* | *276,029* | *628,992* | ***$9.2164*** |
| **Grand Total** | **12 Models** | **478** | **1,492,272** | **4,002,697** | **$77.4864** |

*(Reconciliation note: Anthropic [$13.68], OpenAI [$10.19], and Meta [$9.22] matched `srt-proofread --report` calculations to within pennies. Gemini's higher Postgres total [$44.40] vs. completed reports [$36.62] reflects Google billing thinking tokens on the episodes where `gemini-4-carbon@high` hit `finish_reason='length'` before outputting JSON.)*
