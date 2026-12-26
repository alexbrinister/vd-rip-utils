# Cross-Provider Benchmark Setup & Methodology

This guide documents the exact infrastructure, database spend-tracking setup, evaluation methodology, and reproducible CLI commands behind [season1-report.md](season1-report.md). For an explanation of what the metrics measure and how they compare to published ASR literature, see [experiment-background.md](experiment-background.md). All benchmark scripts live alongside these docs in this directory (`benchmarks/srt-proofread_performance/`).

---

## 1. Dataset & Scoring Methodology

### Input Corpus (Not Committed for Copyright Reasons)
- **Source:** 5 stratified episodes (`E01`, `E02`, `E07`, `E11`, `E16` — **1,292 cues**, ~28.5% of a 17-episode season) of *Scooby-Doo, Where Are You!* (Season 1, 1969), transcribed offline with `makesub` (`whisper.cpp`, `ggml-large-v3-turbo-q5_0.bin`, Cross-Attention DTW, Vulkan backend, no regex `--replacements`).
- **Why 5 episodes instead of all 17:** Sweeping 12 models × 3–4 effort levels + 21 Pass-2 judge runs across all 17 episodes would cost ~$200–$300 and make hand-auditing every unique candidate cue impractical. The 5 chosen episodes preserve diverse failure modes: dense recurring proper nouns (`E01`, `E16`), wild phonetic mishearings (`Roe Biden` → `provided`), dense run-on Whisper cues (`E07`), and a 4-line merged theme-song cue that triggers cloud recitation filters (`E11 #268`).
- **Context file:** A single shared show-level context JSON (cast names, catchphrases, 1969 theme song note—**no** episode synopses or guest-character lists, so models are tested on genuine contextual inference).

### Ground-Truth Scoring (Zero Circular LLM-Judge Bias)
Rather than grading one LLM with another LLM (which introduces self-preference bias), we used a pooled human audit:
1. Run `pool_candidates.py` across all completed runs to collect every unique `(episode, cue_id)` edited by *any* model (270 total cues: 188 Dialogue + 82 Theme Song).
2. Audit all 270 cues by hand against the raw SRTs and episode audio/context into four explicit verdicts:
   - **`TP` (True Fix):** Cue contains a genuine ASR/proper-noun/catchphrase error **and** the model's edit satisfies the required gold fix pattern.
   - **`WRONG_FIX`:** Cue contains a real error, but the model guessed the wrong word (e.g., `It's the entire bed!` → `It's the drawbridge!` instead of `It's a vampire bat!`). Counted as a bad edit (FP) *and* a missed recall item.
   - **`POLISH`:** Benign capitalization, hyphenation, or punctuation tweak (`Scooby snack` → `Scooby Snack`, `freddie` → `Freddy`). Neither rewarded as recall nor penalized as a harmful regression.
   - **`REGRESSION`:** Harmful/false edit on a cue that did not need changing (`Nephew Norval` → `Nephew Normal`, `Don't hold back` → `Don't look back`, `sliver` → `shiver`).
3. **Separate Dialogue F1 from Theme-Song F1** so memorizing the 1969 theme lyrics cannot mask dialogue accuracy.

---

## 2. Local LiteLLM Proxy + PostgreSQL Spend Tracking (Arch Linux)

Routing all four providers (**OpenAI**, **Google Gemini**, **Anthropic Claude**, and **Meta AI Muse**) through a local **LiteLLM Proxy** keeps `srt-proofread` 100% pure OpenAI-compatible while:
- Translating OpenAI `reasoning_effort` cleanly into Anthropic's native thinking/effort parameters (Anthropic's direct OpenAI-compat endpoint silently ignores `reasoning_effort`).
- Logging exact per-request prompt tokens, completion tokens, and USD spend into PostgreSQL `"LiteLLM_SpendLogs"`.

### Step A: Create a Dedicated PostgreSQL Role & Database
LiteLLM uses Prisma to manage its own ~25-table schema automatically on startup—create a dedicated database and role (setting the password interactively via `\password` so it never enters shell history):

```bash
sudo -u postgres psql -c "CREATE ROLE litellm WITH LOGIN;"
sudo -u postgres psql -c "CREATE DATABASE litellm OWNER litellm;"
sudo -u postgres psql -d litellm -c "ALTER SCHEMA public OWNER TO litellm;"  # Required on PostgreSQL 15+
sudo -u postgres psql -c "\password litellm"
```

### Step B: Build `~/.config/litellm/.env` Safely
Use Python `getpass` + `urllib.parse.quote(..., safe="")` to RFC 3986 percent-encode passwords with special characters, and **omit** `?schema=public` (which is Prisma-only and rejected by `psql`; `public` is already the default for both):

