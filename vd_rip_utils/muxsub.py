"""muxsub: Losslessly remux SRT subtitles into MKV/MP4/M4V videos with ffprobe verification."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

from . import __version__
from .common import (
    ISO639_1_TO_2,
    check_dependencies,
    discover_videos,
    ffprobe_info,
)


def subtitle_codec_for_container(video_path: Path) -> tuple[str, str]:
    """Return (ffmpeg_codec_arg, expected_ffprobe_codec_name) for the container."""
    ext = video_path.suffix.lower()
    if ext in {".mp4", ".m4v", ".mov"}:
        return "mov_text", "mov_text"
    return "srt", "subrip"


def resolve_srt_for_video(video_path: Path, rel_path: Path, srt_dir: Path | None) -> Path:
    if srt_dir is not None:
        cand_rel = srt_dir / rel_path.with_suffix(".srt")
        if cand_rel.exists():
            return cand_rel
        return srt_dir / f"{video_path.stem}.srt"
    return video_path.with_suffix(".srt")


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
    is_mp4_like = output_video.suffix.lower() in {".mp4", ".m4v", ".mov"}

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
    cmd += ["-map", "1:0"]
    # Preserve MKV font/cover-art attachments (common in Blu-ray / anime rips)
    if not is_mp4_like:
        cmd += ["-map", "0:t?"]

    cmd += [
        "-map_metadata",
        "0",
        "-map_chapters",
        "0",
        "-c:v",
        "copy",
        "-c:a",
        "copy",
    ]
    if not is_mp4_like:
        cmd += ["-c:t", "copy"]

    if keep_existing_subs:
        cmd += ["-c:s", "copy", f"-c:s:{new_sub_idx}", ff_sub_codec]
        # Avoid two competing default=1 subtitle tracks on Blu-rays with existing PGS defaults
        if default_sub and orig_subs:
            cmd += ["-disposition:s", "-default"]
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
    if is_mp4_like:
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
            raise RuntimeError(f"Expected {expected_sub_count} subtitle stream(s), got {len(new_subs)}")
        added_sub = new_subs[new_sub_idx]
        if added_sub["codec_name"] != expected_probe_codec:
            raise RuntimeError(f"Subtitle codec mismatch: {added_sub['codec_name']} != {expected_probe_codec}")
        if added_sub.get("tags", {}).get("language") != sub_lang:
            raise RuntimeError(
                f"Subtitle language mismatch: {added_sub.get('tags', {}).get('language')} != {sub_lang}"
            )
        expected_disp = 1 if default_sub else 0
        # Matroska stores an explicit FlagDefault bit; MP4/MOV always enables a sole tx3g track
        if (not is_mp4_like or default_sub) and added_sub.get("disposition", {}).get("default") != expected_disp:
            raise RuntimeError(f"Subtitle default disposition mismatch: expected {expected_disp}")
        sub_pkts = int(added_sub.get("nb_read_packets", 0))
        if sub_pkts < 1:
            raise RuntimeError("Remuxed subtitle track contains 0 packets")

        if backup_path is not None and not backup_path.exists() and output_video.exists():
            os.replace(output_video, backup_path)
        os.replace(tmp_out, output_video)

        return {
            "video": f"{new_v['codec_name']} {new_v.get('profile', '')}".strip(),
            "audio": ",".join(a["codec_name"] for a in new_audios) or "none",
            "sub_codec": added_sub["codec_name"],
            "sub_packets": sub_pkts,
            "total_subs": len(new_subs),
            "chapters": new_ch,
            "duration": new_dur,
        }
    except Exception:
        if tmp_out.exists():
            tmp_out.unlink()
        raise


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="muxsub",
        description="Losslessly remux .srt subtitles into video files (MKV/MP4/M4V) with ffprobe verification.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("inputs", nargs="+", help="One or more video files and/or directories.")
    p.add_argument("-r", "--recursive", action="store_true", help="Recursively scan input directories.")

    out_grp = p.add_argument_group("Output & backup mode")
    mode = out_grp.add_mutually_exclusive_group(required=True)
    mode.add_argument("--in-place", action="store_true", help="Atomically remux subtitles into the input files.")
    mode.add_argument("-o", "--output-dir", help="Write remuxed videos to this directory (originals untouched).")

    out_grp.add_argument(
        "--srt-dir",
        default=None,
        help="Directory containing matching <stem>.srt files (default: look next to each input video).",
    )
    out_grp.add_argument(
        "--backup-suffix",
        default="_no-srt",
        help="Backup suffix in --in-place mode (e.g., E01_no-srt.mkv). Existing backups are preserved & reused as source.",
    )
    out_grp.add_argument("--no-backup", action="store_true", help="Disable backups in --in-place mode.")
    out_grp.add_argument(
        "--skip-existing",
        action="store_true",
        help="Skip files that already contain a subtitle track (or already exist in --output-dir).",
    )

    sub_grp = p.add_argument_group("Subtitle track metadata")
    sub_grp.add_argument(
        "--lang",
        default="eng",
        help="ISO 639 language code for embedded subtitle track (2-letter codes like 'en' are auto-mapped to 'eng').",
    )
    sub_grp.add_argument("--title", default="English (Whisper)", help="Subtitle track title in container metadata.")
    sub_grp.add_argument(
        "--default-sub",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Mark embedded subtitle track default-on (soft & toggleable, never burned in).",
    )
    sub_grp.add_argument(
        "--keep-existing-subs",
        action="store_true",
        help="Append new SRT alongside existing subtitle streams (e.g., Blu-ray PGS/VobSub tracks) instead of replacing.",
    )

    misc = p.add_argument_group("Diagnostics")
    misc.add_argument("--dry-run", action="store_true", help="Preview planned actions without modifying files.")
    misc.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    sub_lang = ISO639_1_TO_2.get(args.lang.lower(), args.lang.lower())
    backup_suffix = "" if args.no_backup else args.backup_suffix
    videos = discover_videos(args.inputs, recursive=args.recursive, backup_suffix=backup_suffix)
    if not videos:
        print("No matching video files found.", file=sys.stderr)
        return 1

    srt_dir = Path(args.srt_dir).expanduser().resolve() if args.srt_dir else None
    out_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else None

    jobs = []
    for vid, rel in videos:
        srt_path = resolve_srt_for_video(vid, rel, srt_dir)
        backup_path: Path | None = None
        source_media = vid
        if args.in_place:
            out_vid = vid
            if backup_suffix:
                backup_path = vid.with_name(f"{vid.stem}{backup_suffix}{vid.suffix}")
                if backup_path.exists():
                    source_media = backup_path
        else:
            assert out_dir is not None
            out_vid = out_dir / rel
        jobs.append((vid, rel, source_media, srt_path, out_vid, backup_path))

    if args.dry_run:
        print(f"Dry run (muxsub): {len(jobs)} file(s) | lang={sub_lang} | default={args.default_sub} | keep_existing_subs={args.keep_existing_subs}")
        for idx, (vid, _, src, srt, out_vid, bak) in enumerate(jobs, 1):
            codec, _ = subtitle_codec_for_container(out_vid)
            srt_state = "ok" if srt.exists() else "MISSING"
            print(f"\n[{idx}/{len(jobs)}] {vid}")
            if src != vid:
                print(f"  source media : {src} (existing backup)")
            print(f"  input SRT    : {srt} [{srt_state}]")
            print(f"  output video : {out_vid} (codec={codec})")
            if bak:
                print(f"  backup path  : {bak} [{'preserved' if bak.exists() else 'will be created'}]")
        return 0

    check_dependencies(["ffmpeg", "ffprobe"])

    t_all = time.time()
    processed = 0
    skipped = 0
    failed: list[tuple[Path, str]] = []

    for idx, (vid, rel, src, srt, out_vid, bak) in enumerate(jobs, 1):
        label = f"[{idx}/{len(jobs)}] {rel}"
        try:
            if args.skip_existing:
                if out_vid != vid and out_vid.exists():
                    print(f"{label} -> SKIP (output exists)", flush=True)
                    skipped += 1
                    continue
                info = ffprobe_info(vid)
                if any(s["codec_type"] == "subtitle" for s in info["streams"]):
                    print(f"{label} -> SKIP (subtitle stream already present)", flush=True)
                    skipped += 1
                    continue

            if not srt.exists():
                raise FileNotFoundError(f"Matching SRT not found: {srt}")

            t0 = time.time()
            res = remux_and_verify(
                src,
                srt,
                out_vid,
                backup_path=bak,
                sub_lang=sub_lang,
                sub_title=args.title,
                default_sub=args.default_sub,
                keep_existing_subs=args.keep_existing_subs,
            )
            print(
                f"{label} ({time.time() - t0:.1f}s) | {res['video']} | {res['audio']} | "
                f"sub={res['sub_codec']}({res['sub_packets']} cues, total_subs={res['total_subs']}) | ch={res['chapters']}",
                flush=True,
            )
            processed += 1
        except Exception as exc:
            print(f"{label} -> FAILED: {exc}", file=sys.stderr, flush=True)
            failed.append((vid, str(exc)))

    print(
        f"\nDone in {time.time() - t_all:.1f}s: {processed} succeeded, {skipped} skipped, {len(failed)} failed.",
        flush=True,
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
