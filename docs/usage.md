# Usage & Workflows

`vd-rip-utils` provides three composable commands: **`makesub`**, **`srt-proofread`**, and **`muxsub`**.

---

## Recommended End-to-End Pipeline

```bash
# 1. Generate DTW-aligned SRTs into a separate subfolder (keeps VLC from auto-loading duplicates later)
makesub /media/Show/S3 -o /media/Show/S3/srts

# 2. Proofread in a single API pass: emit a POSIX unified diff to stdout (reasons on stderr)
srt-proofread /media/Show/S3/srts \
  --replacements ~/.config/vd-rip-utils/scooby_doo_rules.json \
  --context ~/.config/vd-rip-utils/scooby_doo_context.json \
  --api-base http://localhost:8080/v1 --model local \
  --patch > /media/Show/S3/s3.patch

# 3. Review or delete any unwanted hunks in s3.patch, then apply with GNU patch (zero extra API calls!)
(cd /media/Show/S3/srts && patch -p1 < ../s3.patch)

# 4. Losslessly remux verified SRTs into the MKVs (backing up originals as E##_no-srt.mkv)
muxsub /media/Show/S3 --in-place --srt-dir /media/Show/S3/srts
```

---

## 1. `makesub` — Whisper + Cross-Attention DTW SRT Generation

```text
makesub [INPUTS...] [OPTIONS]
```

### Examples

```bash
# Single episode, write E01.srt alongside E01.mkv
makesub /media/Show/S3/E01.mkv

# Entire season folder, output SRTs to S3/srts/, preview first
makesub /media/Show/S3 -o /media/Show/S3/srts --dry-run
makesub /media/Show/S3 -o /media/Show/S3/srts

# Recursive multi-season library, skipping episodes that already have an SRT
makesub /media/Show --recursive -o /media/Show_srts --skip-existing

# Blu-ray rip with multiple audio tracks: select English track & isolate 5.1 Center channel
makesub /media/Movie_BD.mkv -a eng --center-channel -o /media/srts

# Force CPU inference (passes -ng to whisper-cli)
makesub /media/Show/S3/E01.mkv --cpu --threads 8
```

### Key Flags
| Flag | Default | Description |
|---|---|---|
| `-r, --recursive` | off | Recursively scan input directories. |
| `-o, --output-dir DIR` | *(alongside input)* | Directory to write generated `.srt` files (preserves relative paths with `-r`). |
| `--skip-existing` | off | Skip videos whose target `.srt` already exists. |
| `-a, --audio-stream SEL` | `0` | Audio track index (`0`, `1`) or language tag (`eng`, `jpn`)—essential for multi-track Blu-rays. |
| `--center-channel` | off | Isolate Center (`FC`) dialogue channel on 5.1/7.1 surround mixes. |
| `--normalize-audio / --no-normalize-audio` | enabled | Adaptively boosts quiet temp WAVs toward `-18 dB` (handles DVD AC-3 dialnorm; source audio untouched). |
| `-m, --model PATH` | `~/.cache/whisper-cpp/ggml-large-v3-turbo-q5_0.bin` | Path to ggml Whisper model. |
| `--dtw PRESET` / `--no-dtw` | `auto` | Cross-Attention DTW alignment preset (`auto` infers `large.v3.turbo`, `medium.en`, etc.). |
| `--cpu` | off | Force CPU inference (`-ng`). |
| `-t, --threads N` | `6` | CPU threads for `whisper-cli`. |
| `-l, --lang CODE` | `en` | Spoken language (`en`, `es`, `ja`, `auto`). |
| `-mc, --max-context N` | `0` | Previous-window text context (`0` prevents repetition loops). |
| `--lead-in SEC` | `0.30` | Seconds subtracted from first DTW token timestamp. |
| `--min-duration SEC` | `0.85` | Minimum subtitle display duration. |
| `--replacements PATH` | — | Optional deterministic JSON ruleset applied after alignment. |
| `--dry-run` / `--keep-temp` | off | Preview planned outputs / keep temp WAV + DTW JSON for debugging. |

---

## 2. `srt-proofread` — Rule & LLM Subtitle Proofreading

```text
srt-proofread [SRT_INPUTS...] (--in-place | -o DIR | --patch | --diff) [OPTIONS]
```

**Guarantee:** Cue timestamps and cue counts are **never modified**—the LLM only sees numbered cue text and returns sparse JSON patches.

