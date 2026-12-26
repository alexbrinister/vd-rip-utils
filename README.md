# vd-rip-utils

A composable suite of zero-dependency Python CLI utilities for generating, proofreading, and losslessly embedding subtitles into **DVD and Blu-ray rips** (`.mkv`, `.mp4`, `.m4v`, `.mov`, `.webm`, `.avi`).

Instead of forcing raw speech-to-text straight into your video files in a single step, `vd-rip-utils` splits the pipeline into three focused Unix-style tools connected by plain `.srt` files:

```text
[DVD / Blu-ray Rip]
        │
        ▼
    makesub        Extract & normalize audio → whisper.cpp (Vulkan/CPU) + Cross-Attention DTW → aligned .srt
        │
        ▼
  srt-proofread    Optional deterministic regex rules + OpenAI-compatible LLM sparse-patch + diff/interactive review
        │
        ▼
     muxsub        Container-aware lossless remux (MKV/MP4/M4V) + ffprobe verification + atomic _no-srt backups
```

## Tools at a Glance

| Tool | Responsibility | Network / API? |
|---|---|---|
| **`makesub`** | Extracts 16 kHz audio (with adaptive loudness normalization for quiet DVD AC-3 + multi-track / 5.1 center-channel support for Blu-rays), runs `whisper.cpp` with **Cross-Attention DTW** for word-accurate start alignment, and writes clean `.srt` files. | **Offline only** |
| **`srt-proofread`** | Proofreads `.srt` files using optional regex rules (`--replacements`) and/or any **OpenAI-compatible LLM endpoint** (local `llama-server`/`ollama`, local LiteLLM proxy, OpenRouter, or direct cloud APIs). Timestamps are immutable; supports `--reasoning-effort`, optional Pass-2 verification (`--pass2-model` in `diff` or `full` mode, plus `--from-report`), `--patch` (POSIX unified diff for GNU `patch`), `--interactive`, and `.nfo` metadata auto-loading. | Local or Cloud HTTP (or offline with `--rules-only`) |
| **`diff2patch`** | Converts human-readable `srt-proofread --diff` output into a GNU `patch -p1` compatible POSIX unified `.patch` file so reviewed diffs can be applied without re-running the LLM. | **Offline only** |
| **`muxsub`** | Losslessly embeds `.srt` files into `.mkv` (`subrip`) or `.mp4`/`.m4v` (`mov_text`) with `ffprobe` validation, chapter/attachment preservation, Blu-ray `--keep-existing-subs` support, and atomic `_no-srt` backups. | **Offline only** |

## Quick Start (Arch Linux)

### 1. Install system dependencies

```bash
sudo pacman -S ffmpeg python whisper-cpp ggml-vulkan
```

> **GPU note:** `ggml-vulkan` works across NVIDIA (including older Pascal/GTX 10-series cards dropped by CUDA 13), AMD, and Intel GPUs. See [docs/arch-setup.md](docs/arch-setup.md) for CUDA/HIP/OpenVINO options, optional local LLM setup (`llama.cpp`/`ollama`), and AUR instructions for both **`aurutils`** and **`yay`**.

### 2. Download a ggml Whisper model

```bash
mkdir -p ~/.cache/whisper-cpp
curl -fL -o ~/.cache/whisper-cpp/ggml-large-v3-turbo-q5_0.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin
```

### 3. Install `vd-rip-utils`

```bash
git clone git@github.com:alexbrinister/vd-rip-utils.git
cd vd-rip-utils

# Option A: Symlink the executables directly onto your PATH (zero Python deps)
mkdir -p ~/.local/bin
ln -sf "$PWD/bin/makesub" ~/.local/bin/makesub
ln -sf "$PWD/bin/srt-proofread" ~/.local/bin/srt-proofread
ln -sf "$PWD/bin/diff2patch" ~/.local/bin/diff2patch
ln -sf "$PWD/bin/muxsub" ~/.local/bin/muxsub

# Option B: Editable install via pip/uv
# pip install --no-build-isolation -e .
```

