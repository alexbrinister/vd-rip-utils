import http.server
import io
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from vd_rip_utils import common, diff2patch, makesub, muxsub, srt_proofread

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_RULES = REPO_ROOT / "examples" / "scooby_doo_rules.json"
EXAMPLE_CONTEXT = REPO_ROOT / "examples" / "scooby_doo_context.json"


class _MockOpenAIHandler(http.server.BaseHTTPRequestHandler):
    response_edits = []
    response_decisions = None
    response_by_model = {}
    last_auth_header = None
    last_requests = []
    reject_temperature = False
    reject_json_schema = False
    reject_reasoning_effort = False
    return_null_content = False
    request_count = 0

    def do_POST(self):
        _MockOpenAIHandler.last_auth_header = self.headers.get("Authorization")
        _MockOpenAIHandler.request_count += 1
        length = int(self.headers.get("Content-Length", "0"))
        req_body = json.loads(self.rfile.read(length).decode("utf-8"))
        _MockOpenAIHandler.last_requests.append(req_body)
        if self.reject_temperature and "temperature" in req_body:
            err = {
                "error": {
                    "message": "Unsupported value: 'temperature' does not support 0.0 with this model.",
                    "param": "temperature",
                }
            }
            body = json.dumps(err).encode("utf-8")
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.reject_reasoning_effort and "reasoning_effort" in req_body:
            err = {
                "error": {
                    "message": "Unsupported parameter: 'reasoning_effort' is not supported by this model.",
                    "param": "reasoning_effort",
                }
            }
            body = json.dumps(err).encode("utf-8")
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.reject_json_schema and (req_body.get("response_format") or {}).get("type") == "json_schema":
            err = {"error": {"message": "json_schema not supported", "param": "response_format"}}
            body = json.dumps(err).encode("utf-8")
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        model_name = req_body.get("model", "")
        if model_name in self.response_by_model:
            content_obj = self.response_by_model[model_name]
        elif self.response_decisions is not None:
            content_obj = {"decisions": self.response_decisions}
        else:
            content_obj = {"edits": self.response_edits}
        payload = {
            "id": "chatcmpl-test",
            "object": "chat.completion",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": None if self.return_null_content else json.dumps(content_obj),
                    },
                    "finish_reason": "length" if self.return_null_content else "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 25,
                "total_tokens": 125,
                "completion_tokens_details": {"reasoning_tokens": 10},
            },
        }
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


