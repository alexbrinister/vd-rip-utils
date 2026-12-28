"""Proofs: makesub and muxsub, run against real ffmpeg/ffprobe on tiny synthetic clips."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from unittest import mock

from _support import ProofCase, REPO, add_dolby_vision, common, makesub, muxsub, srt

TWO = srt(["Bonjour", "Salut"])


class Makesub(ProofCase):
    def setUp(self):
        super().setUp()
        self.need("ffmpeg", "ffprobe")

    def test_MK1_ffmpeg_reads_the_shell_input_and_cuts_audio_short(self):
        """In a 'while read f; do makesub "$f"; done' loop, ffmpeg eats the file list; a 'q' in it truncates the audio"""
        one, long = self.tmp / "one.mka", self.tmp / "long.mka"
        self.ff("-f", "lavfi", "-i", "anoisesrc=d=60:a=0.1", "-ac", "6", "-c:a", "ac3", one)
        self.ff("-stream_loop", "19", "-i", one, "-c", "copy", long)
        code = (f"import sys; sys.path.insert(0, {str(REPO)!r}); from pathlib import Path; from vd_rip_utils import makesub as m; "
                f"print(m.extract_normalized_wav(Path({str(long)!r}), Path(sys.argv[1]), normalize=False)[0])")
        run = lambda name, data: subprocess.run([sys.executable, "-c", code, str(self.tmp / name)], input=data, capture_output=True, text=True, timeout=60)
        full = float(run("a.wav", "").stdout)
        self.control(full > 1190, f"fixture should be 20 minutes long, got {full}")
        with self.subTest("audio cut short"):
            r = run("b.wav", "q" * 40 + "\n")
            self.assertTrue(r.returncode != 0 or float(r.stdout) > full - 1, f"{float(r.stdout or 0):.0f}s of {full:.0f}s extracted, exit code {r.returncode}")
        with self.subTest("file list eaten"):
            names = [f"E0{i}.mkv" for i in range(1, 4)]
            (self.tmp / "list.txt").write_text("\n".join(names) + "\n")
            loop = f'while read -r f; do echo "$f"; "{sys.executable}" -c "$CODE" "{self.tmp}/c.wav" >/dev/null; done < "{self.tmp}/list.txt"'
            r = subprocess.run(["bash", "-c", loop], env={**os.environ, "CODE": code}, capture_output=True, text=True, timeout=60)
            self.assertEqual(r.stdout.split(), names, "the loop skipped or mangled files")

    def test_MK2_two_letter_language_codes_miss_common_disc_rips(self):
        """-a fr/de/zh/nl fails on tracks tagged fre/ger/chi/dut, the codes Matroska and MakeMKV use"""
        f = self.video(self.tmp / "m.mkv", langs=("eng", "fre", "ger", "chi", "dut"))
        self.control(makesub.resolve_audio_stream(f, "en")[0] == "0:a:0", "-a en must work")
        for i, code in enumerate(("fr", "de", "zh", "nl"), 1):
            with self.subTest(code):
                try:
                    got = makesub.resolve_audio_stream(f, code)[0]
                except RuntimeError as exc:
                    got = str(exc)[-75:]
                self.assertEqual(got, f"0:a:{i}")

    def test_MK3_center_channel_is_silently_ignored_for_some_layouts(self):
        """--center-channel does nothing on 3.0, 5.0, 6.1 and 7.0 tracks, although they have a center channel"""
        for layout in ("5.1", "3.0", "5.0", "6.1", "7.0"):
            f = self.tmp / f"{layout}.mkv"
            self.ff("-f", "lavfi", "-i", "anoisesrc=d=1:a=0.1", "-af", f"aformat=channel_layouts={layout}", "-c:a", "flac", f)
            with self.subTest(layout):
                _, _, note = makesub.extract_normalized_wav(f, self.tmp / "o.wav", center_channel=True, normalize=False)
                if layout == "5.1":
                    self.control("[FC]" in note, "5.1 must work")
                self.assertIn("[FC]", note)

    def test_MK4_the_real_whisper_error_is_hidden(self):
        """When whisper-cli fails, its error text is thrown away and only the command line is shown"""
        d = self.video(self.tmp / "m" / "E01.mkv").parent
        tools = self.folder("bin", {"whisper-cli": "#!/bin/sh\necho 'failed to allocate Vulkan buffer' >&2\nexit 3\n"})
        (tools / "whisper-cli").chmod(0o755)
        model = self.folder("model", {"ggml-base.en.bin": b""}) / "ggml-base.en.bin"
        os.environ["PATH"] = f"{tools}{os.pathsep}{os.environ['PATH']}"
        r = self.cli(makesub, d, "-m", model)
        self.control(r.rc == 1 and "FAILED" in r.err, f"run should have failed: {r.text[:200]}")
        self.assertIn("failed to allocate Vulkan buffer", r.err)

    def test_MK5_ghost_lines_stay_in_languages_without_latin_letters(self):
        """Lines that Whisper repeats during silence are removed for English, but not for Russian, Greek, Japanese or Chinese"""
        def texts(line: str) -> list[str]:
            seg = lambda start, end: {"offsets": {"from": start, "to": end}, "text": f" {line}", "tokens": [{"text": f" {line}", "t_dtw": 2610}]}
            out = self.tmp / "o.srt"
            makesub.dtw_json_to_srt({"transcription": [seg(1000, 6000), seg(7000, 12000), seg(24000, 28000)]}, 60.0, out)
            return [c.text for c in common.parse_srt(out)]

        self.control(len(texts("Scooby-Doo, where are you?")) == 1, "ghosts must be removed for English")
        for line in ("Скуби-Ду, где ты?", "Σκούμπι, πού είσαι;", "スクービー、どこにいるの?", "你在哪里？"):
            with self.subTest(line):
                self.assertEqual(texts(line), [line])

    def test_MK6_a_badly_encoded_title_tag_stops_makesub(self):
        """One title tag that is not UTF-8 (possible in old AVI and MP4 files) makes makesub fail on the whole video"""
        good, bad = self.video(self.tmp / "good.mp4"), self.video(self.tmp / "bad.mp4", extra=("-metadata", os.fsdecode(b"title=Caf\xe9")))
        self.control(makesub.extract_normalized_wav(good, self.tmp / "good.wav")[0] > 1, "a normal file must work")
        try:
            seconds = makesub.extract_normalized_wav(bad, self.tmp / "bad.wav")[0]
        except UnicodeDecodeError as exc:
            self.fail(f"UnicodeDecodeError: {exc}")
        self.assertGreater(seconds, 1)

    @staticmethod
    def _segment(start: float, end: float, text: str, first: float, last: float) -> dict:
        """What whisper-cli returns for one line: the segment's times, plus a DTW time for every word."""
        words = text.split()
        step = (last - first) / max(1, len(words) - 1)
        return {"offsets": {"from": round(start * 1000), "to": round(end * 1000)}, "text": f" {text}",
                "tokens": [{"text": f" {w}", "t_dtw": round((first + i * step) * 100)} for i, w in enumerate(words)]}

    @staticmethod
    def _tokens(start: float, end: float, *tokens: tuple[str, float]) -> dict:
        """The same, for text without spaces between words: every token has its own time."""
        return {"offsets": {"from": round(start * 1000), "to": round(end * 1000)}, "text": "".join(t for t, _ in tokens),
                "tokens": [{"text": t, "t_dtw": round(at * 100)} for t, at in tokens]}

    def _run(self, whisper_json: bytes, *args):
        """Run makesub on a 60-second video with a stand-in for whisper-cli that returns this JSON."""
        d = self.video(self.tmp / "m" / "E01.mkv", dur=60).parent
        tools = self.folder("bin", {"answer.json": whisper_json})
        (tools / "whisper-cli").write_text(f"""#!/bin/sh
while [ $# -gt 0 ]; do [ "$1" = -of ] && out=$2; shift; done
cp '{tools}/answer.json' "$out.json"
""")
        (tools / "whisper-cli").chmod(0o755)
        model = self.folder("model", {"ggml-base.bin": b""}) / "ggml-base.bin"
        path = os.environ["PATH"]
        os.environ["PATH"] = f"{tools}{os.pathsep}{path}"
        try:
            return self.cli(makesub, d, "-m", model, *args)
        finally:
            os.environ["PATH"] = path

    def _subtitles(self, *segments: dict) -> list:
        out = self.tmp / "o.srt"
        makesub.dtw_json_to_srt({"transcription": [*segments, self._segment(80, 83, "A spoken line later on", 80.6, 82.8)]}, 120.0, out)
        cues = common.parse_srt(out)
        self.control(abs(cues[-1].start_sec - 80.3) < 0.1 and abs(cues[-1].end_sec - 83) < 0.5, "a normal line must be timed correctly")
        return cues[:-1]

    def test_MK7_lines_appear_seconds_before_they_are_heard(self):
        """When Whisper only guesses the segment times (0-7 s, 7-10 s, ...), makesub ignores the correct word times it also has"""
        with self.subTest("song"):
            sung = [(0, 7, 6.8, 9.6), (7, 10, 10.1, 13.0), (10, 13, 13.8, 16.5), (13, 16, 17.2, 20.4)]
            cues = self._subtitles(*(self._segment(a, b, f"Line {n} of the opening song", x, y) for n, (a, b, x, y) in enumerate(sung, 1)))
            self.control(len(cues) == 4, f"expected 4 cues, got {len(cues)}")
            early = [round(first - c.start_sec, 1) for c, (_, _, first, _) in zip(cues, sung)]
            self.assertLess(max(early), 1.5, f"the four lines appear {early} seconds before their first word")
        with self.subTest("word at the end of its segment"):
            cue = self._subtitles(self._segment(50, 60, "Help!", 59.95, 59.95))[0]
            self.assertGreater(cue.start_sec, 58, f"the word is said at 59.95 s, but shown from {cue.start_sec:.1f} s")

    def test_MK8_a_short_line_stays_on_screen_for_half_a_minute(self):
        """A line keeps Whisper's end time even when its last word is long gone, so three words can stay for up to 30 seconds"""
        cue = self._subtitles(self._segment(0, 30, "Three sung words", 13.9, 15.1))[0]
        self.assertLess(cue.end_sec, 15.1 + 4, f"the last word is heard at 15.1 s, but the line stays until {cue.end_sec:.1f} s")

    def test_MK9_skipped_speech_goes_unnoticed(self):
        """If Whisper returns one line for a whole minute, makesub reports plain success and doesn't name the stretch without subtitles"""
        r = self._run(json.dumps({"transcription": [self._segment(0, 30, "Only line", 2.1, 2.6)]}).encode())
        self.control(r.rc == 0 and "cues=1 " in r.out, f"run should have worked: {r.text[:300]}")
        self.assertRegex(r.text, r"(?i)(check|warn|missing|without|no subtitles).*\d:\d\d", f"one line in 60 seconds, and all it says is: {r.out.splitlines()[1].split('| ')[-1]!r}")

    def test_MK10_one_line_is_repeated_twenty_times(self):
        """A repetition loop (the same sentence every second) goes into the subtitles, although the documentation says loops are eliminated"""
        twice = [self._segment(t, t + 2, "Hold on tight", t + 0.4, t + 1.6) for t in (10, 13)]
        loop = [self._segment(20 + i, 21 + i, "Where are we going now?", 20.1 + i, 20.9 + i) for i in range(20)]
        texts = [c.text for c in self._subtitles(*twice, *loop)]
        self.control(texts.count("Hold on tight") == 2, "a line that is said twice must stay")
        with self.subTest("English"):
            self.assertLess(texts.count("Where are we going now?"), 5)
        with self.subTest("Japanese"):
            loop = [self._tokens(i, i + 1, ("どう", 0.1 + i), ("した", 0.3 + i), ("の", 0.5 + i), ("？", 0.6 + i)) for i in range(20)]
            self.assertLess(len(self._subtitles(*loop)), 5)

    def test_MK12_one_subtitle_holds_half_a_minute_of_dialogue(self):
        """makesub never divides a line: three sentences with pauses between them are one block, shown long before they are spoken"""
        seg = self._segment(0, 30, "Wait here until I call you. Did you hear that strange noise? We should leave this place.", 0, 0)
        times = [2 + 0.3 * i for i in range(6)] + [13 + 0.3 * i for i in range(6)] + [26 + 0.3 * i for i in range(5)]
        for token, t in zip(seg["tokens"], times):
            token["t_dtw"] = round(t * 100)
        cues = self._subtitles(seg)
        self.control(" ".join(c.text for c in cues) == seg["text"].strip(), "no word may be lost")
        shown = next(c for c in cues if "We should leave" in c.text).start_sec
        with self.subTest("English"):
            self.assertGreater(shown, 24, f"the third sentence is spoken at 26 s, but it is on screen from {shown:.1f} s")
        with self.subTest("Japanese"):
            cues = self._subtitles(self._tokens(0, 14, ("行く", 1), ("よ", 1.3), ("。", 1.4), ("待って", 5.5), ("。", 6), ("危ない", 10.5), ("よ", 11), ("。", 11.2)))
            self.assertEqual([c.text for c in cues], ["行くよ。", "待って。", "危ないよ。"])

    def test_MK11_japanese_videos_can_fail_completely(self):
        """whisper-cli may split one Japanese character over two tokens; its JSON is then not valid UTF-8 and makesub gives up"""
        whole = json.dumps({"transcription": [self._segment(2, 5, "\u884c\u304f \u3088", 2.1, 4.6)]}, ensure_ascii=False).encode()
        self.control(self._run(whole, "-l", "ja").rc == 0, "Japanese text with whole characters must work")
        char = "\u884c".encode()
        split = whole.replace(b'{"text": " ' + char, b'{"text": " ' + char[:2] + b'", "t_dtw": 210}, {"text": "' + char[2:])
        self.control(split != whole, "the character should have been split")
        with self.subTest("the file is made"):
            r = self._run(split, "-l", "ja")
            self.assertEqual(r.rc, 0, next((x for x in r.text.splitlines() if "codec" in x or "FAILED" in x), r.text)[:160])
        with self.subTest("the character is complete and keeps its time"):
            seg = json.dumps({"transcription": [self._tokens(0, 7, ("AB", 4.2), ("CD！", 4.3))]}, ensure_ascii=False).encode()
            r = self._run(seg.replace(b'"text": "AB"', b'"text": "' + char[:2] + b'"').replace(b'"text": "CD', b'"text": "' + char[2:]).replace(b"ABCD", char), "-l", "ja")
            self.assertEqual(r.rc, 0, "no subtitles at all")
            cue, = common.parse_srt(next(self.tmp.rglob("E01.srt")))
            self.assertEqual((cue.text, cue.start_sec > 3), ("\u884c！", True), f"spoken at 4.2 s, shown from {cue.start_sec} s")


