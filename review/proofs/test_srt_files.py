"""Proofs: SRT parsing/rewriting, GNU patch output, diff2patch, and file safety."""

from __future__ import annotations

import json
import subprocess
import sys

from _support import ProofCase, REPO, common, diff2patch, edits, gnu_patch, makesub, muxsub, srt, srt_proofread

CUE1 = "1\n00:00:01,000 --> 00:00:02,000\nOh, Belma!\n\n"
CUE3 = "3\n00:00:05,000 --> 00:00:06,000\nBye.\n\n"


class SrtIntegrity(ProofCase):
    def test_SRT1_cues_the_parser_cannot_read_are_deleted_from_the_file(self):
        """Cues with '-->' lacking spaces, or text after a blank line, are deleted by --in-place"""
        cases = {
            "arrow without spaces": ("2\n00:00:03,000-->00:00:04,000\nKEEP THIS LINE\n\n", "KEEP THIS LINE"),
            "blank line inside a cue": ("2\n00:00:03,000 --> 00:00:04,000\n- First\n\n- KEEP THIS LINE\n\n", "KEEP THIS LINE"),
        }
        for name, (middle, must_survive) in cases.items():
            with self.subTest(name):
                d = self.folder(name.replace(" ", "_"), {"E01.srt": CUE1 + middle + CUE3})
                r = self.proofread_rules(d, "--in-place")
                got = (d / "E01.srt").read_text()
                self.control("Velma" in got or r.rc != 0, "the rule edit was neither applied nor refused")
                self.assertIn(must_survive, got, f"subtitle text silently deleted; tool said: {r.out.strip()!r}")

    def test_SRT2_patch_changes_a_different_cue_than_the_one_reviewed(self):
        """--patch writes the edit into the wrong cue when parser and patcher count cues differently"""
        cases = {
            "separator line holding a space": "1\n00:00:01,000 --> 00:00:02,000\nHello.\n \n2\n00:00:03,000 --> 00:00:04,000\nMiddle.\n\n3\n00:00:05,000 --> 00:00:06,000\nBye, Belma.\n\n",
            "empty cue without index": "00:00:01,000 --> 00:00:02,000\n\n00:00:03,000 --> 00:00:04,000\nMiddle.\n\n00:00:05,000 --> 00:00:06,000\nBye, Belma.\n\n",
            "byte order mark, no index": "\ufeff00:00:01,000 --> 00:00:02,000\nBye, Belma.\n\n00:00:03,000 --> 00:00:04,000\nMiddle.\n\n",
            "blank line after the index": "1\n00:00:01,000 --> 00:00:02,000\nBye, Belma.\n\n2\n\n00:00:03,000 --> 00:00:04,000\nMiddle.\n\n",
        }
        with self.subTest("a spoken number, then a cue without index"):
            path = self.folder("number", {"E01.srt": "1\n00:00:01,000 --> 00:00:02,000\n1984\n00:00:03,000 --> 00:00:04,000\nBye.\n\n"}) / "E01.srt"
            self.assertEqual([c.text for c in common.parse_srt(path)], ["1984", "Bye."])
        for name, text in cases.items():
            with self.subTest(name):
                d = self.folder(name.replace(" ", "_"), {"E01.srt": text})
                r = self.proofread_rules(d, "--patch")
                self.control("Velma" in r.out, "no patch was produced")
                removed = [l[1:] for l in r.out.splitlines() if l.startswith("-") and not l.startswith("---")]
                self.assertEqual(removed, ["Bye, Belma."], "the patch overwrites an unrelated cue")

    def test_SRT3_rewriting_loses_position_data_and_line_endings(self):
        """--in-place drops X1/Y1 position data and converts CRLF files to LF for cues nobody edited"""
        with self.subTest("position coordinates"):
            d = self.folder("pos", {"E01.srt": CUE1 + "2\n00:00:03,000 --> 00:00:04,000 X1:100 X2:200 Y1:10 Y2:40\nSign text\n\n"})
            self.proofread_rules(d, "--in-place")
            got = (d / "E01.srt").read_text()
            self.control("Velma" in got, "edit was not applied")
            self.assertIn("X1:100 X2:200 Y1:10 Y2:40", got)
        with self.subTest("CRLF"):
            d = self.folder("crlf", {"E01.srt": (CUE1 + CUE3).replace("\n", "\r\n")})
            self.proofread_rules(d, "--in-place")
            raw = (d / "E01.srt").read_bytes()
            self.control(b"Velma" in raw, "edit was not applied")
            self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"), "CRLF file was converted to LF")

    def test_SRT4_a_failed_write_destroys_the_original(self):
        """A full disk (or crash) during --in-place truncates the only copy of the SRT"""
        d = self.folder("w", {"E01.srt": srt([f"Oh, Belma, line {i}!" for i in range(300)])})
        before = (d / "E01.srt").read_text()
        code = (
            "import resource, signal, sys; sys.path.insert(0, %r); signal.signal(signal.SIGXFSZ, signal.SIG_IGN); "
            "resource.setrlimit(resource.RLIMIT_FSIZE, (4096, 4096)); from vd_rip_utils import srt_proofread as s; "
            "raise SystemExit(s.main(sys.argv[1:]))" % str(REPO)
        )
        r = subprocess.run([sys.executable, "-c", code, str(d), "--in-place", "--no-backup", "--rules-only", "--replacements",
                            str(self.rules_file()), "--no-env-file"], capture_output=True, text=True, timeout=60)
        self.control(r.returncode != 0 and "FAILED" in r.stderr, f"the write should have failed: {r.stderr[:200]}")
        after = (d / "E01.srt").read_text()
        self.assertEqual(len(after), len(before), "write failed and the original file was left truncated")

    def test_SRT5_bad_timestamps_are_misread_or_fail_without_a_location(self):
        """'00:00:01,5' becomes 1.005 s, and one bad timestamp fails the file with a cryptic message"""
        with self.subTest("fraction"):
            self.control(common.parse_srt_ts("00:00:01,500") == 1.5, "normal timestamps must parse")
            self.assertAlmostEqual(common.parse_srt_ts("00:00:01,5"), 1.5)
        with self.subTest("message"):
            d = self.folder("bad", {"E01.srt": CUE1 + "2\n00:00:03 --> 00:00:04,000\nx\n\n"})
            r = self.proofread_rules(d, "--in-place")
            self.assertRegex(r.err, r"(?i)(cue|line|block)\s*#?2|00:00:03", "message does not say which cue is broken")
        with self.subTest("a time range that is spoken"):
            d = self.folder("talk", {"E01.srt": CUE1.replace("Oh, Belma!", "Oh, Belma!\n10:30 --> 11:00 is lunch")})
            r = self.proofread_rules(d, "--in-place")
            self.assertEqual((r.rc, "Velma!\n10:30 --> 11:00 is lunch" in (d / "E01.srt").read_text()), (0, True), r.err)

    def test_SRT6_whitespace_cleanup_is_reported_as_a_rule_match(self):
        """Collapsing double spaces is logged as a 'deterministic rule' edit although no rule matched"""
        d = self.folder("sp", {"E01.srt": srt(["Hello.  World."])})
        r = self.proofread_rules(d, "--diff")
        self.assertNotIn("deterministic rule", r.out)