> **Why `--patch` is preferred over `--diff` + `--in-place`:** LLMs are non-deterministic and billed per token. With `--patch`, you make **one** LLM pass: the clean POSIX unified diff goes to `stdout` (save to `changes.patch`) while the human-readable reasons print to `stderr`. You can inspect or edit out unwanted hunks in `changes.patch`, then apply the exact reviewed edits with `cd srts && patch -p1 < changes.patch`.

> **Privacy & API data retention:** `srt-proofread` defaults to a local endpoint (`http://localhost:8080/v1`) so subtitle text never leaves your machine or enters third-party training datasets. If you opt into a cloud API, prefer paid API tiers with no-training / zero-data-retention policies and review your provider's terms for the material you submit.

### Examples

```bash
# Deterministic regex rules only (no LLM needed, instant, 100% offline)
srt-proofread /media/Show/S3/srts \
  --replacements ~/.config/vd-rip-utils/scooby_doo_rules.json \
  --rules-only --diff

# Local llama-server (Vulkan GTX 1060) with interactive approval
srt-proofread /media/Show/S3/srts \
  --context ~/.config/vd-rip-utils/scooby_doo_context.json \
  --api-base http://localhost:8080/v1 --model local \
  --in-place --interactive

# Local Ollama
srt-proofread /media/Show/S3/srts \
  --api-base http://localhost:11434/v1 --model qwen2.5:7b \
  --output-dir /media/Show/S3/srts_clean

# Cloud OpenAI-compatible API: single-pass reviewable .patch (reads OPENAI_API_KEY from .env)
srt-proofread /media/Show/S3/srts \
  --context ~/.config/vd-rip-utils/scooby_doo_context.json \
  --api-base https://api.openai.com/v1 --model gpt-6-luna \
  --reasoning-effort medium --chunk-size 400 --patch > /media/Show/S3/s3.patch
(cd /media/Show/S3/srts && patch -p1 < ../s3.patch)

# Two-pass workflow via a local LiteLLM proxy (fast Pass 1 + frontier Pass-2 diff judge)
srt-proofread /media/Show/S1/srts \
  --context ~/.config/vd-rip-utils/scooby_doo_s1_context.json \
  --api-base http://localhost:4000/v1 --api-key-env LITELLM_MASTER_KEY \
  --model gpt-6-luna --reasoning-effort medium --chunk-size 400 \
  --pass2-model claude-opus-5-6 --pass2-mode diff --pass2-reasoning-effort high \
  --patch --report /media/Show/S1/s1_p12_report.json > /media/Show/S1/s1.patch

# Re-run ONLY Pass 2 against frozen Pass 1 edits from a saved --report (ideal for comparing judges)
srt-proofread /media/Show/S1/srts \
  --from-report /media/Show/S1/s1_pass1_report.json \
  --api-base http://localhost:4000/v1 --api-key-env LITELLM_MASTER_KEY \
  --pass2-model gpt-6.3-astra --pass2-mode diff --pass2-reasoning-effort xhigh \
  --patch --report /media/Show/S1/s1_judge_astra.json > /media/Show/S1/s1_astra.patch
```

### Second-Pass Judging (`--pass2-*`)
Even strong budget reasoning models occasionally make subtle semantic or boundary slips (e.g., altering an unusual character name or lyric). `srt-proofread` supports an optional second pass with two modes:

- **`--pass2-mode diff` (default, precision-focused, low cost):** Sends Pass 2 *only* Pass 1's candidate edits with ±`--pass2-context` (default 3) read-only surrounding cues, showing both `[ORIGINAL]` and `[PASS1]`. Pass 2 returns `keep`, `revert`, or `revise` for each candidate edit. Because input size is small, even a frontier judge costs a fraction of a full pass.
- **`--pass2-mode full` (precision + recall, higher cost):** Sends the entire transcript with Pass 1 edits annotated inline (`ORIGINAL: ... | PASS1: ...`), letting Pass 2 revert bad Pass 1 edits, revise partial fixes, *and* catch missed ASR errors on untouched cues.
- **Model selection:** `srt-proofread` intentionally does **not** restrict `--pass2-model` to a hardcoded allowlist—any OpenAI-compatible local or cloud model works. In practice, frontier reasoning models (e.g., `gemini-4-carbon`, `claude-opus-5-6`, `gpt-6.3-astra`) perform best as judges. Note that our [Season 1 cross-provider benchmark](../benchmarks/srt-proofread_performance/season1-report.md) found that **single-pass mid/flagship models** (e.g., `gpt-6.2-sol@medium`, `gpt-6.3-astra@medium/high`, `gemini-4-neon@high`) outperform budget Pass 1 + frontier Pass-2 `diff` judging on cost, speed, and F1 because budget models are recall-limited; Pass-2 `diff` mode is most useful when auditing an already-generated local/free Pass-1 run.

