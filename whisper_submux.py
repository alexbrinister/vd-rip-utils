#!/usr/bin/env python3
"""whisper-submux: Generate DTW-aligned subtitles with whisper.cpp and losslessly remux them.

Uses whisper-cli (whisper.cpp with Vulkan/GPU or CPU), Cross-Attention Dynamic Time
Warping (-dtw) for word-accurate start-time alignment directly against the audio,
optional JSON phrase-replacement rules, and lossless ffmpeg remuxing with full
ffprobe verification.

Zero third-party Python dependencies (Python 3.10+ standard library only).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from typing import Iterable

__version__ = "1.0.0"

VIDEO_EXTENSIONS = {".mkv", ".mp4", ".m4v", ".mov", ".avi", ".webm"}
DEFAULT_MODEL = Path.home() / ".cache" / "whisper-cpp" / "ggml-large-v3-turbo-q5_0.bin"

# Known Whisper hallucinations emitted across long silence/music/end-credits windows
PHANTOM_RE = re.compile(
    r"^(the end\.?|thank(s| you)?( for watching)?\.?|we'll see you next (time|week)\.?|"
    r"we'll be right back\.?|see you next (time|week)\.?|to be continued\.{0,3}|"
    r"subscribe\.?|subtitles by .*|amara\.org.*|copyright .*|you\.?|\.+|♪+)$",
    re.IGNORECASE,
)

PURE_PUNCT_RE = re.compile(r"^[.\s♪\-–—…]+$")

# Mapping from 2-letter Whisper language codes to ISO 639-2 container metadata tags
ISO639_1_TO_2 = {
    "en": "eng",
    "es": "spa",
    "fr": "fra",
    "de": "deu",
    "it": "ita",
    "pt": "por",
    "ja": "jpn",
    "ko": "kor",
    "zh": "zho",
    "ru": "rus",
    "nl": "nld",
    "pl": "pol",
    "sv": "swe",
    "no": "nor",
    "da": "dan",
    "fi": "fin",
    "auto": "und",
}


@dataclasses.dataclass
class ReplacementRule:
    pattern: re.Pattern[str]
    replacement: str
    min_start_sec: float | None = None
    max_start_sec: float | None = None
    description: str = ""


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


@dataclasses.dataclass
class FileJob:
    input_path: Path
    rel_path: Path
    source_media: Path  # Original or existing backup when running --in-place
    output_video: Path | None
    backup_path: Path | None
    output_srt: Path | None
    input_srt: Path | None  # Used in --remux-only mode


def fmt_srt_ts(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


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


def load_replacement_rules(path: Path) -> list[ReplacementRule]:
    """Load and validate regex phrase-replacement rules from a JSON file."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        raw_rules = data.get("rules")
        if not isinstance(raw_rules, list):
            raise ValueError(f"{path}: JSON object must contain a 'rules' list")
    elif isinstance(data, list):
        raw_rules = data
    else:
        raise ValueError(f"{path}: expected a JSON object with 'rules' or a JSON list")

    rules: list[ReplacementRule] = []
    for idx, item in enumerate(raw_rules):
        if not isinstance(item, dict) or "pattern" not in item or "replacement" not in item:
            raise ValueError(f"{path}: rule #{idx + 1} must be an object with 'pattern' and 'replacement'")
        flags_val = 0
        flags_str = str(item.get("flags", ""))
        if "i" in flags_str.lower():
            flags_val |= re.IGNORECASE
        if "m" in flags_str.lower():
            flags_val |= re.MULTILINE
        compiled = re.compile(item["pattern"], flags_val)
        min_s = float(item["min_start_sec"]) if item.get("min_start_sec") is not None else None
        max_s = float(item["max_start_sec"]) if item.get("max_start_sec") is not None else None
        rules.append(
            ReplacementRule(
                pattern=compiled,
                replacement=str(item["replacement"]),
                min_start_sec=min_s,
                max_start_sec=max_s,
                description=str(item.get("description", "")),
            )
        )
    return rules


