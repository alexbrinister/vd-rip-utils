# whisper-submux

Generate **audio-aligned** subtitles locally with `whisper.cpp` (`whisper-cli`) and **losslessly remux** them into video files (`.mkv`, `.mp4`, `.m4v`, `.mov`, `.webm`, `.avi`)—with zero re-encoding and zero third-party Python dependencies.

Built for DVD/Blu-ray rips and media libraries where subtitles are missing or blank, `whisper-submux` combines GPU-accelerated `whisper.cpp` inference (Vulkan/CUDA/CPU) with **Cross-Attention Dynamic Time Warping (DTW)** to fix Whisper's classic early-starting subtitle drift, applies optional JSON regex phrase corrections, verifies every remuxed file with `ffprobe`, and safely commits results either **in-place** (with automatic `_no-srt` backups) or to a **separate output directory**.

## Key Features

- **Word-accurate start alignment against the audio:** Uses `whisper-cli`'s Cross-Attention DTW (`-nfa -dtw <preset> -ojf`) to tighten early-starting cues directly against the spoken phonemes while keeping accurate end times and stripping silence-gap ghost repetitions.
- **Adaptive audio loudness normalization:** Automatically boosts quiet temporary WAVs (such as `-30 dB` DVD AC3 dialnorm tracks) toward `-18 dB` before transcription while leaving the original video's audio stream completely untouched.
- **Crash-safe lossless remuxing:** Copies video, all audio streams, chapters, and metadata bit-for-bit (`-c:v copy -c:a copy`), picks the right soft subtitle codec per container (`subrip` for `.mkv`, `mov_text` for `.mp4`/`.m4v`), verifies every output with `ffprobe`, and atomically swaps in-place with optional backups (`E01_no-srt.mkv`).
- **Flexible video & SRT workflows:** Embed subtitles in-place or into an output directory; discard temp `.srt`s or archive them in a separate folder; generate `.srt`s only (`--srt-only`), hand-edit them, and re-embed in ~1 second/file (`--remux-only`).
- **Per-show phrase-replacement rules:** Pass an optional JSON ruleset (`--replacements`) with regex and time-windowed rules for recurring character names, catchphrases, or theme-song lyrics.
- **Zero Python dependencies:** Pure Python 3.10+ standard library calling `ffmpeg`, `ffprobe`, and `whisper-cli`.

## Quick Start (Arch Linux)

### 1. Install system dependencies

Core dependencies are available in Arch Linux's official `extra` repository:

```bash
sudo pacman -S ffmpeg python whisper-cpp ggml-vulkan
```

> **GPU backend note:** `ggml-vulkan` works across NVIDIA (including older Pascal/GTX 10-series cards dropped by CUDA 13), AMD, and Intel GPUs. You can also install `ggml-cuda`, `ggml-hip`, or `ggml-openvino` depending on your hardware—see [docs/arch-setup.md](docs/arch-setup.md) for details, plus AUR instructions using both **`aurutils`** and **`yay`**.

### 2. Download a ggml Whisper model

```bash
mkdir -p ~/.cache/whisper-cpp
curl -fL -o ~/.cache/whisper-cpp/ggml-large-v3-turbo-q5_0.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin
```

### 3. Install `whisper-submux`

```bash
git clone git@github.com:alexbrinister/whisper-submux.git
mkdir -p ~/.local/bin
ln -s "$PWD/whisper-submux/whisper_submux.py" ~/.local/bin/whisper-submux
```

### 4. Run on a folder of episodes

```bash
# Preview what will happen first
whisper-submux /path/to/Season3 --in-place --srt-dir /path/to/Season3/srts --dry-run

# Transcribe, DTW-align, archive SRTs, back up originals (*_no-srt.mkv), and remux in-place
whisper-submux /path/to/Season3 --in-place --srt-dir /path/to/Season3/srts
```

## Documentation

For detailed explanations, setup instructions, and configuration examples, see the [`docs/`](docs/) directory:

- **[Alignment Deep Dive](docs/alignment-deep-dive.md):** Why Whisper natively starts subtitles too early, why VAD alone fails on noisy/cartoon/DVD audio, how Cross-Attention DTW aligns words directly against the audio, and real CPU vs. Vulkan GPU benchmarks.
- **[Arch Linux Setup & GPU Guide](docs/arch-setup.md):** Official repo vs. AUR installation (`aurutils` and `yay`), Vulkan vs. CUDA backend selection (including Pascal/`sm_61` caveats), model selection, and optional visual SRT editors.
- **[Usage & Workflows](docs/usage.md):** Full CLI flag reference and recipes for in-place backups, output directories, SRT archiving, hand-editing + `--remux-only`, recursive folders, and `.mkv`/`.mp4` container details.
- **[Configuration & Phrase Rules](docs/configuration.md):** JSON schema and regex examples for `--replacements` (see also [`examples/scooby_doo_rules.json`](examples/scooby_doo_rules.json)).

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT License — see [LICENSE](LICENSE).
