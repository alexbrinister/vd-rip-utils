# Subtitle Alignment Deep Dive: Why Whisper Drifts Early and How DTW Fixes It

If you run stock Whisper on TV episodes or movies, you'll frequently see a frustrating pattern: **subtitles pop onto the screen 2–15 seconds before the character opens their mouth, yet disappear at the exact moment the character finishes speaking.**

This document explains *why* Whisper behaves this way natively, why simple Voice Activity Detection (VAD) fixes break down on real-world media (especially DVD audio and cartoons), and how `whisper-submux` solves it directly against the audio using **Cross-Attention Dynamic Time Warping (DTW)**.

---

## 1. Why Whisper Can't Align Start Times Natively

### Fixed 30-second encoder windows
Whisper's audio encoder does not process audio continuously frame-by-frame like a traditional HMM or CTC speech recognizer. Instead, it always converts input audio into a **fixed 30-second log-mel spectrogram** (1,500 frames at 20 ms per frame) and encodes that entire 30-second block before the decoder generates any text.

### Timestamps are predicted as coarse text tokens
Whisper has no dedicated acoustic forced-alignment head in standard decoding. Instead, timestamps are represented as **special vocabulary tokens** (`<|0.00|>`, `<|0.02|>`, ..., `<|30.00|>`) that the autoregressive text decoder emits at segment boundaries interleaved with text:

```text
<|startoftranscript|><|en|><|transcribe|><|0.00|> Scooby, Shaggy, come here!<|14.86|>
```

Those timestamp tokens are trained weakly on internet caption datasets where captions frequently linger across pauses or begin slightly early.

### Why start times drift early while end times stay accurate
When a 30-second window starts with silence, music, thunder, or sound effects (e.g., 12 seconds of background score before a character speaks at `t = 12.5s`):