def apply_replacement_rules(text: str, start_sec: float, rules: list[ReplacementRule]) -> str:
    out = text
    for rule in rules:
        if rule.min_start_sec is not None and start_sec < rule.min_start_sec:
            continue
        if rule.max_start_sec is not None and start_sec > rule.max_start_sec:
            continue
        out = rule.pattern.sub(rule.replacement, out)
    return re.sub(r"\s{2,}", " ", out).strip()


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

        # Drop full-window (20-30s) or trailing end-credits phantom hallucinations
        if filter_phantoms:
            is_full_window = (raw_to_ms - raw_from_ms) >= 20_000
            is_end_credits = sf >= max(0.0, audio_duration - 30.0)
            if (is_full_window or is_end_credits) and PHANTOM_RE.match(orig_txt):
                stats.dropped += 1
                continue

        # Collect valid DTW token timestamps (t_dtw is stored in 10 ms units)
        toks = [
            t
            for t in seg.get("tokens", [])
            if not str(t.get("text", "")).startswith("[_") and str(t.get("text", "")).strip()
        ]
        dtws = [t["t_dtw"] / 100.0 for t in toks if isinstance(t.get("t_dtw"), (int, float)) and t["t_dtw"] >= 0]

        # Drop silence-gap ghost repetitions whose DTW tokens all fall past seg_end
        if dtws and dtws[0] > st + 0.5:
            cur_norm = norm_texts[idx]
            if cur_norm and cur_norm in norm_texts[idx + 1 : idx + 4]:
                stats.dropped += 1
                continue

        # Tighten early-starting segment boundary using first token's DTW alignment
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

    # Second pass: resolve overlaps and ensure minimum display duration when space allows
    cleaned: list[tuple[float, float, str]] = []
    for i, (sf, st, txt) in enumerate(raw_cues):
        if cleaned and sf < cleaned[-1][1]:
            sf = cleaned[-1][1]
        if st - sf <= 0.05:
            stats.dropped += 1
            continue
        next_sf = raw_cues[i + 1][0] if i + 1 < len(raw_cues) else audio_duration
        if (st - sf) < min_cue_dur_sec and next_sf > st + 0.10:
            st = min(next_sf - 0.05, sf + min_cue_dur_sec, audio_duration)
        cleaned.append((sf, st, txt))

    out_srt.parent.mkdir(parents=True, exist_ok=True)
    with out_srt.open("w", encoding="utf-8") as f:
        for i, (sf, st, txt) in enumerate(cleaned, 1):
            f.write(f"{i}\n{fmt_srt_ts(sf)} --> {fmt_srt_ts(st)}\n{txt}\n\n")

    stats.output_cues = len(cleaned)
    return stats


def ffprobe_info(path: Path, *, count_packets: bool = False) -> dict:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-show_chapters",
        "-of",
        "json",
    ]
    if count_packets:
        cmd.append("-count_packets")
    cmd.append(str(path))
    out = subprocess.check_output(cmd, text=True)
    return json.loads(out)


def detect_mean_volume_db(media_path: Path) -> float | None:
    """Measure mean audio volume in dB using ffmpeg's volumedetect filter."""
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(media_path), "-vn", "-af", "volumedetect", "-f", "null", "-"],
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
    normalize: bool = True,
    target_mean_db: float = -18.0,
) -> tuple[float, float]:
    """Extract 16 kHz mono WAV, adaptively boosting quiet tracks (e.g., DVD AC3 dialnorm).

    Returns (duration_sec, applied_gain_db).
    """
    gain_db = 0.0
    if normalize:
        mean_db = detect_mean_volume_db(media_path)
        if mean_db is not None:
            needed = target_mean_db - mean_db
            if needed >= 1.5:
                gain_db = min(15.0, needed)

    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(media_path), "-vn", "-ac", "1", "-ar", "16000"]
    if gain_db > 0.0:
        cmd += ["-af", f"volume={gain_db:.1f}dB,alimiter=limit=0.95"]
    cmd.append(str(wav_path))
    subprocess.run(cmd, check=True)

    with wave.open(str(wav_path), "rb") as wf:
        duration_sec = wf.getnframes() / wf.getframerate()
    return duration_sec, gain_db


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


def subtitle_codec_for_container(video_path: Path) -> tuple[str, str]:
    """Return (ffmpeg_codec_arg, expected_ffprobe_codec_name) for the container."""
    ext = video_path.suffix.lower()
    if ext in {".mp4", ".m4v", ".mov"}:
        return "mov_text", "mov_text"
    return "srt", "subrip"


