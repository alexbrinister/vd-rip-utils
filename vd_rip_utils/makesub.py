"""makesub: Generate Cross-Attention DTW-aligned SRT subtitles with whisper.cpp."""

from __future__ import annotations

import argparse
import dataclasses
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

from . import __version__
from .common import (
    DEFAULT_MODEL,
    ISO639_1_TO_2,
    ReplacementRule,
    SrtCue,
    apply_replacement_rules,
    check_dependencies,
    discover_videos,
    ffprobe_info,
    load_replacement_rules,
    write_srt,
)

PHANTOM_RE = re.compile(
    r"^(the end\.?|thank(s| you)?( for watching)?\.?|we'll see you next (time|week)\.?|"
    r"we'll be right back\.?|see you next (time|week)\.?|to be continued\.{0,3}|"
    r"subscribe\.?|subtitles by .*|amara\.org.*|copyright .*|you\.?|\.+|♪+)$",
    re.IGNORECASE,
)

PURE_PUNCT_RE = re.compile(r"^[.\s♪\-–—…]+$")


@dataclasses.dataclass
class AlignmentStats:
    total_segments: int = 0
    output_cues: int = 0
    dropped: int = 0
    dtw_aligned: int = 0
    shift_sum_sec: float = 0.0
    phrase_fixes: int = 0

    @property
    def avg_shift_sec(self) -> float:
        return self.shift_sum_sec / self.dtw_aligned if self.dtw_aligned else 0.0


def infer_dtw_preset(model_path: Path) -> str | None:
    """Infer the whisper-cli -dtw preset name from a ggml model filename."""
    name = model_path.name.lower()
    presets = [
        ("large-v3-turbo", "large.v3.turbo"),
        ("large-v3", "large.v3"),
        ("large-v2", "large.v2"),
        ("large-v1", "large.v1"),
        ("medium.en", "medium.en"),
        ("medium", "medium"),
        ("small.en", "small.en"),
        ("small", "small"),
        ("base.en", "base.en"),
        ("base", "base"),
        ("tiny.en", "tiny.en"),
        ("tiny", "tiny"),
    ]
    for token, preset in presets:
        if token in name:
            return preset
    return None


def resolve_audio_stream(media_path: Path, selector: str) -> tuple[str, int, str]:
    """Resolve an audio stream selector ('0', 'eng', etc.) to (ffmpeg_map, channels, layout).

    Supports multi-track Blu-ray rips by matching either numeric audio track index
    (e.g., '0', '1') or ISO 639 language tag (e.g., 'eng', 'en', 'jpn').
    """
    info = ffprobe_info(media_path)
    audios = [s for s in info.get("streams", []) if s.get("codec_type") == "audio"]
    if not audios:
        raise RuntimeError(f"No audio stream found in {media_path}")

    chosen_idx = 0
    sel = selector.strip().lower()
    if sel.isdigit():
        idx = int(sel)
        if idx < 0 or idx >= len(audios):
            raise RuntimeError(f"Audio track index {idx} out of range (file has {len(audios)} audio track(s))")
        chosen_idx = idx
    else:
        target_lang = ISO639_1_TO_2.get(sel, sel)
        matched = None
        for i, stream in enumerate(audios):
            tag_lang = str(stream.get("tags", {}).get("language", "")).lower()
            if tag_lang in {sel, target_lang}:
                matched = i
                break
        if matched is None:
            avail = [str(s.get("tags", {}).get("language", "und")) for s in audios]
            raise RuntimeError(f"No audio track matching language '{selector}' in {media_path} (available: {avail})")
        chosen_idx = matched

    s = audios[chosen_idx]
    channels = int(s.get("channels", 1))
    layout = str(s.get("channel_layout", ""))
    return f"0:a:{chosen_idx}", channels, layout


