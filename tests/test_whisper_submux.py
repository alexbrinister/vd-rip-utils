import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import whisper_submux as ws

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_RULES = REPO_ROOT / "examples" / "scooby_doo_rules.json"


class TestHelpers(unittest.TestCase):
    def test_fmt_srt_ts(self):
        self.assertEqual(ws.fmt_srt_ts(0.0), "00:00:00,000")
        self.assertEqual(ws.fmt_srt_ts(65.432), "00:01:05,432")
        self.assertEqual(ws.fmt_srt_ts(3723.005), "01:02:03,005")

    def test_infer_dtw_preset(self):
        self.assertEqual(ws.infer_dtw_preset(Path("ggml-large-v3-turbo-q5_0.bin")), "large.v3.turbo")
        self.assertEqual(ws.infer_dtw_preset(Path("ggml-large-v3.bin")), "large.v3")
        self.assertEqual(ws.infer_dtw_preset(Path("ggml-medium.en-q5_0.bin")), "medium.en")
        self.assertEqual(ws.infer_dtw_preset(Path("ggml-base.en.bin")), "base.en")
        self.assertIsNone(ws.infer_dtw_preset(Path("custom-finetune.bin")))

    def test_replacement_rules_example(self):
        rules = ws.load_replacement_rules(EXAMPLE_RULES)
        self.assertGreater(len(rules), 20)

        # Theme song rule applies within first 62s
        self.assertEqual(
            ws.apply_replacement_rules("Shaggy Dizzy doing what he does the most.", 25.0, rules),
            "Shaggy's busy doing what he does the most.",
        )
        # Theme song rule does NOT fire past 62s
        self.assertEqual(
            ws.apply_replacement_rules("Shaggy Dizzy doing what he does the most.", 120.0, rules),
            "Shaggy Dizzy doing what he does the most.",
        )
        # Context-aware gang name & catchphrase fixes
        self.assertEqual(
            ws.apply_replacement_rules("Frank! Velma! Daphne!", 500.0, rules),
            "Fred! Velma! Daphne!",
        )
        # Guest character 'Frank Fox' must NOT be rewritten
        self.assertEqual(
            ws.apply_replacement_rules("Frank Fox took advantage of the legend.", 900.0, rules),
            "Frank Fox took advantage of the legend.",
        )
        # Shaggy pun preserved, name capitalized
        self.assertEqual(
            ws.apply_replacement_rules("A little shaggy.", 900.0, rules),
            "A little shaggy.",
        )
        self.assertEqual(
            ws.apply_replacement_rules("Thanks, shaggy!", 900.0, rules),
            "Thanks, Shaggy!",
        )
        # Shaggy 'Mike,' -> 'Like,'
        self.assertEqual(
            ws.apply_replacement_rules("Mike, welcome aboard, Scoop!", 300.0, rules),
            "Like, welcome aboard, Scoob!",
        )


class TestDTWAlignment(unittest.TestCase):
    def test_dtw_alignment_ghost_repeat_and_phantom_filtering(self):
        dtw_data = {
            "transcription": [
                # Full-window 30s intro phantom -> dropped
                {
                    "offsets": {"from": 0, "to": 29980},
                    "text": "The End",
                    "tokens": [{"text": "The", "t_dtw": 100}, {"text": " End", "t_dtw": 200}],
                },
                # Early-starting cue: seg starts at 120.0s, first token at 128.0s -> snapped to 127.7s
                {
                    "offsets": {"from": 120000, "to": 129400},
                    "text": "Hey, taxi!",
                    "tokens": [{"text": "Hey", "t_dtw": 12800}, {"text": " taxi", "t_dtw": 12880}],
                },
                # Silence-gap ghost repeat: DTW points past seg_end (262.0s > 243.8s) + matches next cue
                {
                    "offsets": {"from": 233340, "to": 243820},
                    "text": "Scooby-Doo, where are you?",
                    "tokens": [{"text": "Scooby", "t_dtw": 26200}],
                },
                # Real utterance at 261.8s -> 262.84s
                {
                    "offsets": {"from": 257800, "to": 262840},
                    "text": "Scooby-Doo, where are you?",
                    "tokens": [{"text": "Scooby", "t_dtw": 26180}],
                },
                # End-credits trailing phantom -> dropped
                {
                    "offsets": {"from": 1345000, "to": 1347000},
                    "text": "Thank you.",
                    "tokens": [{"text": "Thank", "t_dtw": 134550}],
                },
            ]
        }
        with tempfile.TemporaryDirectory() as td:
            out_srt = Path(td) / "out.srt"
            stats = ws.dtw_json_to_srt(dtw_data, 1350.0, out_srt)
            self.assertEqual(stats.output_cues, 2)
            self.assertEqual(stats.dropped, 3)
            self.assertEqual(stats.dtw_aligned, 2)

            content = out_srt.read_text(encoding="utf-8")
            self.assertIn("00:02:07,700 --> 00:02:09,400\nHey, taxi!", content)
            self.assertIn("00:04:21,500 --> 00:04:22,840\nScooby-Doo, where are you?", content)
            self.assertNotIn("The End", content)
            self.assertNotIn("Thank you.", content)