### 4. End-to-end season workflow

```bash
# 1. Generate DTW-aligned SRTs into a dedicated subfolder
makesub /media/Show/Season3 -o /media/Show/Season3/srts

# 2. Proofread in ONE pass: save a GNU patch-compatible .patch (reasons print to stderr)
srt-proofread /media/Show/Season3/srts \
  --replacements examples/scooby_doo_rules.json \
  --context examples/scooby_doo_context.json \
  --api-base http://localhost:8080/v1 --model local \
  --patch > /media/Show/Season3/srts.patch

# Review/trim hunks in srts.patch, then apply directly without paying for a second LLM pass:
(cd /media/Show/Season3/srts && patch -p1 < ../srts.patch)

# 3. Losslessly remux verified SRTs into the videos (backing up originals as *_no-srt.mkv)
muxsub /media/Show/Season3 --in-place --srt-dir /media/Show/Season3/srts
```

## Documentation

See the [`docs/`](docs/) directory for full technical guides and references:

- **[Usage & Workflows](docs/usage.md):** Full CLI flag reference and recipes for `makesub`, `srt-proofread`, and `muxsub`.
- **[`srt-proofread` Performance Benchmark](benchmarks/srt-proofread_performance/):** Unified folder containing the **[Experiment Background](benchmarks/srt-proofread_performance/experiment-background.md)** (metrics vs. WER & peer-reviewed literature), **[Cross-Provider Performance Report](benchmarks/srt-proofread_performance/season1-report.md)** (accuracy heat maps, cost-vs-F1 & speed-vs-F1 Pareto frontiers, raw `tok/s` throughput, and Pass-2 judge evaluation across 12 models), **[Experiment Setup Guide](benchmarks/srt-proofread_performance/experiment-setup.md)**, charts, and runnable scripts.
- **[Alignment Deep Dive](docs/alignment-deep-dive.md):** Why Whisper natively starts subtitles early, why VAD alone fails on DVD AC-3 / cartoon SFX, how Cross-Attention DTW aligns words directly against audio, and real CPU vs. Vulkan GPU benchmarks.
- **[Configuration Guide](docs/configuration.md):** JSON schemas for `--replacements` regex rules and `srt-proofread` `--context` files (plus Kodi/tinyMediaManager `.nfo` auto-loading).
- **[Arch Linux Setup & GPU Guide](docs/arch-setup.md):** Official `extra` repo packages, Vulkan vs. CUDA (including Pascal/`sm_61` caveats), AUR setup (`aurutils` and `yay`), and optional local LLM servers.
- **[Blu-ray vs. DVD Rip Notes](docs/bluray-notes.md):** How MakeMKV Blu-ray rips differ from DVDs (lossless TrueHD/DTS-HD MA audio, 5.1/7.1 center-channel isolation, PGS bitmap subtitles, `--keep-existing-subs`, and OCR + `srt-proofread`).

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

## Privacy & Local-First Design

- `makesub` and `muxsub` operate **100% offline**—no media or text leaves your machine.
- `srt-proofread` defaults to a **local** OpenAI-compatible endpoint (`http://localhost:8080/v1`, such as `llama-server` or `ollama`) or completely offline deterministic rules (`--rules-only`). If you choose to point `srt-proofread` at a hosted cloud API, check your provider's data-retention and training policies (preferring zero-retention / no-training API tiers) and ensure you are comfortable with their terms for the content you process.

## AI Development Disclosure

This repository—including the Python codebase, tests, and documentation—was written with AI assistance under human direction, design review, and testing against real DVD/Blu-ray rip workflows. As with any automated media utility, preview batch operations with `--dry-run` / `--diff` and keep your `_no-srt` and `.orig` backups until you have verified playback and subtitles.

## License

MIT License — see [LICENSE](LICENSE).
