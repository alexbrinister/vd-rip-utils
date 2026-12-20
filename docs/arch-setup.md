# Arch Linux Installation & GPU Setup Guide

`whisper-submux` uses only the Python 3 standard library plus three system binaries: `ffmpeg`, `ffprobe`, and `whisper-cli` (from `whisper.cpp`).

---

## 1. Install Core Packages (Official `extra` Repo)

```bash
sudo pacman -S ffmpeg python whisper-cpp
```

### Add GPU Acceleration (Choose Your `ggml` Backend)

Arch splits `ggml` GPU backends into separate packages that `whisper-cli` loads dynamically from `/usr/lib/ggml/`:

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

## 2. Optional AUR Packages (`aurutils` and `yay`)

While `whisper-cpp` and `ggml-vulkan` are in Arch's official `extra` repo, you may want optional AUR packages such as pre-packaged ggml models (e.g., `whisper.cpp-model-large-v3-turbo-q5_0` / `whisper.cpp-model-base.en`) or alternative `whisper.cpp` builds, as well as visual subtitle editors like `gaupol` (AUR) or `aegisub` (`extra`).

### Using `aurutils`
Assuming you have a local repository configured in `/etc/pacman.conf` (e.g., `custom`):

```bash
# Optional: install a packaged Whisper model or visual SRT editor from AUR
aur sync whisper.cpp-model-large-v3-turbo-q5_0
sudo pacman -Syu whisper.cpp-model-large-v3-turbo-q5_0

# Optional: visual subtitle editor (for hand-tweaking SRTs before --remux-only)
aur sync gaupol
sudo pacman -Syu gaupol
```

> If you install a model via AUR, check where it was placed (`pacman -Ql whisper.cpp-model-large-v3-turbo-q5_0`) and pass that path to `whisper-submux --model /path/to/model.bin`.

### Using `yay`

```bash
# Optional: install a packaged Whisper model from AUR
yay -S whisper.cpp-model-large-v3-turbo-q5_0

# Optional: visual subtitle editor
yay -S gaupol
```

*(Note: `aegisub` and `subtitlecomposer` are also available in Arch's official `extra` repository via `sudo pacman -S aegisub`.)*

---

## 3. Download ggml Models Manually (Recommended)

Downloading directly from Hugging Face into `~/.cache/whisper-cpp/` matches `whisper-submux`'s default `--model` path with no AUR rebuilds required:

```bash
mkdir -p ~/.cache/whisper-cpp

# Recommended: best accuracy-to-speed balance (~573 MB, fits easily in 4–6 GB VRAM)
curl -fL -o ~/.cache/whisper-cpp/ggml-large-v3-turbo-q5_0.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin
```

Other useful models:
- **Unquantized `large-v3-turbo` (~1.6 GB):** `ggml-large-v3-turbo.bin` (virtually identical WER to `q5_0`, slightly slower on memory-bandwidth-bound GPUs).
- **English-only `medium.en` (`q5_0`, ~539 MB):** `ggml-medium.en-q5_0.bin` (good alternative for noisy English audio).
- **Fast lightweight `base.en` (~148 MB):** `ggml-base.en.bin` (good for quick drafts or CPU-only machines, though noticeably less accurate on stylized voices/accents).

---

## 4. Install `whisper-submux`

```bash
git clone git@github.com:alexbrinister/whisper-submux.git
cd whisper-submux

# Symlink onto your PATH
mkdir -p ~/.local/bin
ln -sf "$PWD/whisper_submux.py" ~/.local/bin/whisper-submux
```

Ensure `~/.local/bin` is in your `$PATH`, then verify:

```bash
whisper-submux --version
whisper-submux --help
```

### Confirming GPU Acceleration Is Active
Run a quick verbose test or check `whisper-cli` directly—you should see:

```text
ggml_vulkan: Found 1 Vulkan devices:
ggml_vulkan: 0 = NVIDIA GeForce GTX 1060 6GB (NVIDIA) ...
load_backend: loaded Vulkan backend from /usr/lib/ggml/libggml-vulkan.so
```

If you ever want to compare against CPU-only inference, pass `--cpu` to `whisper-submux` (which forwards `-ng` to `whisper-cli`).