class PatchOutput(ProofCase):
    def _roundtrip(self, name: str, raw: str) -> tuple[subprocess.CompletedProcess, bytes]:
        d = self.folder("p", {name: raw.encode("utf-8")})
        r = self.proofread_rules(d, "--patch")
        self.control("Velma" in r.out, "no patch was produced")
        return gnu_patch(d, r.out), (d / name).read_bytes()

    def setUp(self):
        super().setUp()
        self.need("patch")
        d = self.folder("control", {"E01.srt": CUE1})
        self.control(gnu_patch(d, self.proofread_rules(d, "--patch").out).returncode == 0, "plain case must apply")

    def test_PATCH1_file_names_with_spaces_cannot_be_patched(self):
        """--patch output for 'Show - S01E01.srt' is rejected by GNU patch"""
        p, got = self._roundtrip("Show - S01E01 - Pilot.srt", CUE1)
        self.assertEqual(p.returncode, 0, p.stdout.decode()[:200])
        self.assertIn(b"Velma", got)

    def test_PATCH2_crlf_files_cannot_be_patched(self):
        """--patch output for an SRT with CRLF line endings is rejected by GNU patch (and with a BOM, by git apply)"""
        p, got = self._roundtrip("E01.srt", (CUE1 + CUE3).replace("\n", "\r\n"))
        with self.subTest("CRLF"):
            self.assertEqual(p.returncode, 0, p.stdout.decode()[:200])
            self.assertEqual(got.count(b"\n"), got.count(b"\r\n"))
        with self.subTest("BOM, git apply"):
            self.need("git")
            apply = lambda name, raw: subprocess.run(["git", "apply", "-"], cwd=self.folder(name, {"E01.srt": raw}), capture_output=True,
                                                     input=self.proofread_rules(self.tmp / name, "--patch").out.encode())
            self.control(apply("plain", CUE1 + CUE3).returncode == 0, "git apply must work without a BOM")
            r = apply("bom", "\ufeff" + CUE1 + CUE3)
            self.assertEqual(r.returncode, 0, r.stderr.decode()[:200])

    def test_PATCH3_edit_in_last_cue_without_trailing_newline(self):
        """--patch output is rejected when the file has no final newline and the last cue changes"""
        p, got = self._roundtrip("E01.srt", CUE1.rstrip("\n"))
        self.assertEqual(p.returncode, 0, p.stdout.decode()[:200])
        self.assertIn(b"Velma", got)

    def test_PATCH4_unicode_line_separators_make_a_malformed_patch(self):
        """A U+2028 or U+0085 character inside a cue produces a malformed patch"""
        for ch in ("\u2028", "\u0085"):
            with self.subTest(f"U+{ord(ch):04X}"):
                p, _ = self._roundtrip("E01.srt", CUE1.replace("Belma!", f"Belma!{ch}Look!"))
                self.assertEqual(p.returncode, 0, (p.stdout + p.stderr).decode()[:200])