def detect_mean_volume_db(media_path: Path, audio_map: str, pre_filter: str | None = None) -> float | None:
    """Measure mean audio volume in dB using ffmpeg's volumedetect filter."""
    af = f"{pre_filter},volumedetect" if pre_filter else "volumedetect"
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(media_path), "-map", audio_map, "-vn", "-af", af, "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=False,
    )
    m = re.search(r"mean_volume:\s*([-\d.]+)\s*dB", proc.stderr)
    return float(m.group(1)) if m else None


def extract_normalized_wav(
    media_path: Path,
    wav_path: Path,
    *,
    audio_selector: str = "0",
    center_channel: bool = False,
    normalize: bool = True,
    target_mean_db: float = -18.0,
) -> tuple[float, float, str]:
    """Extract 16 kHz mono WAV with optional 5.1/7.1 center isolation & adaptive gain.

    Returns (duration_sec, applied_gain_db, note).
    """
    audio_map, channels, layout = resolve_audio_stream(media_path, audio_selector)
    filters: list[str] = []
    note = f"{audio_map}({channels}ch)"

    # Isolate FC (dialogue center channel) on 5.1/7.1 surround tracks if requested
    if center_channel and channels >= 5 and ("5.1" in layout or "7.1" in layout or "FC" in layout or channels in (6, 8)):
        filters.append("pan=mono|c0=FC")
        note += "[FC]"

    gain_db = 0.0
    if normalize:
        pre = ",".join(filters) if filters else None
        mean_db = detect_mean_volume_db(media_path, audio_map, pre_filter=pre)
        if mean_db is not None:
            needed = target_mean_db - mean_db
            if needed >= 1.5:
                gain_db = min(15.0, needed)
                filters.append(f"volume={gain_db:.1f}dB")
                filters.append("alimiter=limit=0.95")

    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(media_path), "-map", audio_map, "-vn", "-ac", "1", "-ar", "16000"]
    if filters:
        cmd += ["-af", ",".join(filters)]
    cmd.append(str(wav_path))
    subprocess.run(cmd, check=True)

    with wave.open(str(wav_path), "rb") as wf:
        duration_sec = wf.getnframes() / wf.getframerate()
    return duration_sec, gain_db, note


def run_whisper_cli(
    wav_path: Path,
    json_prefix: Path,
    *,
    model_path: Path,
    dtw_preset: str | None,
    use_cpu: bool,
    threads: int,
    language: str,
    beam_size: int,
    max_context: int,
    prompt: str | None,
    suppress_nst: bool,
    verbose: bool,
) -> Path:
    cmd = [
        "whisper-cli",
        "-m",
        str(model_path),
        "-f",
        str(wav_path),
        "-t",
        str(threads),
        "-l",
        language,
        "-bs",
        str(beam_size),
        "-mc",
        str(max_context),
        "-ojf",
        "-of",
        str(json_prefix),
    ]
    if dtw_preset:
        cmd += ["-nfa", "-dtw", dtw_preset]
    if use_cpu:
        cmd.append("-ng")
    if suppress_nst:
        cmd.append("-sns")
    if prompt:
        cmd += ["--prompt", prompt]
    if not verbose:
        cmd.append("-np")

    stdout = None if verbose else subprocess.DEVNULL
    stderr = None if verbose else subprocess.DEVNULL
    subprocess.run(cmd, check=True, stdout=stdout, stderr=stderr)
    return Path(f"{json_prefix}.json")


