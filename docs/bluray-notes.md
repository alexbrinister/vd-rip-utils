# Blu-ray vs. DVD Rip Notes (MakeMKV & `vd-rip-utils`)

When ripping **Blu-rays with MakeMKV**, most discs already ship with clean on-disc English subtitles—unlike older cartoon DVDs that sometimes carry empty Closed Caption headers. When you *do* encounter a Blu-ray missing usable subtitles (import discs, vintage releases, concert Blu-rays, bonus features, or commentary tracks), `vd-rip-utils` supports MakeMKV `.mkv` rips natively with a few important Blu-ray-specific considerations.

---

## 1. Audio Tracks: Multi-Track & Lossless Surround (`makesub`)

| Aspect | DVD Rips | MakeMKV Blu-ray Rips | How `makesub` Handles It |
|---|---|---|---|
| **Audio codecs** | AC-3 (mono/stereo/5.1), LPCM | TrueHD (Atmos), DTS-HD MA, DTS, FLAC, LPCM, E-AC-3 | `ffmpeg` decodes all of them natively to 16 kHz mono WAV before Whisper. |
| **Track count** | Often 1–2 tracks | Frequently 3–6+ tracks (TrueHD 7.1 + AC-3 5.1 core + commentary + foreign dubs) | Use **`-a / --audio-stream`** to select by index (`-a 0`, `-a 1`) or language (`-a eng`). |
| **5.1 / 7.1 surround mixes** | Often mono/stereo | Heavy dynamic range; dialogue sits in the **Center (`FC`)** channel while music/SFX dominate L/R/Surrounds | Standard `-ac 1` works for most discs; for loud action mixes where SFX mask dialogue, pass **`--center-channel`** (`pan=mono\|c0=FC`) to isolate the clean dialogue channel! |
| **Loudness** | Quiet AC-3 dialnorm (`-27` to `-31 dB`) | High dynamic range (quiet dialogue, loud peaks) | Adaptive `--normalize-audio` measures `mean_volume` and boosts only as needed toward `-18 dB` with a soft limiter (`alimiter=limit=0.95`), leaving the original Blu-ray audio untouched. |

Example on a 5.1/7.1 MakeMKV Blu-ray rip:

```bash
makesub /media/Movie_BD.mkv -a eng --center-channel -o /media/srts
```

---

## 2. Subtitles: PGS Bitmaps vs. Text SRT (`muxsub`)

- **Blu-ray on-disc subtitles are PGS (`hdmv_pgs_subtitle`):** Image-based bitmaps (not text).
- **Keep `.mkv` as your container:** Matroska handles PGS, VobSub, ASS, and SRT side-by-side effortlessly. **MP4/M4V cannot store PGS tracks.**
- **Appending alongside existing PGS tracks (`--keep-existing-subs`):**
  If a MakeMKV rip already contains foreign-language PGS tracks or a Forced-only PGS track that you want to keep alongside your new Whisper SRT:
  ```bash
  muxsub /media/Movie_BD.mkv --in-place --srt-dir /media/srts --keep-existing-subs
  ```
  - `muxsub` copies existing subtitle tracks bit-for-bit (`-c:s copy`) while encoding only the newly added track as `subrip`.
  - If `--default-sub` is active, `muxsub` clears the `default` flag on prior subtitle tracks (`-disposition:s -default`) before marking the new SRT track `default`, preventing two competing `default=1` tracks.
  - MKV font/cover-art attachments (`-map 0:t? -c:t copy`), chapters, HDR10/10-bit video, and TrueHD/DTS-HD MA audio are all preserved losslessly.
  - *Note on Dolby Vision Profile 7/8 MKVs:* Modern `ffmpeg` copies Dolby Vision `dovi` side data in Matroska cleanly, though for complex dual-layer FEL/Profile 7 rips, always spot-check playback on your target player (e.g., CoreELEC on Odroid N2+ or Ugoos) before deleting the `*_no-srt.mkv` backup.

---

## 3. Bonus Workflow: OCR'ing On-Disc Blu-ray PGS + `srt-proofread`

If a Blu-ray *does* have an on-disc English PGS track, you don't need Whisper at all to get a text `.srt`—you can OCR the PGS bitmaps directly (using tools like `pgsrip`, `SubtitleEdit`, or `subtile-ocr`), and then run **`srt-proofread`** on the OCR output!

OCR'd Blu-ray subtitles often contain classic optical errors (`I` vs `l`, `rn` vs `m`, missing spaces, broken punctuation). `srt-proofread`'s prompt and sparse-patch architecture handle **both ASR and OCR error correction** while keeping the disc's original frame-accurate PGS timestamps untouched, and `muxsub` can embed the cleaned `.srt` right back into the MKV.