```bash
umask 077
mkdir -p ~/.config/litellm

python3 -c 'import getpass, urllib.parse, pathlib
pw = getpass.getpass("Postgres litellm password: ")
url = f"postgresql://litellm:{urllib.parse.quote(pw, safe=\"\")}@127.0.0.1:5432/litellm"
p = pathlib.Path("~/.config/litellm/.env").expanduser()
with p.open("a", encoding="utf-8") as f:
    f.write(f"DATABASE_URL=\"{url}\"\n")'

# Generate master key (must start with sk-) and salt key (never rotate after first boot)
echo "LITELLM_MASTER_KEY=\"sk-$(openssl rand -hex 24)\"" >> ~/.config/litellm/.env
echo "LITELLM_SALT_KEY=\"$(openssl rand -hex 24)\"" >> ~/.config/litellm/.env
chmod 600 ~/.config/litellm/.env
```

Add your provider keys (`OPENAI_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `META_API_KEY`) to `~/.config/litellm/.env`, then verify Postgres connectivity:

```bash
(set -a; source ~/.config/litellm/.env; set +a; psql "$DATABASE_URL" -c '\conninfo')
```

### Step C: Install LiteLLM Proxy in a `uv` Venv
Neither official Arch repos nor the AUR ship `python-prisma` because `prisma-client-py` writes generated Python modules into its own `site-packages/prisma/` directory. A user-owned `uv` venv avoids root-owned `/usr/lib/python*/site-packages/` conflicts cleanly:

```bash
uv venv ~/.local/share/litellm-venv --python 3.13
source ~/.local/share/litellm-venv/bin/activate
uv pip install 'litellm[proxy]' prisma

# Keep the venv activated so prisma-client-py is on $PATH
prisma generate --schema "$(python -c 'import litellm, pathlib; print(pathlib.Path(litellm.__file__).parent / "proxy/schema.prisma")')"
```

### Step D: Configure & Launch LiteLLM Proxy
Copy [`litellm_config.example.yaml`](litellm_config.example.yaml) to `~/.config/litellm/config.yaml`. Key settings in that config:
- **`model_info` explicit token pricing** on every model so `"LiteLLM_SpendLogs"` tracks exact USD even for brand-new models not yet in LiteLLM's default cost map.
- **`drop_params: false`** so unsupported `reasoning_effort` levels error explicitly (allowing `srt-proofread` to log a warning) rather than silently falling back during benchmark sweeps.
- **No Anthropic prompt caching:** `srt-proofread`'s system prompt is ~210 tokens (below Claude 5.5/5.6's 512-token minimum breakpoint), and >92% of cost comes from output/reasoning tokens rather than input tokens.

Start the proxy (Prisma runs initial table migrations automatically on first boot):

```bash
source ~/.local/share/litellm-venv/bin/activate
set -a; source ~/.config/litellm/.env; set +a
litellm --config ~/.config/litellm/config.yaml --port 4000
```

---

## 3. Running the Benchmark Pipeline

All scripts live in `benchmarks/srt-proofread_performance/` and are idempotent/resumable (completed 5/5 runs are skipped automatically on re-run):

```bash
# Phase 0: 1-cue smoke test + reasoning_effort capability probe across all 12 models (~$0.05)
python3 benchmarks/srt-proofread_performance/smoke_test_litellm.py \
  --env-file ~/.config/litellm/.env

# Phase 1: Single-pass sweep (40 runs across 4 providers in parallel)
python3 benchmarks/srt-proofread_performance/run_phase1.py \
  --subset-dir /path/to/subset_srts \
  --runs-dir /tmp/bench_runs \
  --context ~/.config/vd-rip-utils/scooby_doo_s1_context.json \
  --env-file ~/.config/litellm/.env

# Phase 2: Pass-2 judge benchmark on frozen Phase-1 medium reports (21 runs)
python3 benchmarks/srt-proofread_performance/run_phase2.py \
  --subset-dir /path/to/subset_srts \
  --runs-dir /tmp/bench_runs \
  --context ~/.config/vd-rip-utils/scooby_doo_s1_context.json \
  --env-file ~/.config/litellm/.env

# Phase 3: Pool unique candidate edits & score against gold_eval.py
python3 benchmarks/srt-proofread_performance/pool_candidates.py \
  --subset-dir /path/to/subset_srts \
  --runs-dir /tmp/bench_runs \
  --out /tmp/bench_runs/pooled_candidates.txt

python3 benchmarks/srt-proofread_performance/gold_eval.py \
  --subset-dir /path/to/subset_srts \
  --runs-dir /tmp/bench_runs \
  --out /tmp/bench_runs/scored_results.json

# Phase 4: Regenerate all 4 charts (defaults to scored_results.json -> images/ in this directory)
python3 benchmarks/srt-proofread_performance/generate_charts.py \
  --scored benchmarks/srt-proofread_performance/scored_results.json \
  --out-dir /tmp/bench_charts
```

### Reconciling Exact Spend from PostgreSQL

```bash
(set -a; source ~/.config/litellm/.env; set +a
psql "$DATABASE_URL" -c '
SELECT
  model,
  COUNT(*) AS reqs,
  SUM(prompt_tokens) AS prompt_tok,
  SUM(completion_tokens) AS comp_tok,
  ROUND(SUM(spend)::numeric, 4) AS spend_usd
FROM "LiteLLM_SpendLogs"
GROUP BY model
ORDER BY spend_usd DESC;
')
```