class Muxsub(ProofCase):
    def setUp(self):
        super().setUp()
        self.need("ffmpeg", "ffprobe")

    def _one(self, name: str, text: str | bytes = TWO, ext=".mkv", **video) -> Path:
        d = self.folder(name, {"E01.srt": text})
        return self.video(d / f"E01{ext}", **video)

    def test_MUX1_a_replaced_video_is_overwritten_by_the_old_backup(self):
        """After you replace E01.mkv with a better rip, re-running muxsub --in-place destroys the new file"""
        f = self._one("d", size="160x120")
        self.control(self.cli(muxsub, f, "--in-place").rc == 0, "first run must work")
        rerun = self.cli(muxsub, f, "--in-place")
        self.control(rerun.rc == 0 and self.width(f) == 160, f"re-running on an unchanged video must keep working: {rerun.err}")
        self.video(f, size="320x240")
        r = self.cli(muxsub, f, "--in-place")
        with self.subTest("a better rip"):
            self.assertIn(320, [self.width(p) for p in f.parent.glob("*.mkv")], f"the new 320px rip no longer exists anywhere; rc={r.rc}, stderr={r.err!r}")
        for name, change in {"a second audio track": ["-map", "0:v", "-map", "0:a", "-map", "0:a"], "a title": ["-map", "0", "-metadata", "title=My title"]}.items():
            with self.subTest(f"the same video with {name}"):
                g = self._one(name.replace(" ", ""))
                self.control(self.cli(muxsub, g, "--in-place").rc == 0, "first run must work")
                self.ff("-i", g, *change, "-c", "copy", self.tmp / "new.mkv")
                (self.tmp / "new.mkv").replace(g)
                r = self.cli(muxsub, g, "--in-place")
                tags = common.ffprobe_info(g)["format"].get("tags", {})
                self.assertTrue(len(self.streams(g, "audio")) == 2 or tags.get("title") == "My title", f"{name} was thrown away, rc={r.rc}")

    def test_MUX2_subtitles_of_another_season_are_embedded(self):
        """With -r and --srt-dir, S2/E01 silently receives S1's E01.srt when its own is missing"""
        root = self.tmp / "Show"
        self.video(root / "S1" / "E01.mkv"), self.video(root / "S2" / "E01.mkv")
        subs = self.folder("srts", {"E01.srt": srt(["SEASON ONE LINE"])})
        self.cli(muxsub, root, "-r", "--in-place", "--srt-dir", subs)
        got = self.embedded_srt(root / "S2" / "E01.mkv") if self.streams(root / "S2" / "E01.mkv", "subtitle") else ""
        with self.subTest("an episode number that both seasons have"):
            self.assertNotIn("SEASON ONE LINE", got)
        with self.subTest("an episode number that only season 2 has"):
            self.video(root / "S2" / "E02.mkv")
            (subs / "E02.srt").write_text(srt(["SEASON ONE LINE"]))
            self.cli(muxsub, root, "-r", "--in-place", "--srt-dir", subs)
            self.assertEqual(self.streams(root / "S2" / "E02.mkv", "subtitle"), [], "nothing shows that this E02.srt belongs to season 2")
        with self.subTest("only one season is there"):
            self.video(self.tmp / "Other" / "S2" / "E01.mkv")
            r = self.cli(muxsub, self.tmp / "Other", "-r", "-o", self.tmp / "out", "--srt-dir", subs)
            self.assertTrue(r.rc != 0 or "E01.srt" in r.text, "nothing shows that this E01.srt belongs to season 2, and the output doesn't mention it")

    def test_MUX3_cues_with_non_utf8_text_vanish_but_success_is_reported(self):
        """A Latin-1 SRT loses every cue that has an accent, and muxsub reports success"""
        f = self._one("d", srt(["Plain", "Café", "Plain", "Déjà vu", "Plain"]).encode("latin-1"), dur=6)
        r = self.cli(muxsub, f, "-o", self.tmp / "out")
        n = self.embedded_srt(self.tmp / "out" / "E01.mkv").count("-->") if r.rc == 0 else 0
        self.assertTrue(r.rc != 0 or n == 5, f"{n} of 5 cues embedded, rc={r.rc}, stdout={r.out.splitlines()[0]!r}")

    def test_MUX4_valid_language_codes_always_fail(self):
        """--lang und/auto (MKV), cs/el/ro (MP4) and de/zh/nl (MOV) are refused after the remux"""
        for ext, codes in {".mkv": ("und", "auto"), ".mp4": ("cs", "el", "ro"), ".mov": ("de", "zh", "nl")}.items():
            f = self._one(ext[1:], ext=ext)
            self.control(self.cli(muxsub, f, "-o", self.tmp / "ok", "--lang", "en").rc == 0, f"--lang en must work for {ext}")
            for code in codes:
                with self.subTest(f"{ext} --lang {code}"):
                    r = self.cli(muxsub, f, "-o", self.tmp / "out", "--lang", code)
                    self.assertEqual(r.rc, 0, r.err.strip()[-60:])
        with self.subTest("a typing error must stay an error"):
            self.assertNotEqual(self.cli(muxsub, f, "-o", self.tmp / "typo", "--lang", "jp").rc, 0)

    def test_MUX5_documented_containers_do_not_work(self):
        """.webm and .avi (listed in the README) always fail, as does .m4v with E-AC-3 audio"""
        cases = {".webm": ("libvpx-vp9", "libopus", ()), ".avi": ("mpeg4", "ac3", ()), ".m4v": ("libx264", "eac3", ("-f", "mp4"))}
        for ext, (v, a, extra) in cases.items():
            with self.subTest(ext):
                f = self._one(ext[1:], ext=ext, v=v, a=a, extra=extra)
                r = self.cli(muxsub, f, "-o", self.tmp / "out")
                explained = "cannot hold subtitles" in r.err.lower() or "not supported" in r.err.lower()
                self.assertTrue(r.rc == 0 or (ext == ".avi" and explained), f"rc={r.rc}: ...{r.err.strip()[-70:]}")

    def test_MUX6_subtitle_text_is_changed_while_embedding(self):
        """MKV embedding rewrites text: 'a < b' becomes a bold tag, braces and unknown tags are deleted"""
        lines = ["if a < b and b > c", "C:\\new\\Notes", "{sighs} Hello", "{Y:i}curly", "<sarcasm>Sure</sarcasm>"]
        f = self._one("d", srt(lines), dur=6)
        self.control(self.cli(muxsub, f, "-o", self.tmp / "out").rc == 0, "remux must work")
        got = self.embedded_srt(self.tmp / "out" / "E01.mkv")
        self.assertEqual([l for l in lines if l not in got], [], "text altered in a 'lossless' embed")

    def test_MUX7_cover_art_becomes_an_ordinary_video_track(self):
        """MKV cover art is documented as preserved, but turns into a second video stream"""
        d = self.folder("d", {"E01.srt": TWO})
        plain = self.video(self.tmp / "v.mkv")
        self.ff("-f", "lavfi", "-i", "color=c=red:s=64x64:d=1", "-frames:v", "1", self.tmp / "cover.jpg")
        self.ff("-i", plain, "-map", "0", "-c", "copy", "-attach", self.tmp / "cover.jpg", "-metadata:s:t:0", "mimetype=image/jpeg",
                "-metadata:s:t:0", "filename=cover.jpg", d / "E01.mkv")
        pics = lambda p: sum(s["disposition"]["attached_pic"] for s in self.streams(p, "video"))
        self.control(pics(d / "E01.mkv") == 1, "input must have cover art")
        self.control(self.cli(muxsub, d / "E01.mkv", "-o", self.tmp / "out").rc == 0, "remux must work")
        self.assertEqual(pics(self.tmp / "out" / "E01.mkv"), 1, "cover art is no longer marked as an attached picture")

    def test_MUX8_no_default_sub_has_no_effect_on_mp4(self):
        """--no-default-sub on MP4 still produces a default-on track, without saying so"""
        f = self._one("d", ext=".mp4")
        r = self.cli(muxsub, f, "-o", self.tmp / "out", "--no-default-sub")
        self.control(r.rc == 0, "remux must work")
        flag = self.streams(self.tmp / "out" / "E01.mp4", "subtitle")[0]["disposition"]["default"]
        self.assertTrue(flag == 0 or "default" in r.text.lower(), "option silently ignored")

    def test_MUX9_interrupted_commit_or_ctrl_c_leaves_a_mess(self):
        """An error between the two renames leaves no E01.mkv at all; Ctrl-C leaves a partial .remux.tmp file"""
        with self.subTest("error during commit"):
            f = self._one("a")
            real, calls = os.replace, []

            def flaky(a, b):
                calls.append(b)
                if len(calls) == 2:
                    raise OSError(5, "Input/output error")
                return real(a, b)
            with mock.patch.object(muxsub.os, "replace", flaky):
                self.cli(muxsub, f, "--in-place")
            self.assertTrue(f.exists(), f"E01.mkv is missing from its folder: {sorted(p.name for p in f.parent.iterdir())}")
        with self.subTest("Ctrl-C"):
            f = self._one("b")
            real_run = subprocess.run

            def interrupted(cmd, *a, **k):
                if cmd[0] == "ffmpeg" and "remux.tmp" in str(cmd[-1]):
                    Path(cmd[-1]).write_bytes(b"partial")
                    raise KeyboardInterrupt
                return real_run(cmd, *a, **k)
            with mock.patch.object(muxsub.subprocess, "run", interrupted):
                self.cli(muxsub, f, "--in-place")
            self.assertEqual([p.name for p in f.parent.iterdir() if "remux.tmp" in p.name], [])

    def test_MUX10_small_metadata_and_message_problems(self):
        """Wrong track title, silently removed tracks, backups and earlier output treated as new videos, unclear errors"""
        f = self._one("a")
        with self.subTest("title"):
            self.cli(muxsub, f, "-o", self.tmp / "out", "--lang", "jpn")
            self.assertNotIn("English", self.streams(self.tmp / "out" / "E01.mkv", "subtitle")[0]["tags"].get("title", ""))
        with self.subTest("dropped tracks"):
            again = self.folder("again", {"E01.srt": TWO}) / "E01.mkv"
            again.write_bytes((self.tmp / "out" / "E01.mkv").read_bytes())
            r = self.cli(muxsub, again, "--in-place", "--no-backup")
            self.control(r.rc == 0 and len(self.streams(again, "subtitle")) == 1, "remux must work")
            self.assertRegex(r.text.lower(), r"replac|remov|dropp", "an existing subtitle track was deleted for good without a word")
        with self.subTest("file mode"):
            os.chmod(f, 0o600)
            self.cli(muxsub, f, "--in-place")
            self.assertEqual(oct(stat.S_IMODE(f.stat().st_mode)), "0o600")
        with self.subTest("old backup with --no-backup"):
            d = self._one("c").parent
            (d / "E01_no-srt.mkv").write_bytes((d / "E01.mkv").read_bytes())
            r = self.cli(muxsub, d, "--in-place", "--no-backup")
            self.assertNotIn("E01_no-srt", r.text, "the backup itself was processed as a video")
        with self.subTest("output folder inside the input folder"):
            d = self._one("e").parent
            for _ in range(2):
                r = self.cli(muxsub, d, "-r", "-o", d / "out", "--srt-dir", d)
            self.assertLessEqual({str(p.relative_to(d)) for p in d.rglob("*.mkv")}, {"E01.mkv", "out/E01.mkv"}, "the second run processed its own output")
        with self.subTest("SRT runs past the video"):
            g = self._one("b", srt(["a", "b"], step=6.0))
            r = self.cli(muxsub, g, "-o", self.tmp / "out2")
            self.assertTrue(r.rc == 0 or "srt" in r.err.lower().split("failed:")[-1] or "subtitle" in r.err.lower(), r.err.strip()[-60:])

    def test_MUX11_dolby_vision_is_lost_in_mp4(self):
        """The Dolby Vision record of an MP4 disappears and the file is still reported as a success"""
        d = self.folder("d", {"E01.srt": TWO})
        (d / "E01.mp4").write_bytes(add_dolby_vision(self.video(self.tmp / "plain.mp4").read_bytes()))
        records = lambda p: [x["side_data_type"] for x in self.streams(p, "video")[0].get("side_data_list", []) if "DOVI" in x["side_data_type"]]
        self.control(records(d / "E01.mp4"), "ffprobe must see the record in the input")
        r = self.cli(muxsub, d / "E01.mp4", "-o", self.tmp / "out")
        self.assertTrue(r.rc != 0 or records(self.tmp / "out" / "E01.mp4"), f"record gone, reported as: {r.out.strip().splitlines()[-1]}")

    def test_MUX12_track_names_are_lost_in_mp4(self):
        """Names of audio tracks, such as 'Commentary', disappear from MP4 and MOV files"""
        for ext in (".mp4", ".mov"):
            with self.subTest(ext):
                f = self.video(self.folder(f"d{ext}", {"E01.srt": TWO}) / f"E01{ext}", langs=("eng", "eng"),
                               extra=("-metadata:s:a:0", "title=Surround", "-metadata:s:a:1", "title=Commentary"))
                names = lambda p: [s["tags"].get("name") for s in self.streams(p, "audio")]
                self.control(names(f) == ["Surround", "Commentary"], f"input should have names, got {names(f)}")
                self.control(self.cli(muxsub, f, "-o", self.tmp / "out").rc == 0, "remux must work")
                self.assertEqual(names(self.tmp / "out" / f.name), ["Surround", "Commentary"])