def dtw_json_to_srt(
    data: dict,
    audio_duration: float,
    out_srt: Path,
    *,
    lead_in_sec: float = 0.30,
    min_cue_dur_sec: float = 0.85,
    filter_phantoms: bool = True,
    rules: list[ReplacementRule] | None = None,
) -> AlignmentStats:
    """Convert whisper-cli -ojf JSON (with DTW token timestamps) into an aligned SRT file."""
    rules = rules or []
    segs = data.get("transcription", [])
    stats = AlignmentStats(total_segments=len(segs))

    norm_texts = [re.sub(r"[^a-z0-9]+", " ", s.get("text", "").lower()).strip() for s in segs]
    raw_cues: list[list] = []

    for idx, seg in enumerate(segs):
        offsets = seg.get("offsets", {})
        raw_from_ms = offsets.get("from", 0)
        raw_to_ms = offsets.get("to", 0)
        sf = raw_from_ms / 1000.0
        st = min(raw_to_ms / 1000.0, audio_duration)
        orig_txt = seg.get("text", "").strip()

        if not orig_txt or PURE_PUNCT_RE.match(orig_txt) or (st - sf) <= 0.05:
            stats.dropped += 1
            continue

        if filter_phantoms:
            is_full_window = (raw_to_ms - raw_from_ms) >= 20_000
            is_end_credits = sf >= max(0.0, audio_duration - 30.0)
            if (is_full_window or is_end_credits) and PHANTOM_RE.match(orig_txt):
                stats.dropped += 1
                continue

        toks = [
            t
            for t in seg.get("tokens", [])
            if not str(t.get("text", "")).startswith("[_") and str(t.get("text", "")).strip()
        ]
        dtws = [t["t_dtw"] / 100.0 for t in toks if isinstance(t.get("t_dtw"), (int, float)) and t["t_dtw"] >= 0]

        # Drop silence-gap ghost repetitions whose DTW timestamps point past seg_end
        if dtws and dtws[0] > st + 0.5:
            cur_norm = norm_texts[idx]
            if cur_norm and cur_norm in norm_texts[idx + 1 : idx + 4]:
                stats.dropped += 1
                continue

        new_sf = sf
        if dtws:
            d0 = dtws[0]
            if sf < d0 < st - 0.10:
                cand_sf = max(sf, d0 - lead_in_sec)
                words = orig_txt.split()
                min_dur = min(st - sf, max(min_cue_dur_sec, len(words) * 0.22))
                if st - cand_sf < min_dur:
                    cand_sf = max(sf, st - min_dur)
                if cand_sf - sf >= 0.15:
                    stats.dtw_aligned += 1
                    stats.shift_sum_sec += cand_sf - sf
                    new_sf = cand_sf

        fixed_txt = apply_replacement_rules(orig_txt, new_sf, rules)
        if not fixed_txt or PURE_PUNCT_RE.match(fixed_txt):
            stats.dropped += 1
            continue
        if fixed_txt != orig_txt:
            stats.phrase_fixes += 1

        raw_cues.append([new_sf, st, fixed_txt])

    cues: list[SrtCue] = []
    for i, (sf, st, txt) in enumerate(raw_cues):
        if cues and sf < cues[-1].end_sec:
            sf = cues[-1].end_sec
        if st - sf <= 0.05:
            stats.dropped += 1
            continue
        next_sf = raw_cues[i + 1][0] if i + 1 < len(raw_cues) else audio_duration
        if (st - sf) < min_cue_dur_sec and next_sf > st + 0.10:
            st = min(next_sf - 0.05, sf + min_cue_dur_sec, audio_duration)
        cues.append(SrtCue(index=len(cues) + 1, start_sec=sf, end_sec=st, text=txt))

    write_srt(cues, out_srt)
    stats.output_cues = len(cues)
    return stats


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="makesub",
        description="Generate Cross-Attention DTW-aligned .srt subtitles from video files using whisper.cpp.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("inputs", nargs="+", help="One or more video files and/or directories.")
    p.add_argument("-r", "--recursive", action="store_true", help="Recursively scan input directories.")

    out_grp = p.add_argument_group("Output options")
    out_grp.add_argument(
        "-o",
        "--output-dir",
        default=None,
        help="Write generated .srt files into this directory (default: write alongside each input video).",
    )
    out_grp.add_argument("--skip-existing", action="store_true", help="Skip videos whose output .srt already exists.")
    out_grp.add_argument(
        "--backup-suffix",
        default="_no-srt",
        help="Ignore backup videos ending with this suffix when scanning directories.",
    )

    aud_grp = p.add_argument_group("Audio extraction & Blu-ray options")
    aud_grp.add_argument(
        "-a",
        "--audio-stream",
        default="0",
        help="Audio track to transcribe: numeric index (e.g., 0, 1) or ISO 639 language code (e.g., eng, jpn).",
    )
    aud_grp.add_argument(
        "--center-channel",
        action="store_true",
        help="Isolate Center (FC) dialogue channel on 5.1/7.1 surround tracks (useful for loud Blu-ray action mixes).",
    )
    aud_grp.add_argument(
        "--normalize-audio",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Adaptively boost quiet temp WAV audio toward -18 dB (handles DVD AC-3 dialnorm; source video untouched).",
    )

    w_grp = p.add_argument_group("Whisper, DTW alignment & post-processing")
    w_grp.add_argument("-m", "--model", default=str(DEFAULT_MODEL), help="Path to ggml Whisper model (.bin).")
    w_grp.add_argument("--dtw", default="auto", help="whisper-cli -dtw preset ('auto' infers from model filename).")
    w_grp.add_argument("--no-dtw", action="store_true", help="Disable DTW token alignment (faster, looser starts).")
    w_grp.add_argument("--cpu", action="store_true", help="Force CPU inference (passes -ng to whisper-cli).")
    w_grp.add_argument("-t", "--threads", type=int, default=6, help="CPU threads for whisper-cli.")
    w_grp.add_argument("-l", "--lang", default="en", help="Spoken language code for Whisper (e.g., en, es, ja, auto).")
    w_grp.add_argument("-bs", "--beam-size", type=int, default=5, help="Beam size for decoding.")
    w_grp.add_argument(
        "-mc",
        "--max-context",
        type=int,
        default=0,
        help="Max previous-window text context tokens (0 prevents repetition loops on music/action scenes).",
    )
    w_grp.add_argument("--prompt", default=None, help="Optional initial prompt (use with --max-context 64+).")
    w_grp.add_argument(
        "--suppress-nst",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Suppress non-speech tokens like [MUSIC] / (screaming).",
    )
    w_grp.add_argument("--lead-in", type=float, default=0.30, help="Seconds subtracted from first DTW token timestamp.")
    w_grp.add_argument("--min-duration", type=float, default=0.85, help="Minimum subtitle display duration (seconds).")
    w_grp.add_argument(
        "--phantom-filter",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Drop known Whisper phantom hallucinations on 30s silence windows and end credits.",
    )
    w_grp.add_argument("--replacements", default=None, help="Optional JSON file with regex phrase replacement rules.")

    misc = p.add_argument_group("Diagnostics")
    misc.add_argument("--dry-run", action="store_true", help="Preview planned outputs without running Whisper.")
    misc.add_argument("--keep-temp", action="store_true", help="Keep temp WAV and DTW JSON files for debugging.")
    misc.add_argument("-v", "--verbose", action="store_true", help="Show full whisper-cli output.")
    misc.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    model_path = Path(args.model).expanduser().resolve()
    dtw_preset: str | None = None
    if not args.no_dtw:
        if args.dtw == "auto":
            dtw_preset = infer_dtw_preset(model_path)
            if dtw_preset is None:
                print(f"Warning: could not infer --dtw preset from {model_path.name}; disabling DTW.", file=sys.stderr)
        else:
            dtw_preset = args.dtw

    if args.prompt and args.max_context == 0:
        print(
            "Note: whisper-cli truncates --prompt when --max-context=0; consider --max-context 64 if using --prompt.",
            file=sys.stderr,
        )

    rules = load_replacement_rules(Path(args.replacements).expanduser().resolve()) if args.replacements else []
    videos = discover_videos(args.inputs, recursive=args.recursive, backup_suffix=args.backup_suffix)
    if not videos:
        print("No matching video files found.", file=sys.stderr)
        return 1

    out_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else None
    jobs = [
        (vid, rel, (out_dir / rel.with_suffix(".srt")) if out_dir else vid.with_suffix(".srt"))
        for vid, rel in videos
    ]

    if args.dry_run:
        print(
            f"Dry run (makesub): {len(jobs)} file(s) | model={model_path.name} | "
            f"dtw={dtw_preset or 'off'} | backend={'CPU' if args.cpu else 'GPU/Vulkan'} | rules={len(rules)}"
        )
        for i, (vid, _, srt) in enumerate(jobs, 1):
            print(f"  [{i}/{len(jobs)}] {vid} -> {srt}")
        return 0

    check_dependencies(["ffmpeg", "ffprobe", "whisper-cli"])
    if not model_path.exists():
        print(f"Error: Whisper model not found: {model_path}", file=sys.stderr)
        return 1

    t_all = time.time()
    processed = 0
    skipped = 0
    failed: list[tuple[Path, str]] = []

    print(
        f"makesub: {len(jobs)} file(s) | model={model_path.name} | dtw={dtw_preset or 'off'} | "
        f"backend={'CPU' if args.cpu else 'GPU/Vulkan'}",
        flush=True,
    )

    tmp_root = Path(tempfile.mkdtemp(prefix="makesub_"))
    try:
        for idx, (vid, rel, out_srt) in enumerate(jobs, 1):
            label = f"[{idx}/{len(jobs)}] {rel}"
            try:
                if args.skip_existing and out_srt.exists():
                    print(f"{label} -> SKIP ({out_srt.name} exists)", flush=True)
                    skipped += 1
                    continue

                t0 = time.time()
                work_dir = tmp_root / f"job_{idx:04d}"
                work_dir.mkdir(parents=True, exist_ok=True)
                wav_path = work_dir / "audio.wav"

                duration_sec, gain_db, aud_note = extract_normalized_wav(
                    vid,
                    wav_path,
                    audio_selector=args.audio_stream,
                    center_channel=args.center_channel,
                    normalize=args.normalize_audio,
                )
                json_path = run_whisper_cli(
                    wav_path,
                    work_dir / "whisper",
                    model_path=model_path,
                    dtw_preset=dtw_preset,
                    use_cpu=args.cpu,
                    threads=args.threads,
                    language=args.lang,
                    beam_size=args.beam_size,
                    max_context=args.max_context,
                    prompt=args.prompt,
                    suppress_nst=args.suppress_nst,
                    verbose=args.verbose,
                )
                dtw_data = json.loads(json_path.read_text(encoding="utf-8"))
                stats = dtw_json_to_srt(
                    dtw_data,
                    duration_sec,
                    out_srt,
                    lead_in_sec=args.lead_in,
                    min_cue_dur_sec=args.min_duration,
                    filter_phantoms=args.phantom_filter,
                    rules=rules,
                )
                if not args.keep_temp:
                    wav_path.unlink(missing_ok=True)
                    json_path.unlink(missing_ok=True)

                elapsed = time.time() - t0
                gain_str = f" +{gain_db:.0f}dB" if gain_db > 0 else ""
                print(
                    f"{label} ({elapsed:.1f}s) | {aud_note}{gain_str} | "
                    f"cues={stats.output_cues} dtw={stats.dtw_aligned}(+{stats.avg_shift_sec:.2f}s) "
                    f"fixes={stats.phrase_fixes} dropped={stats.dropped} -> {out_srt.name}",
                    flush=True,
                )
                processed += 1
            except Exception as exc:
                print(f"{label} -> FAILED: {exc}", file=sys.stderr, flush=True)
                failed.append((vid, str(exc)))
    finally:
        if args.keep_temp:
            print(f"Kept temporary directory: {tmp_root}", flush=True)
        else:
            shutil.rmtree(tmp_root, ignore_errors=True)

    print(
        f"\nDone in {(time.time() - t_all) / 60.0:.1f}m: {processed} succeeded, {skipped} skipped, {len(failed)} failed.",
        flush=True,
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