class Diff2Patch(ProofCase):
    def _convert(self, diff_text: str, folder) -> tuple[object, str, str]:
        saved = self.tmp / "saved.txt"
        saved.write_text(diff_text, encoding="utf-8")
        r = self.cli(diff2patch, saved, "--srt-dir", folder, "--strict")
        gnu_patch(folder, r.out)
        return r.rc, (folder / "E01.srt").read_text(), r.err

    def test_D2P1_tool_status_lines_end_up_inside_subtitles(self):
        """diff2patch copies srt-proofread's own status lines into the last subtitle of a file"""
        self.need("patch")
        two = srt(["Hello there.", "Oh, Belma, look!"])
        expected = srt(["Hello there.", "Oh, Velma, look!"])
        judge = self.llm(lambda n, b: (200, edits((2, "Oh, Velma, look!")), "stop") if b["model"] == "p1"
                         else (200, {"decisions": [{"id": 2, "action": "keep", "text": "", "reason": "ok"}]}, "stop"))
        scenarios = {
            "a later file has no edits": lambda d: self.proofread_rules(d, "--diff"),
            "--report was used": lambda d: self.proofread_rules(d, "--diff", "--report", self.tmp / "rep.json"),
            "--pass2-model was used": lambda d: self.proofread_llm(judge, d, "--diff", "--model", "p1", "--pass2-model", "p2"),
            "a later file fails, saved with 2>&1": lambda d: self.proofread_rules(d, "--diff"),
        }
        d0 = self.folder("control", {"E01.srt": two})
        self.control(self._convert(self.proofread_rules(d0, "--diff").out, d0)[1] == expected, "plain diff must convert")
        for i, (name, produce) in enumerate(scenarios.items()):
            with self.subTest(name):
                files = {"E01.srt": two} | {0: {"E02.srt": srt(["Nothing to fix."])}, 3: {"E02.srt": "1\n00:00:01,000 --> 00:00:02,000\nCaf\xe9\n".encode("latin-1")}}.get(i, {})
                d = self.folder(f"s{i}", files)
                _, got, _ = self._convert(produce(d).out if i < 3 else produce(d).text, d)
                self.assertEqual(got, expected, "status text was written into the subtitle")

    def test_D2P2_edits_that_cannot_be_read_are_lost_without_warning(self):
        """A line break in the model's reason loses the edit; unreadable input exits 0 with an empty patch"""
        self.need("patch")
        with self.subTest("line break in reason"):
            d = self.folder("nl", {"E01.srt": srt(["Oh, Belma, look!"])})
            llm = self.llm(lambda n, b: (200, {"edits": [{"id": 1, "text": "Oh, Velma, look!", "reason": "name\nfix"}]}, "stop"))
            rc, got, err = self._convert(self.proofread_llm(llm, d, "--diff").out, d)
            self.assertTrue("Velma" in got or rc != 0 or err.strip(), "edit vanished: rc=0, no warning")
        with self.subTest("not a diff at all"):
            d = self.folder("junk", {"E01.srt": srt(["x"])})
            rc, _, err = self._convert("this is not srt-proofread output\n", d)
            self.assertTrue(rc != 0 or err.strip(), "nothing parsed, yet rc=0 and no message")