class TestCommonAndRules(unittest.TestCase):
    def test_srt_roundtrip_and_multiline(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sample.srt"
            cues = [
                common.SrtCue(1, 1.25, 3.5, "Line one\nLine two"),
                common.SrtCue(2, 65.0, 68.123, "Second cue"),
            ]
            common.write_srt(cues, p)
            parsed = common.parse_srt(p)
            self.assertEqual(len(parsed), 2)
            self.assertEqual(parsed[0].text, "Line one\nLine two")
            self.assertAlmostEqual(parsed[1].end_sec, 68.123, places=3)

    def test_scooby_rules_including_belma(self):
        rules = common.load_replacement_rules(EXAMPLE_RULES)
        self.assertEqual(common.apply_replacement_rules("Belma! Look out!", 120.0, rules), "Velma! Look out!")
        self.assertEqual(common.apply_replacement_rules("Frank! Velma!", 120.0, rules), "Fred! Velma!")
        self.assertEqual(common.apply_replacement_rules("Frank Fox escaped.", 120.0, rules), "Frank Fox escaped.")
        self.assertEqual(common.apply_replacement_rules("A little shaggy.", 120.0, rules), "A little shaggy.")
        self.assertEqual(common.apply_replacement_rules("Thanks, shaggy!", 120.0, rules), "Thanks, Shaggy!")
        self.assertEqual(
            common.apply_replacement_rules("Shaggy Dizzy doing what he does the most.", 25.0, rules),
            "Shaggy's busy doing what he does the most.",
        )
        # Theme rule does not fire past 62s
        self.assertEqual(
            common.apply_replacement_rules("Shaggy Dizzy doing what he does the most.", 150.0, rules),
            "Shaggy Dizzy doing what he does the most.",
        )

    def test_discovery_skips_backups(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "E01.mkv").write_bytes(b"")
            (root / "E01_no-srt.mkv").write_bytes(b"")
            (root / "E01.remux.tmp.mkv").write_bytes(b"")
            (root / "E01.srt").write_text("", encoding="utf-8")
            (root / "E01.orig.srt").write_text("", encoding="utf-8")

            vids = common.discover_videos([str(root)], recursive=False, backup_suffix="_no-srt")
            self.assertEqual([r.name for _, r in vids], ["E01.mkv"])
            srts = common.discover_srts([str(root)], recursive=False, backup_suffix=".orig")
            self.assertEqual([r.name for _, r in srts], ["E01.srt"])


class TestMakesub(unittest.TestCase):
    def test_infer_dtw_preset(self):
        self.assertEqual(makesub.infer_dtw_preset(Path("ggml-large-v3-turbo-q5_0.bin")), "large.v3.turbo")
        self.assertEqual(makesub.infer_dtw_preset(Path("ggml-medium.en-q5_0.bin")), "medium.en")
        self.assertIsNone(makesub.infer_dtw_preset(Path("custom.bin")))

    def test_dtw_json_to_srt(self):
        dtw_data = {
            "transcription": [
                {
                    "offsets": {"from": 0, "to": 29980},
                    "text": "The End",
                    "tokens": [{"text": "The", "t_dtw": 100}],
                },
                {
                    "offsets": {"from": 120000, "to": 129400},
                    "text": "Hey, taxi!",
                    "tokens": [{"text": "Hey", "t_dtw": 12800}],
                },
                {
                    "offsets": {"from": 233340, "to": 243820},
                    "text": "Scooby-Doo, where are you?",
                    "tokens": [{"text": "Scooby", "t_dtw": 26200}],
                },
                {
                    "offsets": {"from": 257800, "to": 262840},
                    "text": "Scooby-Doo, where are you?",
                    "tokens": [{"text": "Scooby", "t_dtw": 26180}],
                },
                {
                    "offsets": {"from": 1345000, "to": 1347000},
                    "text": "Thank you.",
                    "tokens": [{"text": "Thank", "t_dtw": 134550}],
                },
            ]
        }
        with tempfile.TemporaryDirectory() as td:
            out_srt = Path(td) / "out.srt"
            stats = makesub.dtw_json_to_srt(dtw_data, 1350.0, out_srt)
            self.assertEqual(stats.output_cues, 2)
            self.assertEqual(stats.dropped, 3)
            self.assertEqual(stats.dtw_aligned, 2)
            txt = out_srt.read_text(encoding="utf-8")
            self.assertIn("00:02:07,700 --> 00:02:09,400\nHey, taxi!", txt)
            self.assertIn("00:04:21,500 --> 00:04:22,840\nScooby-Doo, where are you?", txt)


class TestSrtProofread(unittest.TestCase):
    def test_guardrails_catch_truncation_and_line_shifts(self):
        # Legitimate phonetic/proper-noun fixes MUST pass
        self.assertFalse(srt_proofread.edit_violates_guardrails("Oh, Belma, look!", "Oh, Velma, look!", 0.50))
        self.assertFalse(
            srt_proofread.edit_violates_guardrails(
                "Why would the warlock Emphilos show up now?",
                "Why would the warlock Anthos show up now?",
                0.50,
            )
        )
        self.assertFalse(srt_proofread.edit_violates_guardrails("Cal! Hey, taxi!", "Cab! Hey, taxi!", 0.50))

        # Fragment truncation MUST be rejected
        self.assertTrue(
            srt_proofread.edit_violates_guardrails(
                "Why would the warlock Emphilos show up now?",
                "the warlock Anthos",
                0.50,
            )
        )
        # Short-cue adjacent-line expansion MUST be rejected
        self.assertTrue(
            srt_proofread.edit_violates_guardrails(
                "Buggy?",
                "You mean something buggy, don't you, Mr. Keeble?",
                0.50,
            )
        )
        self.assertTrue(
            srt_proofread.edit_violates_guardrails(
                "It called my name.",
                "Oh, Scoob, you're not gonna let a little old owl frighten you, are you?",
                0.50,
            )
        )
        # Unrelated short-cue swap MUST be rejected
        self.assertTrue(
            srt_proofread.edit_violates_guardrails("You found us.", "The professor and Chief Manuk.", 0.50)
        )
        self.assertTrue(
            srt_proofread.edit_violates_guardrails("Time, Elmo.", "I'll get it, Scooby.", 0.50)
        )
        # Adjacent-cue prefix/suffix copy MUST be rejected
        self.assertTrue(
            srt_proofread.edit_violates_guardrails(
                "Cutler was storing extra scuba tanks in the graveyard of the ship.",
                "That night on the beach, Cutler was storing extra scuba tanks in the graveyard of the ships.",
                0.50,
                prev_text="That night on the beach,",
            )
        )
        self.assertTrue(
            srt_proofread.edit_violates_guardrails(
                "not only was Anka the most feared ruler of ancient Egypt,",
                "Here, according to the professor's research, not only was Ankha the most feared ruler of ancient Egypt,",
                0.50,
                prev_text="Here, according to the professor's research,",
            )
        )
        # Contiguous leading/trailing edge word drops (>=3 words) MUST be rejected
        self.assertTrue(
            srt_proofread.edit_violates_guardrails(
                "this mystery but how simple and with just a few things that pseudo armor and crossbow",
                "Simple. And with just a few things: that suit of armor and crossbow,",
                0.50,
            )
        )
        self.assertTrue(
            srt_proofread.edit_violates_guardrails(
                "and all wet you were in a trance we had to wake you up where's freddy freddy we were in the",
                "and all wet you were in a trance we had to wake you up where's Freddy",
                0.50,
            )
        )
        # Legitimate phonetic replacement on a long cue with context still passes
        self.assertFalse(
            srt_proofread.edit_violates_guardrails(
                "this mystery but how simple and with just a few things that pseudo armor and crossbow",
                "this mystery but how simple and with just a few things that suit of armor and crossbow",
                0.50,
                prev_text="well if we're ever going to solve",
                next_text="That cannonball in Old Spring",
            )
        )

    def test_dotenv_parsing_and_auth_header(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env_path = root / "test.env"
            env_path.write_text(
                "# Comment line\n"
                "export TEST_API_KEY='sk-from-dotenv' \n"
                'SRT_PROOFREAD_MODEL="gpt-test" \n'
                "UNQUOTED_VAL=hello_world # trailing comment\n",
                encoding="utf-8",
            )
            parsed = srt_proofread.parse_dotenv(env_path)
            self.assertEqual(parsed["TEST_API_KEY"], "sk-from-dotenv")
            self.assertEqual(parsed["SRT_PROOFREAD_MODEL"], "gpt-test")
            self.assertEqual(parsed["UNQUOTED_VAL"], "hello_world")

            # Verify --env-file sends Bearer token to OpenAI-compatible endpoint
            _MockOpenAIHandler.response_edits = []
            _MockOpenAIHandler.last_auth_header = None
            server = http.server.HTTPServer(("127.0.0.1", 0), _MockOpenAIHandler)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                srt = root / "E01.srt"
                srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello.\n\n", encoding="utf-8")
                rc = srt_proofread.main(
                    [
                        str(srt),
                        "--diff",
                        "--env-file",
                        str(env_path),
                        "--api-key-env",
                        "TEST_API_KEY",
                        "--api-base",
                        f"http://127.0.0.1:{port}/v1",
                    ]
                )
                self.assertEqual(rc, 0)
                self.assertEqual(_MockOpenAIHandler.last_auth_header, "Bearer sk-from-dotenv")
            finally:
                server.shutdown()
                server.server_close()

    def test_nfo_and_context_loading(self):
        ctx = srt_proofread.load_context_data(EXAMPLE_CONTEXT, None)
        with tempfile.TemporaryDirectory() as td:
            srt = Path(td) / "E09.srt"
            srt.write_text("1\n00:00:01,000 --> 00:00:03,000\nHi\n\n", encoding="utf-8")
            nfo = Path(td) / "E09.nfo"
            nfo.write_text(
                "<episodedetails><title>Feline Mystery</title><plot>Cat creature in NYC.</plot>"
                "<actor><name>Don Messick</name></actor></episodedetails>",
                encoding="utf-8",
            )
            block = srt_proofread.format_context_block(ctx, srt, use_nfo=True)
            self.assertIn("Scooby-Doo", block)
            self.assertIn("Aunt Olivia", block)
            self.assertIn("Feline Mystery", block)
            self.assertIn("Don Messick", block)

    def test_mock_llm_sparse_patch_and_guardrails(self):
        # Set up mock edits: 1 valid phonetic fix, 1 invalid out-of-range ID, 1 oversized rewrite (rejected)
        _MockOpenAIHandler.response_edits = [
            {"id": 1, "text": "Cab! Hey, taxi!", "reason": "Cal -> Cab"},
            {"id": 2, "text": "Completely unrelated hallucinated rewrite of every single word here!", "reason": "bad"},
            {"id": 999, "text": "Out of range", "reason": "bad id"},
        ]
        server = http.server.HTTPServer(("127.0.0.1", 0), _MockOpenAIHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                srt = root / "E09.srt"
                srt.write_text(
                    "1\n00:02:07,700 --> 00:02:09,420\nCal! Hey, taxi!\n\n"
                    "2\n00:02:15,400 --> 00:02:17,040\nIt's no use, guys, we can't get a cab.\n\n"
                    "3\n00:03:00,000 --> 00:03:02,000\nBelma, look!\n\n",
                    encoding="utf-8",
                )
                report = root / "report.json"
                rc = srt_proofread.main(
                    [
                        str(srt),
                        "--in-place",
                        "--replacements",
                        str(EXAMPLE_RULES),
                        "--context",
                        str(EXAMPLE_CONTEXT),
                        "--api-base",
                        f"http://127.0.0.1:{port}/v1",
                        "--model",
                        "mock-model",
                        "--report",
                        str(report),
                    ]
                )
                self.assertEqual(rc, 0)
                self.assertTrue((root / "E09.orig.srt").exists())
                cues = common.parse_srt(srt)
                self.assertEqual(len(cues), 3)
                # Timestamps immutable!
                self.assertEqual(common.fmt_srt_ts(cues[0].start_sec), "00:02:07,700")
                self.assertEqual(common.fmt_srt_ts(cues[0].end_sec), "00:02:09,420")
                # Valid LLM edit applied
                self.assertEqual(cues[0].text, "Cab! Hey, taxi!")
                # Oversized rewrite rejected by guardrail
                self.assertEqual(cues[1].text, "It's no use, guys, we can't get a cab.")
                # Deterministic Pass 1 rule fixed Belma -> Velma
                self.assertEqual(cues[2].text, "Velma, look!")
                rep_data = json.loads(report.read_text(encoding="utf-8"))
                self.assertEqual(rep_data[0]["rejected"], 2)
                self.assertEqual(rep_data[0]["usage"]["total_tokens"], 125)
                self.assertEqual(rep_data[0]["usage"]["reasoning_tokens"], 10)
        finally:
            server.shutdown()
            server.server_close()

    def test_temperature_fallback_retry_and_sticky_state(self):
        _MockOpenAIHandler.response_edits = [
            {"id": 1, "text": "Oh, Velma, look!", "reason": "Belma -> Velma"},
        ]
        _MockOpenAIHandler.reject_temperature = True
        _MockOpenAIHandler.reject_json_schema = True
        _MockOpenAIHandler.request_count = 0
        server = http.server.HTTPServer(("127.0.0.1", 0), _MockOpenAIHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                srt = root / "E01.srt"
                srt.write_text(
                    "1\n00:00:01,000 --> 00:00:02,000\nOh, Belma, look!\n\n"
                    "2\n00:00:03,000 --> 00:00:04,000\nSecond chunk cue.\n\n",
                    encoding="utf-8",
                )
                rc = srt_proofread.main(
                    [
                        str(srt),
                        "--diff",
                        "--chunk-size",
                        "1",
                        "--api-base",
                        f"http://127.0.0.1:{port}/v1",
                        "--model",
                        "reasoning-model",
                    ]
                )
                self.assertEqual(rc, 0)
                # Chunk 1 fails on temperature -> retries -> fails on json_schema -> succeeds on json_object (3 reqs);
                # Chunk 2 remembers both sticky flags (1 req) => 4 total requests.
                self.assertEqual(_MockOpenAIHandler.request_count, 4)
        finally:
            _MockOpenAIHandler.reject_temperature = False
            _MockOpenAIHandler.reject_json_schema = False
            server.shutdown()
            server.server_close()

    def test_extract_json_salvages_truncated_response(self):
        truncated = (
            '{"edits":['
            '{"id":10,"text":"Oh, Velma!","reason":"Belma -> Velma"},'
            '{"id":268,"text":"Scooby-Dooby-Doo, where are you? Pretending you got a'
        )
        obj = srt_proofread.extract_json_object(truncated)
        self.assertEqual(len(obj["edits"]), 1)
        self.assertEqual(obj["edits"][0]["id"], 10)
        self.assertEqual(obj["edits"][0]["text"], "Oh, Velma!")

        truncated_dec = (
            '{"decisions":['
            '{"id":10,"action":"keep","text":"","reason":"valid fix"},'
            '{"id":20,"action":"revise","text":"Cut off mid'
        )
        obj_dec = srt_proofread.extract_json_object(truncated_dec, salvage_key="decisions")
        self.assertEqual(len(obj_dec["decisions"]), 1)
        self.assertEqual(obj_dec["decisions"][0]["action"], "keep")

    def test_recitation_truncation_locks_offending_cue_and_retries(self):
        cues = [
            common.SrtCue(1, 0.0, 2.0, "Intro line."),
            common.SrtCue(2, 2.0, 20.0, "Long copyrighted song lyric cue that triggers recitation filter."),
            common.SrtCue(3, 21.0, 23.0, "Oh, Belma, look!"),
        ]
        seen_prompts: list[str] = []

        def fake_call(**kwargs):
            seen_prompts.append(kwargs["user_prompt"])
            if len(seen_prompts) == 1:
                raise ValueError(
                    'Model did not return a valid JSON object: \'{"edits":[{"id":2,"text":"Long copyrighted song'
                )
            return {"edits": [{"id": 3, "text": "Oh, Velma, look!", "reason": "Belma -> Velma"}]}

        orig_call = srt_proofread.call_openai_compatible
        srt_proofread.call_openai_compatible = fake_call
        try:
            edits, rej = srt_proofread.proofread_cues_with_llm(
                cues,
                context_block="",
                api_base="http://127.0.0.1:1/v1",
                api_key=None,
                model="test",
                chunk_size=100,
                overlap=5,
                temperature=0.0,
                timeout=30.0,
                max_change_ratio=0.45,
            )
        finally:
            srt_proofread.call_openai_compatible = orig_call

        self.assertEqual(len(seen_prompts), 2)
        self.assertIn("[2] (LOCKED - DO NOT EDIT)", seen_prompts[1])
        self.assertEqual(rej, 0)
        self.assertEqual(len(edits), 1)
        self.assertEqual(edits[0].cue_id, 3)
        self.assertEqual(edits[0].new_text, "Oh, Velma, look!")

        # Also test partial salvage + continuation (e.g., cue #1 salvaged, truncated on cue #2, continues at #3)
        seen_prompts.clear()

        def fake_partial_call(**kwargs):
            seen_prompts.append(kwargs["user_prompt"])
            if len(seen_prompts) == 1:
                return srt_proofread.extract_json_object(
                    '{"edits":[{"id":1,"text":"Intro line!","reason":"punct"},{"id":2,"text":"Long copyrighted'
                )
            return {"edits": [{"id": 3, "text": "Oh, Velma, look!", "reason": "Belma -> Velma"}]}

        srt_proofread.call_openai_compatible = fake_partial_call
        try:
            edits2, rej2 = srt_proofread.proofread_cues_with_llm(
                cues,
                context_block="",
                api_base="http://127.0.0.1:1/v1",
                api_key=None,
                model="test",
                chunk_size=100,
                overlap=5,
                temperature=0.0,
                timeout=30.0,
                max_change_ratio=0.45,
            )
        finally:
            srt_proofread.call_openai_compatible = orig_call

        self.assertEqual(len(seen_prompts), 2)
        self.assertEqual(rej2, 0)
        self.assertEqual([e.cue_id for e in edits2], [1, 3])

    def test_reasoning_effort_payload_and_fallback(self):
        _MockOpenAIHandler.response_edits = [{"id": 1, "text": "Oh, Velma!", "reason": "Belma -> Velma"}]
        _MockOpenAIHandler.response_by_model = {}
        _MockOpenAIHandler.response_decisions = None
        _MockOpenAIHandler.last_requests = []
        _MockOpenAIHandler.reject_reasoning_effort = True
        _MockOpenAIHandler.request_count = 0
        server = http.server.HTTPServer(("127.0.0.1", 0), _MockOpenAIHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                srt = Path(td) / "E01.srt"
                srt.write_text(
                    "1\n00:00:01,000 --> 00:00:02,000\nOh, Belma!\n\n"
                    "2\n00:00:03,000 --> 00:00:04,000\nSecond cue.\n\n",
                    encoding="utf-8",
                )
                rc = srt_proofread.main(
                    [
                        str(srt),
                        "--diff",
                        "--chunk-size",
                        "1",
                        "--api-base",
                        f"http://127.0.0.1:{port}/v1",
                        "--model",
                        "no-reasoning-model",
                        "--reasoning-effort",
                        "high",
                    ]
                )
                self.assertEqual(rc, 0)
                # Req 1 sends reasoning_effort="high" -> 400 -> Req 2 omits it -> Req 3 (chunk 2) omits it sticky
                self.assertEqual(_MockOpenAIHandler.last_requests[0].get("reasoning_effort"), "high")
                self.assertNotIn("reasoning_effort", _MockOpenAIHandler.last_requests[1])
                self.assertNotIn("reasoning_effort", _MockOpenAIHandler.last_requests[2])
                self.assertEqual(_MockOpenAIHandler.request_count, 3)
        finally:
            _MockOpenAIHandler.reject_reasoning_effort = False
            server.shutdown()
            server.server_close()

    def test_pass2_diff_and_from_report(self):
        _MockOpenAIHandler.response_by_model = {
            "pass1-fast": {
                "edits": [
                    {"id": 1, "text": "Oh, Velma, look!", "reason": "Belma -> Velma"},
                    {"id": 2, "text": "Nephew Normal.", "reason": "false proper noun edit"},
                    {"id": 3, "text": "Million dollars but you spend tonight.", "reason": "Roe Biden -> but"},
                ]
            },
            "pass2-judge": {
                "decisions": [
                    {"id": 1, "action": "keep", "text": "", "reason": "correct character fix"},
                    {"id": 2, "action": "revert", "text": "", "reason": "Norval is the character's actual name"},
                    {
                        "id": 3,
                        "action": "revise",
                        "text": "Million dollars provided you spend tonight.",
                        "reason": "Roe Biden is a phonetic mishearing of provided",
                    },
                ]
            },
        }
        _MockOpenAIHandler.last_requests = []
        _MockOpenAIHandler.request_count = 0
        server = http.server.HTTPServer(("127.0.0.1", 0), _MockOpenAIHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                srt = root / "E16.srt"
                srt.write_text(
                    "1\n00:00:01,000 --> 00:00:02,000\nOh, Belma, look!\n\n"
                    "2\n00:00:03,000 --> 00:00:04,000\nNephew Norval.\n\n"
                    "3\n00:00:05,000 --> 00:00:08,000\nMillion dollars Roe Biden you spend tonight.\n\n",
                    encoding="utf-8",
                )
                out_dir = root / "out"
                report_p12 = root / "p12_report.json"
                rc = srt_proofread.main(
                    [
                        str(srt),
                        "-o",
                        str(out_dir),
                        "--api-base",
                        f"http://127.0.0.1:{port}/v1",
                        "--model",
                        "pass1-fast",
                        "--reasoning-effort",
                        "medium",
                        "--pass2-model",
                        "pass2-judge",
                        "--pass2-mode",
                        "diff",
                        "--pass2-reasoning-effort",
                        "xhigh",
                        "--report",
                        str(report_p12),
                    ]
                )
                self.assertEqual(rc, 0)
                out_cues = common.parse_srt(out_dir / "E16.srt")
                self.assertEqual(out_cues[0].text, "Oh, Velma, look!")
                self.assertEqual(out_cues[1].text, "Nephew Norval.")  # Reverted!
                self.assertEqual(out_cues[2].text, "Million dollars provided you spend tonight.")  # Revised!

                rep = json.loads(report_p12.read_text(encoding="utf-8"))[0]
                self.assertEqual(rep["reasoning_effort"], "medium")
                self.assertEqual(rep["pass2_model"], "pass2-judge")
                self.assertEqual(rep["pass2_reasoning_effort"], "xhigh")
                self.assertEqual(rep["pass2_stats"], {"kept": 1, "reverted": 1, "revised": 1, "rejected": 0})
                self.assertEqual(len(rep["pass1_edits"]), 3)
                self.assertEqual(len(rep["edits"]), 2)
                self.assertEqual(rep["pass2_usage"]["total_tokens"], 125)
                self.assertEqual(_MockOpenAIHandler.last_requests[1].get("reasoning_effort"), "xhigh")

                # Now test --from-report: save a Pass-1-only report and run Pass 2 alone (1 request only!)
                p1_only_report = root / "p1_only.json"
                p1_only_report.write_text(
                    json.dumps([{"file": str(srt), "edits": rep["pass1_edits"]}]),
                    encoding="utf-8",
                )
                _MockOpenAIHandler.request_count = 0
                out_dir2 = root / "out_from_report"
                rc2 = srt_proofread.main(
                    [
                        str(srt),
                        "-o",
                        str(out_dir2),
                        "--from-report",
                        str(p1_only_report),
                        "--api-base",
                        f"http://127.0.0.1:{port}/v1",
                        "--pass2-model",
                        "pass2-judge",
                        "--pass2-mode",
                        "diff",
                    ]
                )
                self.assertEqual(rc2, 0)
                self.assertEqual(_MockOpenAIHandler.request_count, 1)
                self.assertEqual(
                    (out_dir / "E16.srt").read_text(encoding="utf-8"),
                    (out_dir2 / "E16.srt").read_text(encoding="utf-8"),
                )
        finally:
            _MockOpenAIHandler.response_by_model = {}
            server.shutdown()
            server.server_close()

    def test_empty_null_content_reports_finish_reason(self):
        _MockOpenAIHandler.return_null_content = True
        server = http.server.HTTPServer(("127.0.0.1", 0), _MockOpenAIHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with self.assertRaises(RuntimeError) as ctx:
                srt_proofread.call_openai_compatible(
                    api_base=f"http://127.0.0.1:{port}/v1",
                    api_key=None,
                    model="deep-thinker",
                    system_prompt="sys",
                    user_prompt="usr",
                    temperature=0.0,
                    timeout=10.0,
                )
            self.assertIn("finish_reason='length'", str(ctx.exception))
        finally:
            _MockOpenAIHandler.return_null_content = False
            server.shutdown()
            server.server_close()

    def test_pass2_full_mode_reverts_and_adds(self):
        _MockOpenAIHandler.response_by_model = {
            "pass1-fast": {
                "edits": [
                    {"id": 1, "text": "Oh, Velma, look!", "reason": "Belma -> Velma"},
                    {"id": 2, "text": "Nephew Normal.", "reason": "false edit"},
                ]
            },
            "pass2-full": {
                "edits": [
                    {"id": 2, "text": "Nephew Norval.", "reason": "revert false edit"},
                    {"id": 3, "text": "Get out of here, bats!", "reason": "missed ASR fix"},
                ]
            },
        }
        server = http.server.HTTPServer(("127.0.0.1", 0), _MockOpenAIHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                srt = root / "E05.srt"
                srt.write_text(
                    "1\n00:00:01,000 --> 00:00:02,000\nOh, Belma, look!\n\n"
                    "2\n00:00:03,000 --> 00:00:04,000\nNephew Norval.\n\n"
                    "3\n00:00:05,000 --> 00:00:07,000\nGet out of here, bitch.\n\n",
                    encoding="utf-8",
                )
                out_dir = root / "out"
                rep_path = root / "full_report.json"
                rc = srt_proofread.main(
                    [
                        str(srt),
                        "-o",
                        str(out_dir),
                        "--api-base",
                        f"http://127.0.0.1:{port}/v1",
                        "--model",
                        "pass1-fast",
                        "--pass2-model",
                        "pass2-full",
                        "--pass2-mode",
                        "full",
                        "--report",
                        str(rep_path),
                    ]
                )
                self.assertEqual(rc, 0)
                cues = common.parse_srt(out_dir / "E05.srt")
                self.assertEqual(cues[0].text, "Oh, Velma, look!")
                self.assertEqual(cues[1].text, "Nephew Norval.")
                self.assertEqual(cues[2].text, "Get out of here, bats!")
                rep = json.loads(rep_path.read_text(encoding="utf-8"))[0]
                self.assertEqual(rep["pass2_stats"], {"kept": 1, "reverted": 1, "revised": 0, "added": 1, "rejected": 0})
        finally:
            _MockOpenAIHandler.response_by_model = {}
            server.shutdown()
            server.server_close()

    def test_empty_null_content_reports_finish_reason(self):
        _MockOpenAIHandler.return_null_content = True
        server = http.server.HTTPServer(("127.0.0.1", 0), _MockOpenAIHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with self.assertRaises(RuntimeError) as ctx:
                srt_proofread.call_openai_compatible(
                    api_base=f"http://127.0.0.1:{port}/v1",
                    api_key=None,
                    model="deep-thinker",
                    system_prompt="sys",
                    user_prompt="usr",
                    temperature=0.0,
                    timeout=10.0,
                )
            self.assertIn("finish_reason='length'", str(ctx.exception))
        finally:
            _MockOpenAIHandler.return_null_content = False
            server.shutdown()
            server.server_close()

    @unittest.skipUnless(shutil.which("patch"), "GNU patch required")
    def test_patch_mode_and_diff2patch_apply_cleanly_with_gnu_patch(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            srts_a = root / "srts_a"
            srts_b = root / "srts_b"
            srts_a.mkdir()
            srts_b.mkdir()

            orig_content = (
                "1\n00:00:14,760 --> 00:00:18,040\nWe got it all together for a brand new show.\n\n"
                "2\n00:02:15,400 --> 00:02:17,040\nBelma! Look out!\n\n"
                "3\n00:03:00,000 --> 00:03:02,000\nFrank Fox escaped.\n\n"
            )
            (srts_a / "E01.srt").write_text(orig_content, encoding="utf-8")
            (srts_b / "E01.srt").write_text(orig_content, encoding="utf-8")

            # 1. Test srt-proofread --patch -> real GNU patch -p1
            patch_out = io.StringIO()
            err_out = io.StringIO()
            with redirect_stdout(patch_out), redirect_stderr(err_out):
                rc = srt_proofread.main(
                    [
                        str(srts_a),
                        "--patch",
                        "--rules-only",
                        "--replacements",
                        str(EXAMPLE_RULES),
                    ]
                )
            self.assertEqual(rc, 0)
            patch_text = patch_out.getvalue()
            self.assertIn("--- a/E01.srt", patch_text)
            self.assertIn("+++ b/E01.srt", patch_text)
            self.assertIn("Velma! Look out!", patch_text)

            patch_file = root / "direct.patch"
            patch_file.write_text(patch_text, encoding="utf-8")
            subprocess.run(["patch", "-p1", "--silent"], cwd=srts_a, input=patch_file.read_bytes(), check=True)
            cues_a = common.parse_srt(srts_a / "E01.srt")
            self.assertEqual(cues_a[0].text, "We've got it all together for a brand new show.")
            self.assertEqual(cues_a[1].text, "Velma! Look out!")
            self.assertEqual(cues_a[2].text, "Frank Fox escaped.")

            # 2. Test srt-proofread --diff -> diff2patch -> real GNU patch -p1
            human_out = io.StringIO()
            with redirect_stdout(human_out):
                rc = srt_proofread.main(
                    [
                        str(srts_b),
                        "--diff",
                        "--rules-only",
                        "--replacements",
                        str(EXAMPLE_RULES),
                    ]
                )
            self.assertEqual(rc, 0)
            human_diff_file = root / "human.diff"
            human_diff_file.write_text(human_out.getvalue(), encoding="utf-8")

            converted_patch = root / "converted.patch"
            rc = diff2patch.main([str(human_diff_file), "--srt-dir", str(srts_b), "-o", str(converted_patch), "--strict"])
            self.assertEqual(rc, 0)
            subprocess.run(["patch", "-p1", "--silent"], cwd=srts_b, input=converted_patch.read_bytes(), check=True)
            self.assertEqual((srts_a / "E01.srt").read_text(encoding="utf-8"), (srts_b / "E01.srt").read_text(encoding="utf-8"))


class TestMuxsubAndMultiAudio(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg/ffprobe required")
    def test_muxsub_mkv_mp4_and_keep_existing_subs(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            in_dir = root / "in"
            out_dir = root / "out"
            srt_dir = root / "srts"
            in_dir.mkdir()
            srt_dir.mkdir()

            mkv = in_dir / "movie.mkv"
            mp4 = in_dir / "clip.mp4"
            sub_orig = srt_dir / "orig.srt"
            sub_orig.write_text("1\n00:00:00,100 --> 00:00:01,000\nOriginal track\n\n", encoding="utf-8")

            # Create MKV with 2 audio tracks (fra, eng) + 1 existing default subtitle track
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "color=c=black:s=160x120:d=2",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                    "-f", "lavfi", "-i", "sine=frequency=660:duration=2",
                    "-i", str(sub_orig),
                    "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:0",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "ac3", "-c:s", "srt",
                    "-metadata:s:a:0", "language=fra",
                    "-metadata:s:a:1", "language=eng",
                    "-metadata:s:s:0", "language=fra",
                    "-disposition:s:0", "default",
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

            # Test makesub multi-track language selector (Blu-ray style)
            aud_map, ch, _ = makesub.resolve_audio_stream(mkv, "eng")
            self.assertEqual(aud_map, "0:a:1")
            self.assertEqual(ch, 1)

            new_srt = "1\n00:00:00,200 --> 00:00:01,500\nNew Whisper track\n\n"
            (srt_dir / "movie.srt").write_text(new_srt, encoding="utf-8")
            (srt_dir / "clip.srt").write_text(new_srt, encoding="utf-8")

            # 1. Append SRT to MKV while keeping existing sub track (default shifts cleanly to new track!)
            rc = muxsub.main([str(mkv), "--in-place", "--srt-dir", str(srt_dir), "--keep-existing-subs"])
            self.assertEqual(rc, 0)
            self.assertTrue((in_dir / "movie_no-srt.mkv").exists())
            info = common.ffprobe_info(mkv, count_packets=True)
            subs = [s for s in info["streams"] if s["codec_type"] == "subtitle"]
            self.assertEqual(len(subs), 2)
            self.assertEqual(subs[0]["disposition"]["default"], 0)
            self.assertEqual(subs[1]["disposition"]["default"], 1)
            self.assertEqual(subs[1]["tags"]["language"], "eng")

            # 2. Output-dir MP4 remux (mov_text)
            rc = muxsub.main([str(mp4), "--output-dir", str(out_dir), "--srt-dir", str(srt_dir)])
            self.assertEqual(rc, 0)
            info_mp4 = common.ffprobe_info(out_dir / "clip.mp4", count_packets=True)
            subs_mp4 = [s for s in info_mp4["streams"] if s["codec_type"] == "subtitle"]
            self.assertEqual(len(subs_mp4), 1)
            self.assertEqual(subs_mp4[0]["codec_name"], "mov_text")


if __name__ == "__main__":
    unittest.main()