def remux_and_verify(
    source_video: Path,
    srt_path: Path,
    output_video: Path,
    *,
    backup_path: Path | None,
    sub_lang: str,
    sub_title: str,
    default_sub: bool,
    keep_existing_subs: bool,
) -> dict:
    """Losslessly remux SRT into video, verify with ffprobe, and atomically commit."""
    orig_info = ffprobe_info(source_video)
    orig_videos = [s for s in orig_info["streams"] if s["codec_type"] == "video"]
    orig_audios = [s for s in orig_info["streams"] if s["codec_type"] == "audio"]
    orig_subs = [s for s in orig_info["streams"] if s["codec_type"] == "subtitle"]
    if not orig_videos:
        raise RuntimeError(f"No video stream found in {source_video}")

    orig_v = orig_videos[0]
    orig_ch = len(orig_info.get("chapters", []))
    orig_dur = float(orig_info["format"]["duration"])

    ff_sub_codec, expected_probe_codec = subtitle_codec_for_container(output_video)
    output_video.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = output_video.with_name(f"{output_video.stem}.remux.tmp{output_video.suffix}")

    new_sub_idx = len(orig_subs) if keep_existing_subs else 0
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-i",
        str(source_video),
        "-i",
        str(srt_path),
        "-map",
        "0:v",
        "-map",
        "0:a?",
    ]
    if keep_existing_subs:
        cmd += ["-map", "0:s?"]
    cmd += [
        "-map",
        "1:0",
        "-map_metadata",
        "0",
        "-map_chapters",
        "0",
        "-c:v",
        "copy",
        "-c:a",
        "copy",
    ]
    if keep_existing_subs:
        cmd += ["-c:s", "copy", f"-c:s:{new_sub_idx}", ff_sub_codec]
    else:
        cmd += ["-c:s", ff_sub_codec]

    cmd += [
        f"-metadata:s:s:{new_sub_idx}",
        f"language={sub_lang}",
        f"-metadata:s:s:{new_sub_idx}",
        f"title={sub_title}",
        f"-disposition:s:{new_sub_idx}",
        "default" if default_sub else "0",
    ]
    if output_video.suffix.lower() in {".mp4", ".m4v", ".mov"}:
        cmd += ["-movflags", "+faststart"]
    cmd.append(str(tmp_out))

    try:
        subprocess.run(cmd, check=True)

        new_info = ffprobe_info(tmp_out, count_packets=True)
        new_videos = [s for s in new_info["streams"] if s["codec_type"] == "video"]
        new_audios = [s for s in new_info["streams"] if s["codec_type"] == "audio"]
        new_subs = [s for s in new_info["streams"] if s["codec_type"] == "subtitle"]
        new_ch = len(new_info.get("chapters", []))
        new_dur = float(new_info["format"]["duration"])

        if not new_videos:
            raise RuntimeError("Remuxed file has no video stream")
        new_v = new_videos[0]
        if new_v["codec_name"] != orig_v["codec_name"]:
            raise RuntimeError(f"Video codec mismatch: {new_v['codec_name']} != {orig_v['codec_name']}")
        if new_v.get("profile") != orig_v.get("profile"):
            raise RuntimeError(f"Video profile mismatch: {new_v.get('profile')} != {orig_v.get('profile')}")
        if (new_v.get("width"), new_v.get("height")) != (orig_v.get("width"), orig_v.get("height")):
            raise RuntimeError("Video resolution mismatch")
        if [a["codec_name"] for a in new_audios] != [a["codec_name"] for a in orig_audios]:
            raise RuntimeError("Audio streams mismatch")
        if new_ch != orig_ch:
            raise RuntimeError(f"Chapter count mismatch: {new_ch} != {orig_ch}")
        if abs(new_dur - orig_dur) > 2.0:
            raise RuntimeError(f"Duration mismatch: {new_dur:.2f}s vs {orig_dur:.2f}s")

        expected_sub_count = (len(orig_subs) + 1) if keep_existing_subs else 1
        if len(new_subs) != expected_sub_count:
            raise RuntimeError(f"Expected {expected_sub_count} subtitle streams, got {len(new_subs)}")
        added_sub = new_subs[new_sub_idx]
        if added_sub["codec_name"] != expected_probe_codec:
            raise RuntimeError(f"Subtitle codec mismatch: {added_sub['codec_name']} != {expected_probe_codec}")
        if added_sub.get("tags", {}).get("language") != sub_lang:
            raise RuntimeError(f"Subtitle language mismatch: {added_sub.get('tags', {}).get('language')} != {sub_lang}")
        expected_disp = 1 if default_sub else 0
        # Matroska stores an explicit FlagDefault bit; MP4/MOV always enables a sole tx3g track
        is_mp4_like = output_video.suffix.lower() in {".mp4", ".m4v", ".mov"}
        if (not is_mp4_like or default_sub) and added_sub.get("disposition", {}).get("default") != expected_disp:
            raise RuntimeError(f"Subtitle default disposition mismatch: expected {expected_disp}")
        sub_pkts = int(added_sub.get("nb_read_packets", 0))
        if sub_pkts < 1:
            raise RuntimeError("Remuxed subtitle track contains 0 packets")

        # Atomic commit: back up original first (if requested and backup doesn't already exist)
        if backup_path is not None and not backup_path.exists() and output_video.exists():
            os.replace(output_video, backup_path)
        os.replace(tmp_out, output_video)

        return {
            "video": f"{new_v['codec_name']} {new_v.get('profile', '')}".strip(),
            "resolution": f"{new_v.get('width')}x{new_v.get('height')}",
            "audio": ",".join(a["codec_name"] for a in new_audios) or "none",
            "sub_codec": added_sub["codec_name"],
            "sub_packets": sub_pkts,
            "chapters": new_ch,
            "duration": new_dur,
        }
    except Exception:
        if tmp_out.exists():
            tmp_out.unlink()
        raise