class FileSafety(ProofCase):
    def test_DATA1_no_backup_overwrites_existing_backups(self):
        """--in-place --no-backup also edits the pristine E01.orig.srt backups"""
        d = self.folder("s", {"E01.srt": srt(["Oh, Belma!"])})
        self.proofread_rules(d, "--in-place")
        backup = d / "E01.orig.srt"
        self.control(backup.exists() and "Belma" in backup.read_text(), "first run must create a pristine backup")
        r = self.proofread_rules(d, "--in-place", "--no-backup")
        self.assertIn("Belma", backup.read_text(), f"pristine backup was rewritten: {r.out.strip()!r}")

    def test_DATA2_same_named_files_overwrite_each_other_in_output_dir(self):
        """S1/E01 and S2/E01 written to one -o folder: the first result is silently lost"""
        with self.subTest("srt-proofread -o"):
            a, b = self.folder("S1", {"E01.srt": srt(["Season ONE"])}), self.folder("S2", {"E01.srt": srt(["Season TWO"])})
            out = self.tmp / "out"
            r = self.proofread_rules(a, b, "-o", out)
            merged = "".join(p.read_text() for p in out.rglob("*.srt")) if out.exists() else ""
            self.assertTrue(r.rc != 0 or ("ONE" in merged and "TWO" in merged), f"lost output, rc={r.rc}: {r.out.strip()!r}")
        with self.subTest("srt-proofread --patch"):
            a, b = self.folder("P1", {"E01.srt": srt(["Belma one"])}), self.folder("P2", {"E01.srt": srt(["Belma two"])})
            r = self.proofread_rules(a, b, "--patch")
            heads = [l for l in r.out.splitlines() if l.startswith("--- ")]
            self.assertTrue(r.rc != 0 or len(set(heads)) == 2, f"both patches target the same file: {heads}")
        with self.subTest("makesub same stem, different container"):
            self.need("ffmpeg", "ffprobe")
            d = self.tmp / "V"
            self.video(d / "E01.mkv"), self.video(d / "E01.mp4")
            r = self.cli(makesub, d, "--dry-run")
            targets = [l.split(" -> ")[1] for l in r.out.splitlines() if " -> " in l]
            self.assertTrue(r.rc != 0 or len(set(targets)) == len(targets), f"both videos write {targets[:1]}")

    def test_DATA3_output_dir_equal_to_input_dir_overwrites_originals(self):
        """-o <input folder> replaces the originals with no backup, although the help says 'originals untouched'"""
        with self.subTest("srt-proofread"):
            d = self.folder("s", {"E01.srt": srt(["Oh, Belma!"])})
            r = self.proofread_rules(d, "-o", d)
            kept = "Belma" in "".join(p.read_text() for p in d.glob("*.srt"))
            self.assertTrue(kept, f"original replaced, no backup: rc={r.rc}, {sorted(p.name for p in d.iterdir())}")
        with self.subTest("output folder below the input folder, with -r"):
            d = self.folder("r", {"E01.srt": srt(["Oh, Belma!"]), "S2/E01.srt": srt(["Season two"])})
            r = self.proofread_rules(d, "-r", "-o", d / "S2")
            self.assertIn("Season two", "".join(p.read_text() for p in d.rglob("*.srt")), f"S2/E01.srt was overwritten, no backup, rc={r.rc}")
        with self.subTest("muxsub"):
            self.need("ffmpeg", "ffprobe")
            d = self.folder("v", {"E01.srt": srt(["Hello"])})
            original = self.video(d / "E01.mkv").read_bytes()
            r = self.cli(muxsub, d, "-o", d)
            self.assertIn(original, [p.read_bytes() for p in d.glob("*.mkv")], f"original video is gone: rc={r.rc}, {sorted(p.name for p in d.iterdir())}")

    def test_DATA4_makesub_overwrites_hand_corrected_subtitles(self):
        """Re-running makesub silently replaces an SRT you corrected by hand"""
        self.need("ffmpeg", "ffprobe")
        d = self.tmp / "m"
        self.video(d / "E01.mkv")
        (d / "E01.srt").write_text(srt(["HAND CORRECTED"]))
        fake = self.folder("bin", {"whisper-cli": "#!%s\nimport sys, json\na = sys.argv\njson.dump({'transcription': [{'offsets': "
                                   "{'from': 0, 'to': 900}, 'text': ' machine', 'tokens': []}]}, open(a[a.index('-of') + 1] + '.json', 'w'))\n" % sys.executable})
        (fake / "whisper-cli").chmod(0o755)
        model = self.folder("model", {"ggml-base.en.bin": b""}) / "ggml-base.en.bin"
        import os
        os.environ["PATH"] = f"{fake}{os.pathsep}{os.environ['PATH']}"
        r = self.cli(makesub, d / "E01.mkv", "-m", model)
        everything = "".join(p.read_text() for p in d.iterdir() if p.suffix != ".mkv")
        self.control("machine" in everything or r.rc != 0, f"makesub did not run: {r.text}")
        self.assertIn("HAND CORRECTED", everything, "hand-corrected subtitles are gone, no backup, no warning")


