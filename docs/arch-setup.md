# Arch Linux Installation & GPU Setup Guide

`vd-rip-utils` uses only the Python 3 standard library plus three system binaries: `ffmpeg`, `ffprobe`, and `whisper-cli` (from `whisper.cpp`).

---

## 1. Install Core Packages (Official `extra` Repo)

```bash
sudo pacman -S ffmpeg python whisper-cpp
```

### Add GPU Acceleration (Choose Your `ggml` Backend)

Arch splits `ggml` GPU backends into separate packages that `whisper-cli` (and `llama-server`) load dynamically from `/usr/lib/ggml/`:

| Hardware | Package | Command |
|---|---|---|
| **NVIDIA (all Vulkan-capable, incl. GTX 10-series Pascal), AMD, Intel** | `ggml-vulkan` | `sudo pacman -S ggml-vulkan` |
| **NVIDIA Turing (RTX 20-series / GTX 16-series) or newer** | `ggml-cuda` | `sudo pacman -S ggml-cuda` |
| **AMD ROCm GPUs** | `ggml-hip` | `sudo pacman -S ggml-hip` |
| **Intel CPUs / GPUs / NPUs (OpenVINO)** | `ggml-openvino` | `sudo pacman -S ggml-openvino` |

#### Important Note for Older NVIDIA GPUs (Pascal / GTX 10-Series, `sm_61`)
If you run a Pascal GPU (e.g., **GTX 1060 / 1070 / 1080**) on the legacy `nvidia-580xx` driver branch:
- **Use `ggml-vulkan`, NOT `ggml-cuda`.**
- Arch's `cuda` 13.x toolchain dropped Pascal (`sm_61`) support (CUDA 13 requires Turing `sm_75`+), and newer CUDA 13.5 toolkits exceed driver 580's CUDA 13.0 cap.
- `ggml-vulkan` (~3.4 MiB) works natively on `nvidia-580xx` via Vulkan 1.4 with zero CUDA version issues and delivers a **6–8× speedup** over CPU on `large-v3-turbo`.

Verify Vulkan detects your GPU:

```bash
sudo pacman -S vulkan-tools
vulkaninfo --summary | grep -Ei 'deviceName|driverInfo|apiVersion'
```

---

## 2. Optional Local LLM Server for `srt-proofread`

`srt-proofread` works with any OpenAI-compatible `/v1/chat/completions` endpoint—either a cloud API or a local server:

- **`llama.cpp` (`llama-server`, shares your installed `ggml-vulkan` backend!):**
  ```bash
  sudo pacman -S llama.cpp
  # Example with a 7B/8B Q4_K_M GGUF model (~4.5–5 GB VRAM on a 6 GB GTX 1060):
  llama-server -m /path/to/qwen2.5-7b-instruct-q4_k_m.gguf --port 8080 -ngl 99
  ```
- **`ollama`:**
  ```bash
  sudo pacman -S ollama
  ollama serve
  ollama pull qwen2.5:7b
  # Then pass: --api-base http://localhost:11434/v1 --model qwen2.5:7b
  ```

---

## 3. Optional AUR Packages (`aurutils` and `yay`)

While `whisper-cpp`, `ggml-vulkan`, `ffmpeg`, `llama.cpp`, `mkvtoolnix-gui`, and `aegisub` are in Arch's official `extra` repo, you may want optional AUR packages such as packaged Whisper models, `gaupol` (lightweight SRT editor), `tageditor` (in-place MKV/MP4 tag editor), or `tinymediamanager` (TV/movie metadata & `.nfo` generator for Kodi/Jellyfin/Plex).

### Using `aurutils`
Assuming you have a local repository configured in `/etc/pacman.conf`:

```bash
# Optional: packaged Whisper model from AUR
aur sync whisper.cpp-model-large-v3-turbo-q5_0
sudo pacman -Syu whisper.cpp-model-large-v3-turbo-q5_0

# Optional: visual SRT editor / MKV tagger / media manager
aur sync gaupol tageditor tinymediamanager
sudo pacman -Syu gaupol tageditor tinymediamanager
```

> If you install a model via AUR, check its installed path with `pacman -Ql whisper.cpp-model-large-v3-turbo-q5_0` and pass it to `makesub --model /path/to/model.bin`.

### Using `yay`

```bash
# Optional: packaged Whisper model from AUR
yay -S whisper.cpp-model-large-v3-turbo-q5_0

# Optional: visual SRT editor / MKV tagger / media manager
yay -S gaupol tageditor tinymediamanager
```

*(Official `extra` alternatives: `sudo pacman -S aegisub mkvtoolnix-gui`.)*

---

## 4. Download ggml Models Manually (Recommended)

Downloading directly from Hugging Face into `~/.cache/whisper-cpp/` matches `makesub`'s default `--model` path:

```bash
mkdir -p ~/.cache/whisper-cpp

# Recommended: best accuracy-to-speed balance (~573 MB, <1 GB VRAM)
curl -fL -o ~/.cache/whisper-cpp/ggml-large-v3-turbo-q5_0.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin
```

Other useful models:
- **Unquantized `large-v3-turbo` (~1.6 GB):** `ggml-large-v3-turbo.bin`
- **English-only `medium.en` (`q5_0`, ~539 MB):** `ggml-medium.en-q5_0.bin`
- **Lightweight `base.en` (~148 MB):** `ggml-base.en.bin`

---

## 5. Install `vd-rip-utils`

```bash
git clone git@github.com:alexbrinister/vd-rip-utils.git
cd vd-rip-utils

# Option A: Symlink bin/* directly onto your PATH (zero Python dependencies)
mkdir -p ~/.local/bin
ln -sf "$PWD/bin/makesub" ~/.local/bin/makesub
ln -sf "$PWD/bin/srt-proofread" ~/.local/bin/srt-proofread
ln -sf "$PWD/bin/muxsub" ~/.local/bin/muxsub

# Option B: Editable Python package install
# pip install --no-build-isolation -e .
```

Verify installation:

```bash
makesub --version
srt-proofread --version
muxsub --version
```
