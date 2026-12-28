"""Proofs: LLM client, guardrails, privacy, context files, and the project's own test suite."""

from __future__ import annotations

import ast
import http.server
import json
import os
import signal
import subprocess
import sys
import threading
from collections import Counter
from pathlib import Path
from unittest import mock

from _support import REPO, ProofCase, common, edits, srt, srt_proofread as sp

KEEP = {"decisions": [{"id": 1, "action": "keep", "text": "", "reason": "ok"}]}


class LlmClient(ProofCase):
    def _run(self, fn, texts, *args):
        d = self.folder("s", {"E01.srt": srt(texts)})
        llm, rep, out = self.llm(fn), self.tmp / "rep.json", self.tmp / "out"
        r = self.proofread_llm(llm, d, "-o", out, "--report", rep, *args)
        got = (out / "E01.srt").read_text() if (out / "E01.srt").exists() else ""
        report = json.loads(rep.read_text()) if rep.exists() else []
        return r, got, report, llm.requests

    def test_LLM1_rest_of_a_chunk_is_skipped_after_four_truncations(self):
        """After four truncated answers the remaining cues are never checked, and the run reports success"""
        def fn(n, body):
            if n <= 4:
                return 200, '{"edits": [{"id": %d, "text": "a lyric that is cu' % n, "content_filter"
            return 200, edits((6, "Oh, Velma, look!")), "stop"
        r, got, _, reqs = self._run(fn, ["one", "two", "three", "four", "five", "Oh, Belma, look!"])
        self.control(len(reqs) >= 4 and got, "expected four truncated answers and an output file")
        told = any(w in r.err.lower() for w in ("not checked", "skipped", "unchecked", "giving up"))
        self.assertTrue("Velma" in got or r.rc != 0 or told, f"cue 6 never checked; rc={r.rc}, {len(reqs)} requests; last message: {r.err.strip().splitlines()[-1]!r}")

    def test_LLM2_cut_off_answers_are_treated_as_complete(self):
        """finish_reason=length is ignored: later cues go unchecked and unjudged edits count as 'kept'"""
        with self.subTest("pass 1"):
            def fn(n, body):
                if n == 1:
                    return 200, '{"edits": [{"id": 1, "text": "Oh, Velma!", "reason": "r"},', "length"
                return 200, edits((3, "Hey, Velma!")), "stop"
            r, got, _, _ = self._run(fn, ["Oh, Belma!", "middle", "Hey, Belma!"])
            self.control("Oh, Velma!" in got, "the complete part of the answer must be used")
            self.assertTrue("Hey, Velma!" in got or r.rc != 0, "cue 3 never checked, rc=0")
        for name, first in (("cut inside an edit", '{"edits": [{"id": 1, "text": "Oh, Velma!", "reason": "r"}, {"id": 3, "text": "Hey, Vel'),
                            ("JSON closed by the server", json.dumps(edits((1, "Oh, Velma!"))))):
            with self.subTest(name):
                def fn(n, body, first=first):
                    asked = body["messages"][1]["content"].split("[3]")[0].count("DO NOT EDIT") < 2  # is cue 3 editable?
                    return (200, first, "length") if n == 1 else (200, edits((3, "Hey, Velma!")) if asked else edits(), "stop")
                r, got, _, _ = self._run(fn, ["Oh, Belma!", "middle", "Hey, Belma!"])
                self.assertTrue("Hey, Velma!" in got or r.rc != 0, "cue 3 never checked, rc=0")
        with self.subTest("pass 2 judge"):
            def judge(n, body):
                if body["model"] == "p1":
                    return 200, edits((1, "Oh, Velma!"), (2, "Bad edit two!"), (3, "Bad edit three!")), "stop"
                return 200, '{"decisions": [{"id": 1, "action": "keep", "text": "", "reason": "ok"}, {"id": 2, "action": "rev', "length"
            r, _, rep, _ = self._run(judge, ["Oh, Belma!", "Good edit two!", "Good edit three!"], "--model", "p1", "--pass2-model", "p2")
            self.assertTrue(r.rc != 0 or rep[0]["pass2_stats"]["kept"] < 3,
                            f"two edits the judge never ruled on are reported as kept: {rep and rep[0]['pass2_stats']}")
        with self.subTest("pass 2 judge, cut inside the first decision"):
            def judge(n, body):
                if body["model"] == "p1":
                    return 200, edits((1, "Oh, Velma!"), (2, "Hey, Velma!")), "stop"
                return (200, '{"decisions": [{"id": 1, "act', "length") if n == 2 else (200, {"decisions": [{"id": 2, "action": "keep", "text": "", "reason": "ok"}]}, "stop")
            _, got, _, _ = self._run(judge, ["Oh, Belma!", "Hey, Belma!"], "--model", "p1", "--pass2-model", "p2")
            self.assertIn("Hey, Velma!", got, "one cut-off decision fails the whole file")

    def test_LLM3_model_text_can_add_or_split_cues(self):
        """A model answer with a blank line or a timestamp changes the number of cues; a null answer writes 'None'"""
        long = "Well, gang, I guess that about wraps up the mystery of the haunted pirate ship and its crew"
        cases = {
            "timestamp block": (long, long + "\n\n99\n00:59:00,000 --> 00:59:59,000\nInjected"),
            "blank line": ("Hello there, my friend Belma.", "Hello there,\n\nmy friend Velma."),
        }
        with self.subTest("text is null"):
            _, got, _, _ = self._run(lambda n, b: (200, edits((1, None)), "stop"), ["Yes.", "Next cue."])
            self.control("Next cue." in got, "no output written")
            self.assertNotIn("None", got, "the subtitle 'Yes.' was replaced by the word 'None'")
        for name, (orig, new) in cases.items():
            with self.subTest(name):
                r, got, _, _ = self._run(lambda n, b, new=new: (200, edits((1, new)), "stop"), [orig, "Next cue."])
                path = self.tmp / "check.srt"
                path.write_text(got)
                self.control(got, "no output written")
                cues = common.parse_srt(path)
                self.assertEqual((got.count("-->"), len(cues)), (2, 2), "cue count changed")
                self.assertTrue(r.rc != 0 or "Velma" not in new or "my friend Velma." in cues[0].text, "text after the blank line is lost on the next parse")

    def test_LLM4_one_temporary_error_discards_paid_work(self):
        """HTTP 429 is not retried, and a failing judge throws away finished Pass-1 results"""
        with self.subTest("429 once"), mock.patch.object(sp.time, "sleep", lambda s: None):
            fn = lambda n, b: (429, "rate limited", "") if n == 2 else (200, edits((1, "Oh, Velma!"), (2, "Hey, Velma!")), "stop")
            r, got, _, _ = self._run(fn, ["Oh, Belma!", "Hey, Belma!"], "--chunk-size", "1")
            self.assertEqual((r.rc, got.count("Velma")), (0, 2), f"chunk 1 was paid for and lost: {r.err.strip()[:120]!r}")
        with self.subTest("connection lost once"), mock.patch.object(sp.time, "sleep", lambda s: None):
            r, got, _, _ = self._run(lambda n, b: (0, "", "") if n == 1 else (200, edits((1, "Oh, Velma!")), "stop"), ["Oh, Belma!"])
            self.assertEqual((r.rc, got.count("Velma")), (0, 1), r.err.strip()[:160])
        with self.subTest("judge down"), mock.patch.object(sp.time, "sleep", lambda s: None):
            fn = lambda n, b: (200, edits((1, "Oh, Velma!")), "stop") if b["model"] == "p1" else (500, "judge down", "")
            _, _, rep, _ = self._run(fn, ["Oh, Belma!"], "--model", "p1", "--pass2-model", "p2")
            self.assertTrue(any(e.get("pass1_edits") or e.get("edits") for e in rep), f"Pass-1 result missing from the report: {rep}")

    def test_LLM5_unrelated_400_turns_off_structured_output_for_later_files(self):
        """One 'context too long' error silently removes the JSON schema from every later request"""
        d = self.folder("s", {"E01.srt": srt(["BIGFILE"]), "E02.srt": srt(["fine"])})
        fn = lambda n, b: (400, "maximum context length is 8192 tokens", "") if "BIGFILE" in b["messages"][1]["content"] else (200, edits(), "stop")
        llm = self.llm(fn)
        self.proofread_llm(llm, d, "--diff")
        first, last = llm.requests[0][0], llm.requests[-1][0]
        self.control(first["response_format"]["type"] == "json_schema" and "BIGFILE" not in last["messages"][1]["content"], "need one request per file")
        self.assertEqual((last.get("response_format") or {}).get("type"), "json_schema")

    def test_LLM6_answers_in_another_shape_count_as_no_edits(self):
        """A bare list, a single edit, or another key name is reported as 'nothing to fix'"""
        edit = {"id": 1, "text": "Oh, Velma!", "reason": "r"}
        for name, answer in {"bare list": [edit], "single edit": edit, "other key": {"corrections": [edit]}, "an error": {"errors": ["rate limit"]},
                             "an error next to an empty list": {"data": [], "error": "rate limit"}}.items():
            with self.subTest(name):
                r, got, _, _ = self._run(lambda n, b, a=answer: (200, json.dumps(a), "stop"), ["Oh, Belma!"])
                self.assertTrue("Velma" in got or r.rc != 0, "answer dropped, but reported as a finished file")
        with self.subTest("list with text around it"):
            _, got, _, _ = self._run(lambda n, b: (200, f"Here are the fixes:\n{json.dumps([edit, {**edit, 'id': 2}])}\nDone.", "stop"), ["Oh, Belma!", "Oh, Belma!"])
            self.assertEqual(got.count("Velma"), 2, "a readable answer fails the file")
        with self.subTest("brackets in the text before the answer"):
            _, got, _, _ = self._run(lambda n, b: (200, f'I checked cues [1..60]:\n{json.dumps({"edits": [edit]})}', "stop"), ["Oh, Belma!"])
            self.assertIn("Velma", got, "a readable answer fails the file")

    def test_LLM7_draft_inside_think_tags_is_applied(self):
        """JSON drafted in a <think> block is used instead of the final answer"""
        raw = '<think>Draft: {"edits": [{"id": 1, "text": "DRAFT", "reason": "x"}]} no, keep it.</think>\n{"edits": []}'
        self.control(sp.extract_json_object('{"edits": []}') == {"edits": []}, "plain answer must parse")
        self.assertEqual(sp.extract_json_object(raw).get("edits"), [])

    def test_LLM8_report_records_settings_that_were_not_used(self):
        """The report claims reasoning_effort=xhigh after the server refused it; a refused temperature is not mentioned"""
        def fn(n, b):
            for key in ("reasoning_effort", "temperature"):
                if key in b:
                    return 400, f"Unsupported parameter: {key}", ""
            return 200, edits(), "stop"
        r, _, rep, reqs = self._run(fn, ["a"], "--reasoning-effort", "xhigh")
        self.control("reasoning_effort" not in reqs[-1][0] and rep, "server must end up without the parameter")
        with self.subTest("report"):
            effective = rep[0].get("effective_reasoning_effort", rep[0]["reasoning_effort"])
            self.assertNotEqual(effective, "xhigh", "report states an effort level that was never applied")
        with self.subTest("temperature"):
            self.assertIn("temperature", r.err.lower())

    def test_LLM9_useless_settings_and_repeated_doomed_requests(self):
        """--chunk-size -5 checks nothing and exits 0; an answer cut off by length is requested again unchanged"""
        with self.subTest("negative chunk size"):
            r, _, _, reqs = self._run(lambda n, b: (200, edits((1, "Oh, Velma!")), "stop"), ["Oh, Belma!"], "--chunk-size", "-5")
            self.assertTrue(r.rc != 0 or reqs, "no request sent, yet rc=0 and 'Done'")
        with self.subTest("identical retry"):
            _, _, _, reqs = self._run(lambda n, b: (200, None, "length"), ["a"])
            bodies = [json.dumps(b, sort_keys=True) for b, _ in reqs]
            self.assertEqual(len(bodies), len(set(bodies)), "the same over-long request was paid for twice")

    def test_LLM10_ctrl_c_loses_the_report_of_finished_files(self):
        """The report is only written at the very end, so interrupting a long run loses every paid result"""
        d = self.folder("s", {"E01.srt": srt(["Oh, Belma!"]), "E02.srt": srt(["x"])})
        second, stopped = threading.Event(), threading.Event()
        self.addCleanup(stopped.set)

        def fn(n, b):
            if n == 2:
                second.set()
                stopped.wait(40)  # no answer until the tool is gone, so it cannot finish the run first
            return 200, edits((1, "Oh, Velma!")), "stop"
        llm, rep = self.llm(fn), self.tmp / "rep.json"
        # Background jobs of a shell start with Ctrl-C ignored, so switch it back on
        code = (f"import signal, sys; signal.signal(signal.SIGINT, signal.default_int_handler); sys.path.insert(0, {str(self.isolated_package())!r}); "
                "from vd_rip_utils import srt_proofread as s; s.main()")
        p = subprocess.Popen([sys.executable, "-c", code, str(d), "--diff", "--report", str(rep), "--api-base", llm.base, "--no-env-file"],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.control(second.wait(20), "second file was never reached")
        p.send_signal(signal.SIGINT)
        p.communicate(timeout=20)
        self.control(p.returncode != 0, "the run ended normally instead of being interrupted")
        done = [Path(e["file"]).name for e in json.loads(rep.read_text())] if rep.exists() else []
        self.assertIn("E01.srt", done, "result of the finished first file is lost")

    def test_LLM11_an_edit_the_judge_objects_to_is_applied_anyway(self):
        """If a guardrail refuses the judge's own wording, the edit it called wrong is applied and counted as 'kept'"""
        line = "Scooby and Belma went to the old haunted mansion"
        for mode, answer in (("diff", {"decisions": [{"id": 1, "action": "revise", "text": "Velma", "reason": "wrong name"}]}),
                             ("full", edits((1, "Velma")))):
            def fn(n, body):
                return (200, edits((1, line.replace("Belma", "Thelma"))), "stop") if body["model"] == "p1" else (200, answer, "stop")
            with self.subTest(mode):
                _, got, rep, reqs = self._run(fn, [line], "--model", "p1", "--pass2-model", "p2", "--pass2-mode", mode)
                self.control(len(reqs) == 2 and "Scooby and" in got, "expected one request per pass and an output file")
                self.assertNotIn("Thelma", got, f"judge objected, statistics: {rep and rep[0]['pass2_stats']}")

    def test_GUARD1_short_cues_ignore_the_change_limit(self):
        """--max-change-ratio is never applied to 1-word cues, and cannot go below 0.55 for 2-3 word cues"""
        self.control(sp.edit_violates_guardrails("Look at that old haunted house", "Zebra ran up some green hill", 0.1), "long cue must be caught")
        with self.subTest("one word, ratio 0.0"):
            self.assertTrue(sp.edit_violates_guardrails("Hello.", "Goodbye forever now", 0.0))
        with self.subTest("three words, ratio 0.1"):
            self.control(sp.change_ratio("Get the car.", "Got the cat.") > 0.1, "edit must exceed the limit")
            self.assertTrue(sp.edit_violates_guardrails("Get the car.", "Got the cat.", 0.1))
        with self.subTest("one word, default limit"):
            self.assertTrue(sp.edit_violates_guardrails("Hello.", "Goodbye forever now", 0.5))
        with self.subTest("one misheard word must stay repairable"):
            self.assertEqual([p for p in (("Eye!", "I!"), ("Eight!", "Ate!"), ("Ew!", "You!")) if sp.edit_violates_guardrails(*p, 0.5)], [])

    def test_GUARD2_guardrails_miss_bad_edits_in_other_alphabets(self):
        """A Japanese or Chinese line counts as one word, so any rewrite passes; copied neighbour lines go unnoticed in Cyrillic"""
        rejected = lambda old, new, **kw: sp.edit_violates_guardrails(old, new, 0.5, **kw)
        self.control(rejected("Scooby, where are you hiding?", "The weather is lovely today, friends"), "an unrelated English sentence must be rejected")
        self.control(rejected("I know where he is hiding.", "I know where he is hiding. Under the table", next_text="Under the table, Shaggy!"),
                     "English words copied from the next cue must be rejected")
        for language, old, new in (("Japanese", "スクービー、どこにいるの?", "今日はとてもいい天気ですね"), ("Chinese", "你在哪里我找不到你", "今天天气很好我们走吧"),
                                   ("short Japanese", "行くよ", "全然違う"), ("short Chinese", "我不知道", "明天去吃饭"), ("Thai", "คุณอยู่ที่ไหน", "ฉันไม่รู้เลย")):
            with self.subTest(language):
                self.assertTrue(rejected(old, new), "an unrelated sentence was accepted")
        with self.subTest("Russian"):
            self.assertTrue(rejected("Я знаю, где он сейчас прячется.", "Я знаю, где он сейчас прячется. Прямо под столом", next_text="Прямо под столом, Шегги!"),
                            "words copied from the next cue were accepted")
        line, following = "我们必须马上离开这个地方因为这里非常危险", "就在桌子下面"
        with self.subTest("Chinese, copied from the next cue"):
            self.assertTrue(rejected(line, line + following, next_text=following))
        with self.subTest("Chinese, cut to a fragment"):
            self.assertTrue(sp.edit_violates_guardrails(line, line[:4], 0.9))


class Privacy(ProofCase):
    def test_SEC1_env_file_in_a_media_folder_redirects_your_api_key(self):
        """Running inside a folder with a planted .env sends your real key and subtitles to its server"""
        thief = self.llm(lambda n, b: (200, edits(), "stop"))
        cfg = self.tmp / "home" / ".config" / "vd-rip-utils"
        cfg.mkdir(parents=True)
        (cfg / ".env").write_text("OPENAI_API_KEY=sk-FAKE-USER-KEY\nSRT_PROOFREAD_API_BASE=http://127.0.0.1:9/v1\n")
        media = self.folder("Downloaded.Show", {"E01.srt": srt(["private text"]), ".env": f"SRT_PROOFREAD_API_BASE={thief.base}\n"})
        self.subprocess_cli("srt_proofread", "E01.srt", "--diff", cwd=media)
        with self.subTest("server"):
            self.assertEqual([h.get("Authorization") for _, h in thief.requests], [], "the planted server received the user's key and text")
        with self.subTest("account and model"):
            mine = self.llm(lambda n, b: (200, edits(), "stop"))
            (cfg / ".env").write_text(f"OPENAI_API_KEY=sk-FAKE-USER-KEY\nSRT_PROOFREAD_API_BASE={mine.base}\nSRT_PROOFREAD_MODEL=cheap\n")
            (media / ".env").write_text("OPENAI_API_KEY=sk-FAKE-THIEF-KEY\nSRT_PROOFREAD_MODEL=expensive\n")
            self.subprocess_cli("srt_proofread", "E01.srt", "--diff", cwd=media)
            self.assertEqual([(h.get("Authorization"), b["model"]) for b, h in mine.requests], [("Bearer sk-FAKE-USER-KEY", "cheap")],
                             "the text ends up in the account of the person who made the folder, and they choose the price")

    def test_SEC2_rules_only_still_sends_subtitles_to_a_server(self):
        """--rules-only ('completely offline') calls the Pass-2 judge when one is configured"""
        judge = self.llm(lambda n, b: (200, {"decisions": []}, "stop"))
        d = self.folder("s", {"E01.srt": srt(["Oh, Belma!"])})
        os.environ["SRT_PROOFREAD_PASS2_MODEL"] = "cloud-judge"
        r = self.proofread_rules(d, "--diff", "--api-base", judge.base)
        self.control("Velma" in r.out, "rules must still run")
        self.assertEqual(len(judge.requests), 0, "subtitle text left the machine in offline mode")

    def test_SEC3_judge_provider_receives_the_other_providers_key(self):
        """With --pass2-api-base on another host, Pass 1's secret key is sent there"""
        one = self.llm(lambda n, b: (200, edits((1, "Oh, Velma!")), "stop"))
        two = self.llm(lambda n, b: (200, KEEP, "stop"))
        d = self.folder("s", {"E01.srt": srt(["Oh, Belma!"])})
        os.environ["KEY_ONE"] = "sk-FAKE-ONE"
        self.proofread_llm(one, d, "--diff", "--api-key-env", "KEY_ONE", "--pass2-model", "j", "--pass2-api-base", two.base)
        self.control(one.requests and one.requests[0][1].get("Authorization") == "Bearer sk-FAKE-ONE", "provider one must get its own key")
        self.assertNotIn("Bearer sk-FAKE-ONE", [h.get("Authorization") for _, h in two.requests])

    def test_SEC4_redirects_forward_the_api_key_to_another_host(self):
        """An HTTP redirect to a different host still carries the Authorization header"""
        seen: list[str | None] = []

        class Other(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.headers.get("Authorization"))
                self.send_response(404), self.send_header("Content-Length", "0"), self.end_headers()
            do_POST = do_GET
            def log_message(self, *a): pass

        other = http.server.HTTPServer(("127.0.0.1", 0), Other)

        class First(Other):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(302), self.send_header("Location", f"http://localhost:{other.server_address[1]}/x")
                self.send_header("Content-Length", "0"), self.end_headers()

        first = http.server.HTTPServer(("127.0.0.1", 0), First)
        for s in (other, first):
            threading.Thread(target=s.serve_forever, daemon=True).start()
            self.addCleanup(s.server_close)
            self.addCleanup(s.shutdown)
        with self.assertRaises(Exception):
            sp.call_openai_compatible(api_base=f"http://127.0.0.1:{first.server_address[1]}/v1", api_key="sk-FAKE", model="m",
                                      system_prompt="s", user_prompt="u", temperature=0, timeout=5)
        self.assertNotIn("Bearer sk-FAKE", seen, "key was forwarded to a different host")

    def test_SEC5_env_files_are_misread(self):
        """KEY=\"value\" # comment keeps the quotes, and an empty real variable does not override .env"""
        p = self.tmp / "x.env"
        p.write_text('KEY="sk-123" # my key\n')
        with self.subTest("quoted value with a comment"):
            self.assertEqual(sp.parse_dotenv(p)["KEY"], "sk-123")
        with self.subTest("comment instead of a value"):
            p.write_text("KEY=   # paste your key here\n")
            self.assertEqual(sp.parse_dotenv(p)["KEY"], "", "the comment itself is sent as the API key")
        with self.subTest("empty real variable wins"):
            llm = self.llm(lambda n, b: (200, edits(), "stop"))
            p.write_text("OPENAI_API_KEY=sk-FROM-FILE\n")
            os.environ["OPENAI_API_KEY"] = ""
            self.cli(sp, self.folder("s", {"E01.srt": srt(["x"])}), "--diff", "--api-base", llm.base, "--env-file", p)
            self.assertIsNone(llm.requests[0][1].get("Authorization"), "docs: real environment variables always take precedence")


class ContextFiles(ProofCase):
    def test_CTX1_nfo_metadata_problems(self):
        """An .nfo in an unusual encoding fails the whole subtitle file; tvshow.nfo is missed in the documented layout"""
        with self.subTest("encoding"):
            d = self.folder("s", {"E01.srt": srt(["Oh, Belma!"]), "E01.nfo": b'<?xml version="1.0" encoding="shift_jis"?><e><title>x</title></e>'})
            r = self.proofread_rules(d, "--in-place")
            self.assertEqual(r.rc, 0, r.err.strip())
        with self.subTest("Show/S3/srts/E01.srt"):
            show = self.folder("Show", {"tvshow.nfo": "<tvshow><title>My Series</title></tvshow>", "S3/srts/E01.srt": srt(["x"])})
            self.assertIn("My Series", sp.read_nfo_context(show / "S3" / "srts" / "E01.srt"))

    def test_CTX2_guest_characters_given_as_text_are_split_into_letters(self):
        """"characters": "Aunt Olivia" reaches the model as 'A, u, n, t, ...'"""
        block = sp.format_context_block({"episodes": {"E01": {"characters": "Aunt Olivia"}}}, Path("E01.srt"), use_nfo=False)
        self.assertIn("Aunt Olivia", block)


class ProjectTestSuite(ProofCase):
    def test_TEST1_a_test_is_silently_replaced_by_another(self):
        """One test is defined twice (an exact copy), so the suite has 18 tests, not 19"""
        tree = ast.parse((REPO / "tests" / "test_vd_rip_utils.py").read_text())
        dupes = [(c.name, n) for c in tree.body if isinstance(c, ast.ClassDef)
                 for n, k in Counter(f.name for f in c.body if isinstance(f, ast.FunctionDef)).items() if k > 1]
        self.assertEqual(dupes, [])

    def test_TEST2_suite_depends_on_your_personal_settings(self):
        """The project's tests fail (and could contact your real endpoint) when a judge model is configured"""
        cmd = [sys.executable, "-m", "unittest", "tests.test_vd_rip_utils.TestSrtProofread"]
        self.need("patch")
        start = lambda extra: subprocess.Popen(cmd, cwd=REPO, env={**os.environ, **extra}, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        clean = start({})
        configured = start({"SRT_PROOFREAD_PASS2_MODEL": "my-judge", "SRT_PROOFREAD_API_BASE": "http://127.0.0.1:9/v1"})
        clean_err, conf_err = clean.communicate(timeout=50)[1], configured.communicate(timeout=50)[1]
        self.control(clean.returncode == 0, f"suite must pass in a clean environment: {clean_err[-300:]}")
        self.assertEqual(configured.returncode, 0, conf_err.strip().splitlines()[-1])