### Multi-Provider Routing (LiteLLM Proxy & External Routers)
Because `srt-proofread` speaks standard OpenAI `/v1/chat/completions` (including `reasoning_effort` and `response_format: json_schema` with automatic sticky fallbacks), you can point `--api-base` at:
- **Direct OpenAI-compatible endpoints:** OpenAI (`https://api.openai.com/v1`), Google Gemini (`https://generativelanguage.googleapis.com/v1beta/openai/`), local `llama-server` / Ollama.
- **Local LiteLLM Proxy (`http://localhost:4000/v1`):** Recommended when routing across OpenAI, Gemini, Anthropic Claude, and Meta Muse using your own direct API keys. Notably, Anthropic's direct OpenAI-compatibility endpoint currently ignores `reasoning_effort` and `response_format`, whereas LiteLLM translates OpenAI `reasoning_effort` into Anthropic's native thinking/effort parameters automatically.
- **External OpenAI-compatible routers** (e.g., OpenRouter at `https://openrouter.ai/api/v1`).

Minimal local `litellm_config.yaml` example (run separately with `litellm --config litellm_config.yaml --port 4000`):

```yaml
model_list:
  - model_name: gpt-6-luna
    litellm_params:
      model: openai/gpt-6-luna
      api_key: os.environ/OPENAI_API_KEY
  - model_name: gpt-6.3-astra
    litellm_params:
      model: openai/gpt-6.3-astra
      api_key: os.environ/OPENAI_API_KEY
  - model_name: gemini-4-carbon
    litellm_params:
      model: gemini/gemini-4-carbon
      api_key: os.environ/GEMINI_API_KEY
  - model_name: claude-opus-5-6
    litellm_params:
      model: anthropic/claude-opus-5-6
      api_key: os.environ/ANTHROPIC_API_KEY
```

### Key Flags
| Flag | Default | Description |
|---|---|---|
| `--in-place` / `-o DIR` / `--patch` / `--diff` | *(required)* | Update in place, write to output dir, emit GNU `patch -p1` unified diff to stdout, or print human summary. |
| `-q, --quiet` | off | Suppress stderr reason summaries in `--patch` mode. |
| `--backup-suffix SUFFIX` / `--no-backup` | `.orig` | Backup original SRT as `<stem>.orig.srt` in `--in-place` mode. |
| `-i, --interactive` | off | Confirm `[y]es / [n]o / [e]dit / [a]ll / [q]uit` for each proposed change. |
| `--report PATH` | — | Save JSON audit log of edits, rejections, timing, and token/reasoning usage (for Pass 1 & Pass 2). |
| `--api-base URL` | `http://localhost:8080/v1` | OpenAI-compatible API base URL (env: `SRT_PROOFREAD_API_BASE`). |
| `--model NAME` | `local` | Model identifier (env: `SRT_PROOFREAD_MODEL`). |
| `--reasoning-effort LEVEL` | *(omitted)* | Optional `reasoning_effort` (`none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`; env: `SRT_PROOFREAD_REASONING_EFFORT`). Auto-omitted on HTTP 400 if unsupported. |
| `--api-key-env VAR` | `OPENAI_API_KEY` | Environment / `.env` variable name containing API key (optional for local servers). |
| `--env-file PATH` / `--no-env-file` | auto | Explicit `.env` path, or disable auto-loading (`~/.config/vd-rip-utils/.env`, `<repo>/.env`, `./.env`). Real env vars always override `.env`. |
| `--chunk-size N` / `--overlap N` | `60` / `5` | Editable cues per request + read-only overlap context cues. |
| `--max-change-ratio F` / `--allow-large-edits` | `0.50` | Guardrail rejecting paraphrases (>50% change), fragment truncations, contiguous edge word drops, and adjacent-cue copies. |
| `--pass2-model NAME` | — | Enable optional Pass 2 judge/audit model (env: `SRT_PROOFREAD_PASS2_MODEL`). |
| `--pass2-mode {diff,full}` | `diff` | Audit only Pass 1's candidate edits (`diff`) or full transcript with Pass 1 diffs inline (`full`). |
| `--pass2-api-base URL` / `--pass2-api-key-env VAR` | *(Pass 1 values)* | Separate endpoint / API key env var for Pass 2 (env: `SRT_PROOFREAD_PASS2_API_BASE`). |
| `--pass2-reasoning-effort LEVEL` | *(omitted)* | Optional `reasoning_effort` for Pass 2 (env: `SRT_PROOFREAD_PASS2_REASONING_EFFORT`). |
| `--pass2-context N` / `--pass2-chunk-size N` | `3` / `40` (`diff`) | Surrounding context cues per candidate edit and batch size for Pass 2. |
| `--from-report PATH` | — | Load frozen Pass 1 edits from a saved `--report` JSON and run only Pass 2 (requires `--pass2-model`). |
| `--replacements PATH` / `--rules-only` | — | Deterministic JSON regex ruleset (skip LLM with `--rules-only`). |
| `--context PATH` / `--show NAME` | — | Show/episode context file (`.json` or `.txt`) / show title hint. |
| `--nfo / --no-nfo` | enabled | Auto-load Kodi/tinyMediaManager `.nfo` metadata if present. |