def is_ignored_video(path: Path, backup_suffix: str) -> bool:
    if path.suffix.lower() not in VIDEO_EXTENSIONS:
        return True
    if ".remux.tmp" in path.name:
        return True
    if backup_suffix and path.stem.endswith(backup_suffix):
        return True
    return False


def discover_videos(inputs: Iterable[str], *, recursive: bool, backup_suffix: str) -> list[tuple[Path, Path]]:
    """Return sorted list of (absolute_video_path, relative_path) tuples."""
    found: list[tuple[Path, Path]] = []
    seen: set[Path] = set()

    for raw in inputs:
        p = Path(raw).expanduser().resolve()
        if not p.exists():
            raise FileNotFoundError(f"Input path does not exist: {raw}")
        if p.is_file():
            if not is_ignored_video(p, backup_suffix) and p not in seen:
                seen.add(p)
                found.append((p, Path(p.name)))
        elif p.is_dir():
            iterator = p.rglob("*") if recursive else p.iterdir()
            for child in sorted(iterator):
                if child.is_file() and not is_ignored_video(child, backup_suffix):
                    resolved = child.resolve()
                    if resolved not in seen:
                        seen.add(resolved)
                        found.append((resolved, child.relative_to(p)))
    return found


def build_jobs(videos: list[tuple[Path, Path]], args: argparse.Namespace) -> list[FileJob]:
    jobs: list[FileJob] = []
    backup_suffix = "" if args.no_backup else args.backup_suffix

    for video_path, rel_path in videos:
        backup_path: Path | None = None
        output_video: Path | None = None
        source_media = video_path

        if args.in_place:
            output_video = video_path
            if backup_suffix:
                backup_path = video_path.with_name(f"{video_path.stem}{backup_suffix}{video_path.suffix}")
                if backup_path.exists():
                    source_media = backup_path
        elif args.output_dir:
            output_video = Path(args.output_dir).expanduser().resolve() / rel_path

        output_srt: Path | None = None
        input_srt: Path | None = None

        if args.remux_only:
            if args.srt_dir:
                srt_base = Path(args.srt_dir).expanduser().resolve()
                cand_rel = srt_base / rel_path.with_suffix(".srt")
                cand_flat = srt_base / f"{video_path.stem}.srt"
                input_srt = cand_rel if cand_rel.exists() else cand_flat
            else:
                input_srt = video_path.with_suffix(".srt")
        else:
            if args.srt_dir:
                output_srt = Path(args.srt_dir).expanduser().resolve() / rel_path.with_suffix(".srt")
            elif args.keep_srt or args.srt_only:
                base = output_video if output_video is not None else video_path
                output_srt = base.with_suffix(".srt")

        jobs.append(
            FileJob(
                input_path=video_path,
                rel_path=rel_path,
                source_media=source_media,
                output_video=output_video,
                backup_path=backup_path,
                output_srt=output_srt,
                input_srt=input_srt,
            )
        )
    return jobs


