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
  --api-base https://api.openai.com/v1 --model gpt-4o-mini \
  --chunk-size 400 --patch > /media/Show/S3/s3.patch
(cd /media/Show/S3/srts && patch -p1 < ../s3.patch)
```

### Key Flags
| Flag | Default | Description |
|---|---|---|
| `--in-place` / `-o DIR` / `--patch` / `--diff` | *(required)* | Update in place, write to output dir, emit GNU `patch -p1` unified diff to stdout, or print human summary. |
| `-q, --quiet` | off | Suppress stderr reason summaries in `--patch` mode. |
| `--backup-suffix SUFFIX` / `--no-backup` | `.orig` | Backup original SRT as `<stem>.orig.srt` in `--in-place` mode. |
| `-i, --interactive` | off | Confirm `[y]es / [n]o / [e]dit / [a]ll / [q]uit` for each proposed change. |
| `--report PATH` | — | Save JSON log of all applied edits & reasons. |
| `--api-base URL` | `http://localhost:8080/v1` | OpenAI-compatible API base URL (env: `SRT_PROOFREAD_API_BASE`). |
| `--model NAME` | `local` | Model identifier (env: `SRT_PROOFREAD_MODEL`). |
| `--api-key-env VAR` | `OPENAI_API_KEY` | Environment / `.env` variable name containing API key (optional for local servers). |
| `--env-file PATH` / `--no-env-file` | auto | Explicit `.env` path, or disable auto-loading (`~/.config/vd-rip-utils/.env`, `<repo>/.env`, `./.env`). Real env vars always override `.env`. |
| `--chunk-size N` / `--overlap N` | `60` / `5` | Editable cues per request + read-only overlap context cues. |
| `--max-change-ratio F` / `--allow-large-edits` | `0.50` | Guardrail rejecting paraphrases (>50% change), fragment truncations, and adjacent-line expansions. |
| `--replacements PATH` / `--rules-only` | — | Pass 1 deterministic JSON ruleset (skip LLM with `--rules-only`). |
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
