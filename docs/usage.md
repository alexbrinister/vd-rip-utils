# Usage & Workflows

```text
whisper-submux [INPUTS...] (--in-place | -o DIR | --srt-only) [OPTIONS]
```

`INPUTS` can be any combination of individual video files and/or directories. Supported extensions: `.mkv`, `.mp4`, `.m4v`, `.mov`, `.avi`, `.webm`. Backup files (`*_no-srt.*`) and temp files (`*.remux.tmp.*`) are automatically skipped.

---

## Common Workflows

### 1. In-place remux with backups & archived SRTs (recommended for a season folder)

```bash
# Always preview first with --dry-run
whisper-submux /media/Show/Season3 \
  --in-place \
  --srt-dir /media/Show/Season3/srts \
  --dry-run

# Run for real
whisper-submux /media/Show/Season3 \
  --in-place \
  --srt-dir /media/Show/Season3/srts
```

What this does for each episode (e.g., `E01.mkv`):
1. Extracts a temporary 16 kHz mono WAV with adaptive loudness normalization (untouched original audio).
2. Runs `whisper-cli` on Vulkan GPU with Cross-Attention DTW (`-nfa -dtw large.v3.turbo`).
3. Writes the DTW-aligned, cleaned subtitle to `/media/Show/Season3/srts/E01.srt`.
4. Losslessly remuxes to a temporary file, verifies every stream/chapter/duration/subtitle cue with `ffprobe`, atomically backs up the original as `E01_no-srt.mkv`, and replaces `E01.mkv`.

> **Why archive SRTs in a separate `srts/` subfolder?**
> Players like VLC automatically load any `.srt` sitting right next to a `.mkv`/`.m4v` with the same filename—which would make VLC show *two* identical English tracks (the embedded track + the external sidecar). Keeping `.srt`s in `srts/` avoids duplicate tracks while preserving them for inspection or hand-editing.

---

### 2. Output to a separate directory (originals untouched)

```bash
whisper-submux /media/Show/Season3 \
  --output-dir /media/Show/Season3_subbed \
  --srt-dir /media/Show/Season3_subbed/srts
```

With `-r / --recursive`, relative subdirectory structure is preserved inside `--output-dir` and `--srt-dir`:

```bash
whisper-submux /media/Show \
  --recursive \
  --output-dir /media/Show_subbed
```

---

### 3. Embed-only (no leftover `.srt` files)

Omit both `--srt-dir` and `--keep-srt`:

```bash
whisper-submux /media/Show/E01.mkv --in-place
```

Temporary `.wav`, `.json`, and `.srt` files live in a temporary directory and are deleted automatically when done.

---

### 4. Generate SRTs → hand-edit → fast lossless remux (`--srt-only` + `--remux-only`)

If you want to review or hand-edit subtitles (in a text editor, Aegisub, or Gaupol) before muxing—or fix a typo in an archived `.srt` later and re-embed it in ~1 second:

```bash
# Step 1: Generate aligned SRTs only
whisper-submux /media/Show/Season3 --srt-only --srt-dir /media/Show/Season3/srts

# Step 2: Hand-edit any .srt files in /media/Show/Season3/srts/

# Step 3: Losslessly embed/re-embed without re-running Whisper (~1s per episode)
whisper-submux /media/Show/Season3 \
  --in-place \
  --remux-only \
  --srt-dir /media/Show/Season3/srts
```

> **Idempotent backups:** If `E01_no-srt.mkv` already exists from an earlier `--in-place` run, `whisper-submux` automatically reads the untouched `E01_no-srt.mkv` backup as its clean source and preserves that backup—it will never overwrite your backup with an already-remuxed file.

---

### 5. Using per-show phrase replacement rules

```bash
whisper-submux /media/ScoobyDoo/S3 \
  --in-place \
  --srt-dir /media/ScoobyDoo/S3/srts \
  --replacements ~/.config/whisper-submux/scooby_doo_rules.json
```

See [docs/configuration.md](configuration.md) for the JSON schema.

---

### 6. Handling non-English audio or forcing CPU mode

```bash
# Spanish audio, CPU-only with 8 threads, non-default subtitle track
whisper-submux /media/Movie.mkv \
  --output-dir /media/out \
  --lang es \
  --sub-title "Spanish (Whisper)" \
  --no-default-sub \
  --cpu \
  --threads 8
```

---

## Container & Subtitle Behavior

| Container | Subtitle Codec Embedded | Notes |
|---|---|---|
| `.mkv`, `.webm` | `subrip` (`-c:s srt`) | Native UTF-8 SRT inside Matroska; best compatibility with VLC, Kodi/CoreELEC (e.g., Odroid N2+), Plex, Jellyfin, and mpv. |
| `.mp4`, `.m4v`, `.mov` | `mov_text` (`tx3g`, `-c:s mov_text`) | Standard MP4/QuickTime soft subtitle track; adds `-movflags +faststart`. |