def check_dependencies(*, need_whisper: bool) -> None:
    required = ["ffmpeg", "ffprobe"]
    if need_whisper:
        required.append("whisper-cli")
    missing = [bin_name for bin_name in required if shutil.which(bin_name) is None]
    if missing:
        raise RuntimeError(f"Missing required system tools on PATH: {', '.join(missing)}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="whisper-submux",
        description="Generate DTW-aligned Whisper subtitles with whisper.cpp and losslessly remux them into videos.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("inputs", nargs="+", help="One or more video files and/or directories.")
    p.add_argument("-r", "--recursive", action="store_true", help="Recursively scan input directories.")

    out_grp = p.add_argument_group("Output & workflow mode")
    mode = out_grp.add_mutually_exclusive_group(required=True)
    mode.add_argument("--in-place", action="store_true", help="Remux subtitles directly into the input files.")
    mode.add_argument("-o", "--output-dir", help="Write remuxed videos to this directory (originals untouched).")
    mode.add_argument("--srt-only", action="store_true", help="Generate aligned .srt files only (do not remux).")

    out_grp.add_argument(
        "--remux-only",
        action="store_true",
        help="Skip Whisper transcription and remux existing .srt files (from --srt-dir or next to each video).",
    )
    out_grp.add_argument(
        "--backup-suffix",
        default="_no-srt",
        help="Backup filename suffix used with --in-place (e.g., E01_no-srt.mkv).",
    )
    out_grp.add_argument(
        "--no-backup",
        action="store_true",
        help="Disable creating backup copies in --in-place mode.",
    )
    out_grp.add_argument(
        "--skip-existing",
        action="store_true",
        help="Skip files that already contain a subtitle track (or already have an output video).",
    )

    srt_grp = p.add_argument_group("SRT file handling")
    srt_grp.add_argument(
        "--srt-dir",
        help="Save generated .srt files into this directory (or read them from here with --remux-only).",
    )
    srt_grp.add_argument(
        "--keep-srt",
        action="store_true",
        help="Save .srt sidecar next to each output video (note: VLC may display both embedded + sidecar tracks).",
    )

    sub_grp = p.add_argument_group("Embedded subtitle metadata")
    sub_grp.add_argument("--lang", default="en", help="Spoken language code for Whisper (e.g., en, es, fr, auto).")
    sub_grp.add_argument(
        "--sub-lang",
        default=None,
        help="ISO 639-2 track language tag for container metadata (auto-mapped from --lang if omitted, e.g., eng).",
    )
    sub_grp.add_argument("--sub-title", default="English (Whisper)", help="Subtitle track title in container metadata.")
    sub_grp.add_argument(
        "--default-sub",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Mark embedded subtitle track as default-on (soft & toggleable, never burned in).",
    )
    sub_grp.add_argument(
        "--keep-existing-subs",
        action="store_true",
        help="Append new subtitle track instead of replacing existing subtitle streams.",
    )

    w_grp = p.add_argument_group("Whisper, DTW alignment & post-processing")
    w_grp.add_argument("-m", "--model", default=str(DEFAULT_MODEL), help="Path to ggml Whisper model (.bin).")
    w_grp.add_argument(
        "--dtw",
        default="auto",
        help="whisper-cli -dtw preset ('auto' infers from model name, e.g. large.v3.turbo).",
    )
    w_grp.add_argument("--no-dtw", action="store_true", help="Disable DTW token alignment (faster, looser starts).")
    w_grp.add_argument("--cpu", action="store_true", help="Force CPU inference (passes -ng to whisper-cli).")
    w_grp.add_argument("-t", "--threads", type=int, default=6, help="CPU threads for whisper-cli.")
    w_grp.add_argument("-bs", "--beam-size", type=int, default=5, help="Beam size for decoding.")
    w_grp.add_argument(
        "-mc",
        "--max-context",
        type=int,
        default=0,
        help="Max previous-window text context tokens (0 prevents repetition loops on music/action scenes).",
    )
    w_grp.add_argument("--prompt", default=None, help="Optional initial prompt (hint proper nouns; use with -mc > 0).")
    w_grp.add_argument(
        "--suppress-nst",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Suppress non-speech tokens like [MUSIC] / (screaming).",
    )
    w_grp.add_argument(
        "--normalize-audio",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Adaptively boost quiet temp WAV audio toward -18 dB (original video audio stays untouched).",
    )
    w_grp.add_argument(
        "--lead-in",
        type=float,
        default=0.30,
        help="Seconds to subtract from first DTW token timestamp so text appears right at syllable onset.",
    )
    w_grp.add_argument(
        "--min-duration",
        type=float,
        default=0.85,
        help="Minimum subtitle display duration in seconds.",
    )
    w_grp.add_argument(
        "--phantom-filter",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Filter known Whisper phantom hallucinations across 30s music windows and end credits.",
    )
    w_grp.add_argument(
        "--replacements",
        default=None,
        help="Path to JSON file with custom regex phrase/name replacement rules.",
    )

    misc = p.add_argument_group("Execution & diagnostics")
    misc.add_argument("--dry-run", action="store_true", help="Preview planned actions without modifying files.")
    misc.add_argument("--keep-temp", action="store_true", help="Keep temporary WAV/JSON files for debugging.")
    misc.add_argument("-v", "--verbose", action="store_true", help="Show full whisper-cli output.")
    misc.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.remux_only and args.srt_only:
        parser.error("--remux-only cannot be combined with --srt-only")

    sub_lang = args.sub_lang or ISO639_1_TO_2.get(args.lang.lower(), args.lang.lower())
    model_path = Path(args.model).expanduser().resolve()
    dtw_preset: str | None = None
    if not args.no_dtw and not args.remux_only:
        if args.dtw == "auto":
            dtw_preset = infer_dtw_preset(model_path)
            if dtw_preset is None:
                print(f"Warning: could not infer --dtw preset from {model_path.name}; proceeding without DTW.", file=sys.stderr)
        else:
            dtw_preset = args.dtw

    if args.prompt and args.max_context == 0 and not args.remux_only:
        print(
            "Note: whisper-cli truncates --prompt when --max-context=0; consider --max-context 64 if using --prompt.",
            file=sys.stderr,
        )

    rules: list[ReplacementRule] = []
    if args.replacements:
        rules = load_replacement_rules(Path(args.replacements).expanduser().resolve())

    backup_suffix = "" if args.no_backup else args.backup_suffix
    videos = discover_videos(args.inputs, recursive=args.recursive, backup_suffix=backup_suffix)
    if not videos:
        print("No matching video files found.", file=sys.stderr)
        return 1

    jobs = build_jobs(videos, args)

    if args.dry_run:
        print(f"Dry run: {len(jobs)} file(s) | model={model_path.name} | dtw={dtw_preset or 'off'} | "
              f"backend={'CPU' if args.cpu else 'GPU/Vulkan'} | rules={len(rules)}")
        for idx, job in enumerate(jobs, 1):
            print(f"\n[{idx}/{len(jobs)}] {job.input_path}")
            if job.source_media != job.input_path:
                print(f"  source media : {job.source_media} (existing backup)")
            if args.remux_only:
                print(f"  input SRT    : {job.input_srt}")
            else:
                print(f"  output SRT   : {job.output_srt or '(temporary, embed only)'}")
            if job.output_video:
                codec, _ = subtitle_codec_for_container(job.output_video)
                print(f"  output video : {job.output_video} (codec={codec}, lang={sub_lang}, default={args.default_sub})")
            if job.backup_path:
                state = "already exists (preserved)" if job.backup_path.exists() else "will be created"
                print(f"  backup path  : {job.backup_path} [{state}]")
        return 0

    check_dependencies(need_whisper=not args.remux_only)
    if not args.remux_only and not model_path.exists():
        print(f"Error: Whisper model not found: {model_path}", file=sys.stderr)
        return 1

    t_start = time.time()
    processed = 0
    skipped = 0
    failed: list[tuple[Path, str]] = []

    print(
        f"Processing {len(jobs)} file(s) | mode={'remux-only' if args.remux_only else ('srt-only' if args.srt_only else ('in-place' if args.in_place else 'output-dir'))} | "
        f"model={model_path.name if not args.remux_only else 'n/a'} | dtw={dtw_preset or 'off'} | "
        f"backend={'CPU' if args.cpu else 'GPU/Vulkan'}",
        flush=True,
    )

    tmp_root = Path(tempfile.mkdtemp(prefix="whisper_submux_"))
    try:
        for idx, job in enumerate(jobs, 1):
            label = f"[{idx}/{len(jobs)}] {job.rel_path}"
            try:
                if args.skip_existing:
                    if job.output_video and job.output_video != job.input_path and job.output_video.exists():
                        print(f"{label} -> SKIP (output already exists)", flush=True)
                        skipped += 1
                        continue
                    info = ffprobe_info(job.input_path)
                    if any(s["codec_type"] == "subtitle" for s in info["streams"]):
                        print(f"{label} -> SKIP (subtitle stream already present)", flush=True)
                        skipped += 1
                        continue

                t0 = time.time()
                work_dir = tmp_root / f"job_{idx:04d}"
                work_dir.mkdir(parents=True, exist_ok=True)

                stats: AlignmentStats | None = None
                if args.remux_only:
                    assert job.input_srt is not None
                    if not job.input_srt.exists():
                        raise FileNotFoundError(f"SRT not found for --remux-only: {job.input_srt}")
                    srt_to_embed = job.input_srt
                    if rules:
                        # Optional: apply replacement rules cleanly if requested in remux-only mode? Leave untouched unless transcribing.
                        pass
                else:
                    wav_path = work_dir / "audio.wav"
                    duration_sec, gain_db = extract_normalized_wav(
                        job.source_media, wav_path, normalize=args.normalize_audio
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
                    srt_to_embed = job.output_srt if job.output_srt is not None else (work_dir / "aligned.srt")
                    dtw_data = json.loads(json_path.read_text(encoding="utf-8"))
                    stats = dtw_json_to_srt(
                        dtw_data,
                        duration_sec,
                        srt_to_embed,
                        lead_in_sec=args.lead_in,
                        min_cue_dur_sec=args.min_duration,
                        filter_phantoms=args.phantom_filter,
                        rules=rules,
                    )
                    if not args.keep_temp:
                        wav_path.unlink(missing_ok=True)
                        json_path.unlink(missing_ok=True)

                remux_info: dict | None = None
                if job.output_video is not None:
                    remux_info = remux_and_verify(
                        job.source_media,
                        srt_to_embed,
                        job.output_video,
                        backup_path=job.backup_path,
                        sub_lang=sub_lang,
                        sub_title=args.sub_title,
                        default_sub=args.default_sub,
                        keep_existing_subs=args.keep_existing_subs,
                    )

                elapsed = time.time() - t0
                parts = [f"{label} ({elapsed:.1f}s)"]
                if stats is not None:
                    parts.append(
                        f"cues={stats.output_cues} dtw={stats.dtw_aligned}(+{stats.avg_shift_sec:.2f}s) "
                        f"fixes={stats.phrase_fixes} dropped={stats.dropped}"
                    )
                if remux_info is not None:
                    parts.append(
                        f"remux={remux_info['sub_codec']}({remux_info['sub_packets']}) "
                        f"ch={remux_info['chapters']}"
                    )
                print(" | ".join(parts), flush=True)
                processed += 1
            except Exception as exc:
                print(f"{label} -> FAILED: {exc}", file=sys.stderr, flush=True)
                failed.append((job.input_path, str(exc)))
    finally:
        if args.keep_temp:
            print(f"Kept temporary directory: {tmp_root}", flush=True)
        else:
            shutil.rmtree(tmp_root, ignore_errors=True)

    total_min = (time.time() - t_start) / 60.0
    print(f"\nDone in {total_min:.1f}m: {processed} succeeded, {skipped} skipped, {len(failed)} failed.", flush=True)
    if failed:
        for path, err in failed:
            print(f"  FAILED {path}: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