1. **Opening timestamp bias:** Immediately after `<|startoftranscript|>` (or right after the previous cue's closing token), Whisper's decoder has a very strong prior to emit `<|0.00|>` (or reuse the previous segment's end timestamp) rather than skipping ahead to `<|12.50|>`.
2. **Closing timestamp clarity:** Once the decoder finishes generating the words of the utterance, its cross-attention sees the acoustic drop-off and following pause right after the last syllable, so it reliably predicts an accurate closing timestamp token (`<|14.86|>`).

The result: a cue like `00:09:09,920 --> 00:09:24,860` (`14.94s`) for a 4-word line (`"Scooby, Shaggy, come here!"`) that was actually spoken from `00:09:23,100` to `00:09:24,800`.

---

## 2. Why VAD Alone Falls Short

Voice Activity Detection (such as Silero VAD) seems like the obvious fix—detect where speech starts, skip silence, and tighten timestamps. In practice, testing on real DVD rips (1978 *Scooby-Doo!* episodes) uncovered **three distinct failure modes**:

### Failure Mode A: Quiet DVD AC3 loudness (`dialnorm`)
Untouched DVD Dolby Digital (AC3) audio tracks use dialogue normalization (`dialnorm`, typically `-27 dB` to `-31 dB`). In our test episode, `ffmpeg -af volumedetect` measured:
- `mean_volume: -29.9 dB`
- `max_volume: -7.1 dB`

Because Silero VAD is trained primarily on `-16 dB` to `-20 dB` speech, running VAD at its default threshold (`0.50`) on raw DVD AC3 audio caused it to discard **82.4% of the episode**—erasing the first 5 minutes of real dialogue and clipping sentence openings.

*Fix in `whisper-submux`:* Before transcription, `whisper-submux` measures `mean_volume` with `volumedetect` and adaptively boosts the **temporary 16 kHz WAV** toward `-18 dB` (clamped to `0..+15 dB` with a soft limiter `alimiter=limit=0.95`). The original video's AC3/AAC audio stream is never modified.

### Failure Mode B: `whisper.cpp --vad` audio-splicing timestamp corruption
`whisper.cpp`'s built-in `--vad` flag extracts speech chunks, **concatenates them end-to-end into a single spliced buffer**, transcribes that compressed buffer, and remaps segment timestamps back via a lookup table.

Whenever a single Whisper segment crosses a splice boundary between two speech chunks separated by silence/music, its start time gets mapped back to the *end of the previous speech chunk minutes earlier*—producing unwatchable mega-cues such as:

```srt
1
00:00:01,410 --> 00:02:25,800
Ooh! Brand new show! ... Scooby and I found a place that sells mile-long!
```

### Failure Mode C: Non-speech sounds fool standalone VAD
Even when running Silero VAD frame-by-frame (32 ms steps) *outside* Whisper as a post-processor on existing `.srt` cues:
- **False positives on SFX:** Cartoon snoring, thunder, creaking doors, and laugh tracks inside a cue's leading silence trigger VAD early. On `E16 #149` (`09:09.92 --> 09:24.86`), Silero VAD peaked at `0.81` right at `09:09.95` even though `"Scooby, Shaggy, come here!"` wasn't spoken until `09:23.10`.
- **False negatives on noisy speech:** During rain, traffic, or shouting over chase music (`E09 #10–12`), Silero VAD's probability stayed at `0.01–0.02`, completely missing real spoken lines.

---

## 3. The Solution: Cross-Attention Dynamic Time Warping (DTW)

Rather than asking a separate model *"is there generic speech-like energy here?"*, **Cross-Attention DTW** asks Whisper itself: **"Which exact 20 ms audio frames did you attend to when generating the phonemes of these specific words?"**

### How it works inside `whisper.cpp`

1. **Materializing cross-attention weights (`-nfa`):**
   Modern `whisper.cpp` enables Flash Attention (`-fa`) by default. Flash Attention fuses $QK^T$ inside GPU SRAM for speed, which means the full `(decoder_tokens × 1500_frames)` cross-attention matrix is never written to memory. Passing **`-nfa` (`--no-flash-attn`)** disables Flash Attention so `whisper.cpp` can record the cross-attention maps during decoding.
2. **Pre-calibrated alignment heads (`-dtw <preset>`):**
   Not all Transformer attention heads track temporal alignment—specific heads in each Whisper model specialize in monotonic acoustic-to-token alignment (discovered by OpenAI's word-timestamp research). Passing `-dtw large.v3.turbo` (auto-inferred by `whisper-submux` from the model filename) selects those exact heads.
3. **Dynamic Time Warping path:**
   `whisper.cpp` runs DTW over the averaged alignment-head weights to compute a monotonic minimum-cost alignment between every generated token and its corresponding 20 ms mel frame, exporting a per-token `t_dtw` timestamp (in 10 ms units) via **`-ojf`** (full JSON output).

Because DTW tracks the *actual words Whisper decoded*, it ignores thunder, rain, snoring, and chase music that don't match the spoken phonemes:

| Cue | Raw Whisper Segment | Silero VAD Frame Onset | Cross-Attention DTW (`t_dtw[0]`) |
|---|---|---|---|
| `E09 #1`: Theme song line 1 | `00:00:00.00 --> 00:00:18.04` | triggered on intro music | **`00:00:15.06`** (exact singing start) |
| `E09 #15`: `"Cal! Hey, taxi!"` | `00:01:56.74 --> 00:02:09.42` | missed (`maxP = 0.02`) | **`00:02:08.00`** (+11.3 s tighter) |
| `E16 #149`: `"Scooby, Shaggy, come here!"` | `00:09:09.92 --> 00:09:24.86` | `00:09:09.95` (fooled by SFX) | **`00:09:23.10`** (+13.2 s tighter) |

---

## 4. Post-Processing Pipeline in `whisper-submux`

Raw DTW JSON still has a few quirks that `whisper_submux.py` cleans up automatically:

1. **Start-time tightening with lead-in padding (`--lead-in`, default `0.30s`):**
   DTW's `t_dtw[0]` typically lands near the center or end of the first spoken syllable (~250–350 ms *after* true acoustic onset). Meanwhile, `t_dtw[-1]` can occasionally overshoot into trailing silence, whereas Whisper's native `seg_end` is already tight. So `whisper-submux` computes:
   ```text
   new_start = max(seg_start, t_dtw[0] - lead_in)
   new_end   = seg_end
   ```
   while ensuring a minimum readable display duration (`max(0.85s, words * 0.22s)`).
2. **DTW-powered ghost-repetition removal:**
   Occasionally, across a long silent gap (e.g., 25 seconds before someone calls out `"Scooby-Doo, where are you?"`), Whisper hallucinates 2–4 repeated copies of the upcoming line before the real utterance. When this happens, **all of the ghost copies' DTW timestamps point past their own `seg_end`** (`t_dtw[0] > seg_end + 0.5s`) directly to the real utterance later on. `whisper-submux` detects `t_dtw[0] > seg_end + 0.5s` paired with matching text in the next 1–3 cues and drops the ghost copies—without touching legitimate repeated dialogue.
3. **Repetition-loop suppression (`-mc 0 -sns`):**
   Passing `-mc 0` disables conditioning each 30-second window on the prior window's text, eliminating runaway hallucination loops during instrumental chase scenes (dropping temperature fallbacks on `E09` from **116 → 2**). `-sns` suppresses non-speech tags like `[MUSIC]` or `(screaming)`.
4. **End-credits & full-window phantom cleanup:**
   Drops known Whisper phantom lines (`"Thank you."`, `"The End"`, `"We'll see you next week."`, `"."`, `"you"`) when they span a full 20–30 s window or appear in the final 30 seconds of instrumental credits.
5. **Overlap prevention & optional phrase rules:**
   Clamps overlapping cue boundaries, gently extends ultra-short cues (`< 0.85s`) into following silence if room exists, and applies any user-defined regex rules from `--replacements`.

---

## 5. Real-World Benchmarks (CPU vs. Vulkan GPU)

Measured on a **22m33s (1,352.8 s)** episode (`Scooby-Doo! Where Are You?` S3E09) on Arch Linux with an **Intel Core i7-8700K** (6 physical cores / 12 threads) and an **NVIDIA GeForce GTX 1060 6GB** (Pascal `sm_61`, `ggml-vulkan`):

| Model | Backend & Mode | Total Time | Speed | Encode Pass | Speedup vs. CPU |
|---|---|---:|---:|---:|---:|
| `ggml-base.en.bin` (147 MB) | `whisper-cli` CPU (`-t 6 -bs 5`) | 92.2 s (1m32s) | 14.7× | 449 ms/win | 1.00× |
| `ggml-base.en.bin` (147 MB) | `whisper-cli` **Vulkan** | 58.6 s (0m59s) | 23.1× | 206 ms/win | **1.57×** |
| `ggml-large-v3-turbo-q5_0.bin` (573 MB) | `whisper-cli` CPU (`-t 6 -bs 5`) | 1,041.0 s (17m21s) | 1.3× | 12,132 ms/win | 1.00× |
| `ggml-large-v3-turbo-q5_0.bin` (573 MB) | `whisper-cli` **Vulkan** (no DTW, `-mc -1`) | 169.5 s (2m50s) | 8.0× | 1,413 ms/win | **6.14×** |
| `ggml-large-v3-turbo-q5_0.bin` (573 MB) | `whisper-cli` **Vulkan** (no DTW, `-mc 0 -sns`) | 91.8 s (1m32s) | 14.7× | 1,412 ms/win | **11.3×** |
| `ggml-large-v3-turbo-q5_0.bin` (573 MB) | `whisper-cli` **Vulkan + DTW** (`-nfa -dtw -mc 0 -sns`) | **~124 s (2m04s)** | **~10.9×** | ~1,415 ms/win | **~8.4×** |

Across all 16 episodes of Season 3, Vulkan + DTW completed in ~33 minutes total, tightening **1,744 early-starting cues** by an average of **+1.0 s to +2.5 s** per episode while using <1 GB of VRAM.