- **`--default-sub` (default) vs. burn-in:** Marking the subtitle track `default` only sets the container's soft `FlagDefault=1` metadata bit so players display subtitles automatically on playback. It does **not** burn subtitles into the video pixels—you can always disable or toggle subtitles off in your player. Pass `--no-default-sub` if you prefer subtitles off until manually selected.
- **Preserved streams:** Video (`-c:v copy`), all audio tracks (`-map 0:a? -c:a copy`), container/stream metadata (`-map_metadata 0`), and all chapters (`-map_chapters 0`) are preserved losslessly. By default, existing subtitle tracks are replaced; pass `--keep-existing-subs` to append the new track alongside existing tracks.

---

## Complete CLI Flag Reference

### Inputs & Output Mode
| Flag | Default | Description |
|---|---|---|
| `inputs` | *(required)* | One or more video files and/or directories. |
| `-r, --recursive` | off | Recursively scan input directories. |
| `--in-place` | — | Atomically replace input videos after `ffprobe` verification. |
| `-o, --output-dir DIR` | — | Write remuxed videos to `DIR` (originals untouched). |
| `--srt-only` | — | Generate aligned `.srt` files without remuxing videos. |
| `--remux-only` | off | Skip Whisper and remux existing `.srt` files. |
| `--backup-suffix SUFFIX` | `_no-srt` | Backup filename suffix in `--in-place` mode. |
| `--no-backup` | off | Skip creating backup files in `--in-place` mode. |
| `--skip-existing` | off | Skip files that already have a subtitle stream (or existing output file). |

### SRT & Subtitle Metadata
| Flag | Default | Description |
|---|---|---|
| `--srt-dir DIR` | — | Archive generated `.srt` files here (or read from here with `--remux-only`). |
| `--keep-srt` | off | Save `.srt` sidecar next to each output video. |
| `--lang CODE` | `en` | Spoken language passed to Whisper (`en`, `es`, `fr`, `auto`, etc.). |
| `--sub-lang ISO639_2` | auto | 3-letter container language tag (`eng`, `spa`, etc.; auto-mapped from `--lang`). |
| `--sub-title TITLE` | `English (Whisper)` | Track title shown in VLC/Kodi/Plex subtitle menus. |
| `--default-sub / --no-default-sub` | `--default-sub` | Set container `default` disposition flag (soft & toggleable). |
| `--keep-existing-subs` | off | Append new subtitle track instead of replacing existing subtitle tracks. |

### Whisper, DTW Alignment & Post-Processing
| Flag | Default | Description |
|---|---|---|
| `-m, --model PATH` | `~/.cache/whisper-cpp/ggml-large-v3-turbo-q5_0.bin` | Path to ggml Whisper model file. |
| `--dtw PRESET` | `auto` | `whisper-cli -dtw` preset (`auto` infers from model name). |
| `--no-dtw` | off | Disable DTW alignment (faster, but early-start drift remains). |
| `--cpu` | off | Force CPU inference (passes `-ng` to `whisper-cli`). |
| `-t, --threads N` | `6` | CPU threads for `whisper-cli`. |
| `-bs, --beam-size N` | `5` | Beam search width. |
| `-mc, --max-context N` | `0` | Max previous-window text context tokens (`0` prevents repetition loops). |
| `--prompt TEXT` | — | Optional initial prompt (use with `--max-context 64+` so it isn't truncated). |
| `--suppress-nst / --no-suppress-nst` | enabled | Suppress non-speech tokens (`[MUSIC]`, etc.). |
| `--normalize-audio / --no-normalize-audio` | enabled | Adaptively normalize quiet temp WAVs toward `-18 dB`. |
| `--lead-in SEC` | `0.30` | Lead-in padding subtracted from first DTW token timestamp. |
| `--min-duration SEC` | `0.85` | Minimum subtitle display duration. |
| `--phantom-filter / --no-phantom-filter` | enabled | Filter known full-window / end-credits phantom hallucinations. |
| `--replacements PATH` | — | JSON phrase-replacement ruleset file. |

### Diagnostics
| Flag | Default | Description |
|---|---|---|
| `--dry-run` | off | Print exact planned source/output/backup/SRT paths without modifying anything. |
| `--keep-temp` | off | Preserve temporary WAV and DTW JSON files for inspection. |
| `-v, --verbose` | off | Stream full `whisper-cli` stdout/stderr. |
| `--version` | — | Print script version and exit. |