class InteractiveAndReports(ProofCase):
    def test_UX1_interactive_is_ignored_by_patch_and_quit_does_not_quit(self):
        """-i does nothing with --patch/--diff, [q]uit only skips to the next file, --from-report ignores --replacements"""
        d = self.folder("s", {f"E0{i}.srt": srt(["Oh, Belma!"]) for i in (1, 2, 3)})
        with self.subTest("--patch -i"):
            r = self.cli(srt_proofread, d, "--patch", "-i", "--rules-only", "--replacements", self.rules_file(), "--no-env-file", inputs=["n"] * 3)
            self.assertTrue(self.prompts or r.rc != 0, "edits emitted without asking, although -i was given")
        with self.subTest("quit"):
            self.cli(srt_proofread, d, "--in-place", "-i", "--rules-only", "--replacements", self.rules_file(), "--no-env-file", inputs=["q"] * 3)
            self.control(self.prompts, "in-place -i must prompt")
            self.assertEqual(len(self.prompts), 1, "[q]uit kept prompting for the following files")
        with self.subTest("--from-report with --replacements"):
            rep = self.tmp / "rep.json"
            rep.write_text(json.dumps([{"file": str(p), "edits": []} for p in d.iterdir()]))
            judge = self.llm(lambda n, b: (200, {"decisions": []}, "stop"))
            r = self.cli(srt_proofread, d, "--diff", "--from-report", rep, "--replacements", self.rules_file(), "--pass2-model", "j", "--api-base", judge.base, "--no-env-file")
            self.assertTrue("Velma" in r.out or "--replacements" in r.err, "the rules were ignored without a word")

    def test_RPT1_from_report_applies_edits_to_the_wrong_text(self):
        """--from-report replays edits by cue number only, even if the SRT changed or is another season's"""
        judge = self.llm(lambda n, b: (200, {"decisions": []}, "stop"))
        rep = self.tmp / "rep.json"
        with self.subTest("SRT changed after the report"):
            d = self.folder("c", {"E01.srt": srt(["Oh, Belma!", "Unrelated."])})
            self.proofread_rules(d, "--diff", "--report", rep)
            (d / "E01.srt").write_text(srt(["NEW FIRST CUE", "Oh, Belma!", "Unrelated."]))
            r = self.cli(srt_proofread, d, "--in-place", "--from-report", rep, "--pass2-model", "j", "--api-base", judge.base, "--no-env-file")
            self.assertIn("NEW FIRST CUE", (d / "E01.srt").read_text(), f"unrelated cue overwritten: {r.out.strip()!r}")
        with self.subTest("another season's E01"):
            s1, s2 = self.folder("S1", {"E01.srt": srt(["Season ONE Belma"])}), self.folder("S2", {"E01.srt": srt(["Season TWO text"])})
            self.proofread_rules(s1, "--diff", "--report", rep)
            self.control(json.loads(rep.read_text())[0]["edits"], "report must hold the season 1 edit")
            self.cli(srt_proofread, s2, "--in-place", "--from-report", rep, "--pass2-model", "j", "--api-base", judge.base, "--no-env-file")
            self.assertIn("Season TWO text", (s2 / "E01.srt").read_text(), "season 1 dialogue written into season 2")
        with self.subTest("file that is not in the report"):
            d = self.folder("n", {"E01.srt": srt(["Oh, Belma!"])})
            self.proofread_rules(d, "--diff", "--report", rep)
            (d / "E02.srt").write_text(srt(["Never checked, Belma."]))
            r = self.cli(srt_proofread, d, "-o", self.tmp / "o", "--from-report", rep, "--pass2-model", "j", "--api-base", judge.base, "--no-env-file")
            self.assertFalse(r.rc == 0 and (self.tmp / "o" / "E02.srt").exists(), "E02 was never proofread but is written like a finished file, rc=0")