class TestDiscoveryAndRemux(unittest.TestCase):
    def test_discover_skips_backups_and_temps(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "E01.mkv").write_bytes(b"")
            (root / "E01_no-srt.mkv").write_bytes(b"")
            (root / "E01.remux.tmp.mkv").write_bytes(b"")
            (root / "notes.txt").write_text("hi")
            sub = root / "sub"
            sub.mkdir()
            (sub / "E02.mp4").write_bytes(b"")

            non_rec = ws.discover_videos([str(root)], recursive=False, backup_suffix="_no-srt")
            self.assertEqual([r.as_posix() for _, r in non_rec], ["E01.mkv"])

            rec = ws.discover_videos([str(root)], recursive=True, backup_suffix="_no-srt")
            self.assertEqual([r.as_posix() for _, r in rec], ["E01.mkv", "sub/E02.mp4"])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg/ffprobe required")
    def test_end_to_end_remux_only_mkv_and_mp4(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            in_dir = root / "in"
            out_dir = root / "out"
            srt_dir = root / "srts"
            in_dir.mkdir()
            srt_dir.mkdir()

            mkv = in_dir / "clip1.mkv"
            mp4 = in_dir / "clip2.mp4"
            # Generate tiny 2-second test clips (libx264 + ac3/aac)
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "color=c=black:s=160x120:d=2",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "ac3",
                    str(mkv),
                ],
                check=True,
            )
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "color=c=black:s=160x120:d=2",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    str(mp4),
                ],
                check=True,
            )

            sample_srt = "1\n00:00:00,200 --> 00:00:01,500\nHello world!\n\n"
            (srt_dir / "clip1.srt").write_text(sample_srt, encoding="utf-8")
            (srt_dir / "clip2.srt").write_text(sample_srt, encoding="utf-8")

            # 1. Dry run
            rc = ws.main([str(mkv), "--in-place", "--remux-only", "--srt-dir", str(srt_dir), "--dry-run"])
            self.assertEqual(rc, 0)
            self.assertFalse((in_dir / "clip1_no-srt.mkv").exists())

            # 2. In-place MKV remux with backup
            rc = ws.main([str(mkv), "--in-place", "--remux-only", "--srt-dir", str(srt_dir)])
            self.assertEqual(rc, 0)
            backup = in_dir / "clip1_no-srt.mkv"
            self.assertTrue(backup.exists())

            info_mkv = ws.ffprobe_info(mkv, count_packets=True)
            subs = [s for s in info_mkv["streams"] if s["codec_type"] == "subtitle"]
            self.assertEqual(len(subs), 1)
            self.assertEqual(subs[0]["codec_name"], "subrip")
            self.assertEqual(subs[0]["disposition"]["default"], 1)
            self.assertEqual(subs[0]["tags"]["language"], "eng")

            # 3. Re-remux MKV in-place with --no-default-sub (idempotently uses backup, sets default=0)
            rc = ws.main(
                [str(mkv), "--in-place", "--remux-only", "--srt-dir", str(srt_dir), "--no-default-sub"]
            )
            self.assertEqual(rc, 0)
            info_mkv2 = ws.ffprobe_info(mkv, count_packets=True)
            subs2 = [s for s in info_mkv2["streams"] if s["codec_type"] == "subtitle"]
            self.assertEqual(subs2[0]["disposition"]["default"], 0)

            # 4. Output-dir MP4 remux (mov_text)
            rc = ws.main([str(mp4), "--output-dir", str(out_dir), "--remux-only", "--srt-dir", str(srt_dir)])
            self.assertEqual(rc, 0)
            out_mp4 = out_dir / "clip2.mp4"
            self.assertTrue(out_mp4.exists())
            info_mp4 = ws.ffprobe_info(out_mp4, count_packets=True)
            subs_mp4 = [s for s in info_mp4["streams"] if s["codec_type"] == "subtitle"]
            self.assertEqual(len(subs_mp4), 1)
            self.assertEqual(subs_mp4[0]["codec_name"], "mov_text")
            self.assertEqual(subs_mp4[0]["disposition"]["default"], 1)


if __name__ == "__main__":
    unittest.main()