---

## 3. `diff2patch` — Convert `--diff` Output to a POSIX `.patch`

If you already saved human-readable output from `srt-proofread --diff`, `diff2patch` converts it into a clean `patch -p1` unified diff against the original `.srt` files on disk—avoiding a second LLM run:

```bash
# Convert a saved --diff log into a patch file
diff2patch saved_diff.txt --srt-dir /media/Show/S3/srts -o s3.patch

# Or pipe directly
srt-proofread /media/Show/S3/srts --rules-only --replacements rules.json --diff \
  | diff2patch --srt-dir /media/Show/S3/srts > s3.patch

# Apply inside the SRT directory
cd /media/Show/S3/srts && patch -p1 < /path/to/s3.patch
```

Pass `--strict` to fail if any cue text on disk no longer matches the `-` line in the saved diff (by default, mismatches emit a warning on stderr and are skipped).

---

## 4. `muxsub` — Lossless Container-Aware Subtitle Remuxing

```text
muxsub [VIDEO_INPUTS...] (--in-place | -o DIR) [OPTIONS]
```

### Examples

```bash
# In-place remux for a season folder, reading SRTs from S3/srts/, creating E##_no-srt.mkv backups
muxsub /media/Show/S3 --in-place --srt-dir /media/Show/S3/srts

# Re-run after hand-editing or proofreading SRTs: automatically reuses untouched E##_no-srt.mkv backups!
muxsub /media/Show/S3 --in-place --srt-dir /media/Show/S3/srts

# Non-destructive output to a separate folder
muxsub /media/Show/S3 -o /media/Show/S3_subbed --srt-dir /media/Show/S3/srts

# Blu-ray MKV rip: append Whisper SRT while keeping existing on-disc PGS subtitle tracks
muxsub /media/Movie_BD.mkv --in-place --srt-dir /media/srts --keep-existing-subs
```

### Container & Track Behavior
- **`.mkv` / `.webm`:** Embeds native UTF-8 `subrip` (`-c:s srt`) and preserves video, all audio streams, chapters, metadata, and MKV attachments (`-map 0:t? -c:t copy`).
- **`.mp4` / `.m4v` / `.mov`:** Embeds `mov_text` (`tx3g`) with `-movflags +faststart`.
- **`--default-sub` (default: on):** Sets the container's soft `FlagDefault=1` metadata bit so players (VLC, Kodi/CoreELEC on Odroid N2+, mpv) enable subtitles automatically while still letting you turn them off anytime—**not** a burn-in. When combined with `--keep-existing-subs`, `muxsub` clears `default` on prior subtitle tracks so only the new track is marked default.
- **Safety:** Every remux writes to `<stem>.remux.tmp.<ext>`, runs `ffprobe` validation (video codec/profile/dimensions, audio streams, chapter count, duration, non-empty subtitle track with expected codec/language/disposition), and only then commits atomically.
