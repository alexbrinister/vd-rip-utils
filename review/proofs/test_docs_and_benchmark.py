"""Proofs: documentation, benchmark scorer, benchmark runners, and the published conclusions."""

from __future__ import annotations

import contextlib
import io
import json
import math
import re
import subprocess
import sys
from pathlib import Path

try:
    import re._parser as sre_parse
except ImportError:  # Python 3.10
    import sre_parse

from _support import BENCH, REPO, ProofCase, srt_proofread, ts

sys.path.insert(0, str(BENCH))
import gold_eval  # noqa: E402
import run_phase1  # noqa: E402
import run_phase2  # noqa: E402

LINE = "Original line {} of this episode."
EPISODES = ["E01.srt", "E02.srt", "E07.srt", "E11.srt", "E16.srt"]
REPORT = (BENCH / "season1-report.md").read_text(encoding="utf-8")
BACKGROUND = (BENCH / "experiment-background.md").read_text(encoding="utf-8")
CHARTS = (BENCH / "generate_charts.py").read_text(encoding="utf-8")
RUNS = {r["run_id"]: r for r in json.loads((BENCH / "scored_results.json").read_text())}
P1 = [r for r in RUNS.values() if r["phase"] == "p1"]
bad = lambda r: r["d_wrong"] + r["d_reg"]


def f1(tp: float, wrong: float, gold: float = 111) -> float:
    return 2 * tp / (tp + wrong + gold) if tp else 0.0


class Docs(ProofCase):
    def test_DOC1_setup_guide_command_is_not_valid_python(self):
        """Step B of the benchmark setup guide fails with a SyntaxError, so DATABASE_URL is never written"""
        text = (BENCH / "experiment-setup.md").read_text()
        blocks = re.findall(r"python3? -c '(.*?)'\n", text, flags=re.S)
        code = [b for b in blocks if "DATABASE_URL" in b]
        self.control(code, "Step B command not found")
        try:
            compile(code[0], "Step B", "exec")
        except SyntaxError as exc:
            self.fail(f"SyntaxError: {exc.msg} (line {exc.lineno}: {(exc.text or '').strip()[:80]})")

    def test_DOC2_documented_pip_command_fails_in_a_clean_venv(self):
        """'pip install --no-build-isolation -e .' needs setuptools, which new virtual environments lack"""
        docs = {p.name: p.read_text() for p in (REPO / "README.md", REPO / "docs" / "arch-setup.md")}
        affected = [n for n, t in docs.items() if re.search(r"pip install --no-build-isolation", t) and not re.search(r"pip install[^\n]*setuptools", t)]
        if affected:
            pkg = self.isolated_package()
            (pkg / "pyproject.toml").write_bytes((REPO / "pyproject.toml").read_bytes())
            (pkg / "README.md").write_text("x")
            subprocess.run([sys.executable, "-m", "venv", str(self.tmp / "v")], check=True, timeout=40)
            r = subprocess.run([str(self.tmp / "v/bin/pip"), "install", "--no-index", "--no-build-isolation", "-e", str(pkg)], capture_output=True, text=True, timeout=40)
            self.control(r.returncode != 0 and "setuptools" in r.stderr, "expected the documented command to fail on setuptools")
        self.assertEqual(affected, [], "documented command: \"Cannot import 'setuptools.build_meta'\"")

    def test_DOC3_reference_is_incomplete_and_names_are_stale(self):
        """The 'full CLI flag reference' misses flags, counts three tools instead of four, and an example uses an old name"""
        usage = (REPO / "docs" / "usage.md").read_text()
        tools = re.findall(r'^([\w-]+) = "vd_rip_utils\.', (REPO / "pyproject.toml").read_text(), flags=re.M)
        self.control(len(tools) == 4, f"expected four tools, found {tools}")
        for tool in tools:
            with self.subTest(tool):
                h = subprocess.run([sys.executable, str(REPO / "bin" / tool), "--help"], capture_output=True, text=True).stdout
                flags = set(re.findall(r"(?<![\w-])--[a-z][\w-]+", h)) - {"--help", "--version"}
                self.control(flags, "no flags found in --help")
                self.assertEqual(sorted(f for f in flags if f not in usage), [])
        with self.subTest("number of tools"):
            words = {"three": 3, "four": 4, "five": 5}
            self.assertEqual(words[re.search(r"provides (\w+) composable commands", usage)[1]], len(tools))
        with self.subTest("old project name"):
            self.assertFalse("whisper-submux" in (REPO / "examples" / "scooby_doo_rules.json").read_text(), "example rules still say 'whisper-submux'")

    def test_DOC4_subtitle_text_is_not_git_ignored(self):
        """Subtitles, saved diffs/patches and .claude/ are not ignored, so 'git add -A' would publish them"""
        self.need("git")
        d = self.folder("g", {".gitignore": (REPO / ".gitignore").read_bytes()})
        subprocess.run(["git", "init", "-q", str(d)], check=True)
        names = ["E01.srt", "season3.diff", "srts.patch", ".claude/worktrees/x"]
        r = subprocess.run(["git", "-C", str(d), "check-ignore", *names], capture_output=True, text=True)
        self.assertEqual(sorted(set(names) - set(r.stdout.split())), [])


    def test_DOC5_diff_judging_is_not_cheap(self):
        """The guide says a diff-mode judge 'costs a fraction of a full pass'; in the project's own benchmark it cost up to 97% of one"""
        share = sorted(r["p2_cost"] / RUNS[f"p1_{r['model']}_{r['effort']}"]["cost"] for r in RUNS.values() if r.get("mode") == "diff")
        self.control(len(share) == 17 and share[len(share) // 2] > 0.5, f"unexpected data: {share}")
        self.assertFalse("costs a fraction of a full pass" in (REPO / "docs" / "usage.md").read_text(),
                         f"judge cost / full pass of the same model: {share[0]:.0%} to {share[-1]:.0%}, median {share[len(share) // 2]:.0%}")


def _sample(pattern: str) -> str:
    """Smallest text that satisfies a gold regex."""
    def walk(seq) -> str:
        out = ""
        for op, arg in seq:
            name = str(op)
            if name == "LITERAL": out += chr(arg)
            elif name == "MAX_REPEAT": out += " " if str(arg[2][0][0]) == "ANY" else walk(arg[2]) * arg[0]
            elif name == "SUBPATTERN": out += walk(arg[-1])
            elif name == "BRANCH": out += walk(arg[1][0])
            elif name == "IN": out += next((chr(v) for k, v in arg if str(k) == "LITERAL"), " ")
            elif name == "AT" and "BOUNDARY" in str(arg) and out[-1:].isalnum(): out += " "
        return out
    return walk(sre_parse.parse(pattern))


class Scorer(ProofCase):
    """Feeds synthetic runs over a synthetic transcript to gold_eval.py."""

    def score(self, edits: dict, *, episodes=5, shift=0, late=0.0) -> tuple[str, dict | None]:
        subs, runs, out = self.folder("subs"), self.folder("runs"), self.tmp / "scored.json"
        g = gold_eval
        for ep in EPISODES:
            theme = {c for e, c in [*g.THEME_GOLD, *g.THEME_POLISH] if e == ep}
            talk = {c for e, c in [*g.DIALOGUE_GOLD, *g.DIALOGUE_POLISH] if e == ep}
            lo, hi = max([c for c in theme if c < min(talk)] or [0]), min([c for c in theme if c > max(talk)] or [10**6])
            when = lambda i: late + (i * 0.2 if i <= lo else 1260 + i * 0.2 if i >= hi else 80 + i * 4)
            (subs / ep).write_text("".join(f"{i}\n{ts(when(i))} --> {ts(when(i) + 0.15)}\n{LINE.format(i)}\n\n"
                                           for i in range(1, max(theme | talk) + 4)))
        if hasattr(g, "TRANSCRIPT_HASHES"):  # the patched scorer may already know your real transcripts and would refuse these
            g.TRANSCRIPT_HASHES = self.tmp / "hashes.json"
        rep = [{"file": ep, "usage": {}, "edits": [{"cue_id": c + shift, "new_text": t} for (e, c), t in edits.items() if e == ep]} for ep in EPISODES]
        (runs / "p1_gpt-6-luna_low.json").write_text(json.dumps(rep[:episodes]))
        buf = io.StringIO()
        argv, sys.argv = sys.argv, ["x", "--subset-dir", str(subs), "--runs-dir", str(runs), "--out", str(out)]
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                gold_eval.main()
        except SystemExit as exc:
            buf.write(str(exc))
        finally:
            sys.argv = argv
        rows = json.loads(out.read_text()) if out.exists() else []
        return buf.getvalue(), rows[0] if rows else None

    @property
    def keywords(self) -> dict:
        gold = {**gold_eval.DIALOGUE_GOLD, **gold_eval.THEME_GOLD}
        out = {k: "Candy" if k in (("E07.srt", 40), ("E07.srt", 41)) else _sample(p) for k, p in gold.items()}
        self.control(all(re.search(gold[k], v, re.I) for k, v in out.items()), "keyword samples must match their patterns")
        return out

    def test_BEN1_edits_that_damage_other_words_still_count_as_perfect(self):
        """The scorer only looks for a keyword; damage elsewhere in the line is invisible, even after the tool's guardrails"""
        damaged = {}
        for (ep, cid), word in self.keywords.items():
            before, after = LINE.format(cid), f"{word.strip()} line {cid} of that wrong epidemic."
            if not srt_proofread.edit_violates_guardrails(before, after, 0.5):
                damaged[(ep, cid)] = after
        self.control(len(damaged) > 100, f"need edits that pass the guardrails, got {len(damaged)}")
        log, row = self.score(damaged)
        hits = row["d_tp"] + row["t_tp"]
        self.assertTrue(hits < len(damaged) or "review" in log.lower(),
                        f"all {hits} edits also turned 'this episode' into 'that wrong epidemic'; precision {row['d_prec']:.0%}, nothing flagged")

    def test_BEN2_scorer_accepts_a_transcript_it_was_not_made_for(self):
        """Gold answers are tied to cue numbers only; a transcript shifted by one cue is scored without complaint"""
        _, right = self.score(self.keywords)
        self.control(right and right["d_tp"] == len(gold_eval.DIALOGUE_GOLD), "unshifted run must match")
        log, row = self.score(self.keywords, shift=1)
        self.assertTrue(row is None or re.search(r"(?i)mismatch|warning|hash|does not match", log),
                        f"same edits, cue numbers off by one: F1 {right['d_f1']:.0%} -> {row and row['d_f1']:.0%}, no warning")

    def test_BEN3_correct_fixes_nobody_made_before_count_as_errors(self):
        """Any cue outside the 60-run pool is scored as a harmful edit, which penalises every future model"""
        new = {("E01.srt", 20): "a real error, repaired correctly"}
        self.control(not any(k in d for k in new for d in (gold_eval.DIALOGUE_GOLD, gold_eval.DIALOGUE_POLISH)), "cue must be unaudited")
        log, row = self.score({**self.keywords, **new})
        self.assertTrue(row["d_reg"] == 0 or "unaudited" in log.lower(), "never-audited edit was counted as a regression")

    def test_BEN14_accuracy_claim_ignores_timing_and_lost_lines(self):
        """'98.3%-98.7% error-free cues' only counts wrong words: with every subtitle 10 seconds late, the score is the same"""
        rows = [self.score(self.keywords, late=late)[1] for late in (0, 10)]
        self.control([r and r["d_f1"] for r in rows] == [1.0, 1.0], f"both runs should score 100%: {rows}")
        self.assertRegex(BACKGROUND, r"(?i)(?:not|n't) (?:measure|cover|include|say)[^.]*timing", "the text calls the cues error-free without saying that timing, missing and invented lines were not measured")

    def test_BEN15_gold_answers_reward_words_that_are_not_said(self):
        """Six gold answers contradict both the human-made subtitles and a fresh transcription of the clip"""
        said_and_gold = {("E07.srt", 58): ("better than Laddie", "better than Lassie"), ("E11.srt", 84): ("Hold this, friend", "Hold this, Fred"),
                         ("E02.srt", 164): ("We can't catch", "if we can't catch"), ("E02.srt", 179): ("Rin Din Din", "Rin Tin Tin"),
                         ("E01.srt", 60): ("Let's eat!", "Let's see!"), ("E16.srt", 222): ("like, in reverse yet", "we can't reverse it")}
        verdict = lambda key, text: gold_eval.score_cue(*key, text, False)
        self.control(verdict(("E16.srt", 135), "Yes, you, Scooby.") == "TP" and verdict(("E16.srt", 135), "Yes, you, Scooter.") != "TP", "a clear case must be scored correctly")
        wrong = [f"{ep[:3]}:{cid} {gold!r} counts as correct ({said!r}: {verdict((ep, cid), said)})" for (ep, cid), (said, gold) in said_and_gold.items() if verdict((ep, cid), gold) == "TP"]
        with self.subTest("the scorer"):
            self.assertEqual(wrong, [])
        with self.subTest("the report, whose tables use these answers"):
            self.assertRegex(REPORT, r"(?i)known errors in the gold set")

    def test_BEN11_incomplete_runs_and_stale_chart_labels_go_unnoticed(self):
        """Incomplete runs vanish from the results without a message; chart labels are typed in by hand"""
        with self.subTest("4 of 5 episodes"):
            log, row = self.score(self.keywords, episodes=4)
            self.control(row is None, "incomplete run should not be scored")
            self.assertRegex(log, r"(?i)skip|incomplete")
        with self.subTest("chart labels"):
            wrong = []
            for rid, usd, pct in re.findall(r'"(p[12]_[^"]+)": \("[^"]*?\$([\d.]+) \| ([\d.]+)%', CHARTS):
                r, nd = RUNS[rid], len(usd.split(".")[1])
                if f"{r['cost']:.{nd}f}" != usd or f"{r['d_f1'] * 100:.1f}" != pct:
                    wrong.append(f"{rid}: label ${usd} | {pct}%, data ${r['cost']:.{nd}f} | {r['d_f1'] * 100:.1f}%")
            self.assertEqual(wrong, [])


class Runners(ProofCase):
    FAKE = '''#!%s
import json, os, sys
from pathlib import Path
a = sys.argv; rep = Path(a[a.index("--report") + 1]); eps = []
for x in map(Path, a[1:a.index("--patch")]): eps += sorted(x.glob("*.srt")) if x.is_dir() else [x]
log = Path(os.environ["FAKE_LOG"]); first = not log.exists()
with log.open("a") as f: f.write(json.dumps([e.name for e in eps]) + "\\n")
print("Warning: m rejected reasoning_effort='high'; retrying without it.", file=sys.stderr)
out = []
for e in eps:
    if first and e.name == "E05.srt": continue
    print("HUNK", e.name); u = {"prompt_tokens": 1, "completion_tokens": 1}
    out.append({"file": str(e), "edits": [], "usage": u, "pass2_usage": u, "reasoning_effort": "high"})
rep.write_text(json.dumps(out)); sys.exit(1 if first else 0)
''' % sys.executable

    def _twice(self, module, queue) -> tuple[str, list, Path]:
        """Run one benchmark job that loses E05, then resume it."""
        subs = self.folder("subs", {f"E0{i}.srt": "x" for i in range(1, 6)})
        runs, fake = self.folder("runs"), self.folder("bin", {"fake": self.FAKE}) / "fake"
        fake.chmod(0o755)
        import os
        os.environ["FAKE_LOG"] = str(self.tmp / "calls.log")
        args = ["x", "--subset-dir", subs, "--runs-dir", runs, "--context", self.folder("c", {"c.json": "{}"}) / "c.json",
                "--env-file", self.folder("e", {".env": "K=v"}) / ".env", "--srt-proofread", fake]
        buf, old, saved = io.StringIO(), sys.argv, module.PROVIDER_QUEUES
        module.PROVIDER_QUEUES, sys.argv = {"openai": queue}, list(map(str, args))
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                module.main(), module.main()
        finally:
            module.PROVIDER_QUEUES, sys.argv = saved, old
        calls = [json.loads(l) for l in (self.tmp / "calls.log").read_text().splitlines()]
        self.control(len(calls) == 2 and "PARTIAL(4/5" in buf.getvalue(), f"expected a partial run and a resume: {buf.getvalue()}")
        return buf.getvalue(), calls, runs

    def test_BEN9_runners_repay_lose_logs_and_mislabel_effort(self):
        """Phase 1 re-buys finished episodes, Phase 2 wipes earlier logs, and a refused effort level is not flagged"""
        log1, calls, _ = self._twice(run_phase1, [("gpt-6-luna", "high", 400)])
        with self.subTest("phase 1 resume"):
            self.assertEqual(calls[1], ["E05.srt"], "only E05 was missing, but all episodes were sent and paid for again")
        with self.subTest("refused effort level"):
            self.assertRegex(log1, r"(?i)rejected|effort.*(dropped|not applied|refused)", "run is stored and scored as 'high' although the model never used it")
        (self.tmp / "calls.log").unlink()
        _, _, runs = self._twice(run_phase2, [("diff", "gpt-6.3-astra", "xhigh", "luna", "p1_gpt-6-luna_medium.json", 40)])
        with self.subTest("phase 2 log"):
            text = "".join(p.read_text() for p in runs.glob("p2_*.patch*"))
            self.assertIn("HUNK E01.srt", text, "output of the four finished episodes was overwritten on resume")


class PublishedClaims(ProofCase):
    def refute(self, text: str, claim: str, evidence: str) -> None:
        self.assertFalse(claim in text, f"text says {claim!r}, but {evidence}")

    def test_BEN4_two_pass_conclusion_contradicts_the_data(self):
        """'Pass 2 never beats a single pass because Pass 1 anchors the judge' does not match the published numbers"""
        pairs = [("p2_full_luna_by_gpt-6.3-astra_xhigh", "p1_gpt-6.3-astra_xhigh"), ("p2_full_luna_by_claude-opus-5-6_max", "p1_claude-opus-5-6_max"),
                 ("p2_full_luna_by_muse-wonder_xhigh", "p1_muse-wonder_xhigh")]
        self.control(all(RUNS[a]["d_rec"] > RUNS[b]["d_rec"] for a, b in pairs), "recall should be higher with Pass 2 in all three pairs")
        self.control(RUNS[pairs[1][0]]["d_f1"] > RUNS[pairs[1][1]]["d_f1"], "Opus should score higher with Pass 2")
        for name, text, claim in (("chart title", CHARTS, "Direct single-pass beats or ties Pass-2"), ("report", REPORT, "because Pass-1 noise anchored the judge"),
                                  ("report, bottom line", REPORT, "reduces* precision due to anchoring bias"),
                                  ("background", BACKGROUND, "does not beat a single strong pass")):
            with self.subTest(name):
                self.refute(text, claim, "Opus full mode beat single-pass Opus (87.0% vs 86.3%) and recall rose in all three pairs")

    def test_BEN5_rankings_are_finer_than_the_data_can_resolve(self):
        """One run per setting and 111 test cues: half the steps in the ranking table could be chance, and the report never says so"""
        def best_case_p(worse, better):
            """Lower bound for the p-value of a sign test: as if each gained fix and each avoided bad edit were another cue, all in one direction."""
            fixes, clean = better["d_tp"] - worse["d_tp"], bad(worse) - bad(better)
            wins, losses = max(fixes, 0) + max(clean, 0), max(-fixes, 0) + max(-clean, 0)
            n = wins + losses
            return min(1.0, 2 * sum(math.comb(n, i) for i in range(min(wins, losses) + 1)) / 2**n) if n else 1.0

        table = REPORT.split("Every point along the single-pass Pareto frontier")[-1].split("Honorable mentions")[0]
        rows = [RUNS[f"p1_{m}_{e}"] for m, e in re.findall(r"^\|[^|]+\| `([\w.-]+)@(\w+)` \|", table, flags=re.M)]
        steps = list(zip(rows, rows[1:]))
        unclear = [f"{a['model']}@{a['effort']} -> {b['model']}@{b['effort']}" for a, b in steps if best_case_p(a, b) > 0.05]
        self.control(len(rows) >= 10 and best_case_p(rows[0], rows[-1]) < 0.001, "the first and last row must differ clearly")
        self.control(len(unclear) >= 4, f"expected several unclear steps, got {unclear}")
        self.assertTrue(re.search(r"(?i)confidence interval|run \*\*once\*\*|single run per|one run per|within noise|± ?\d", REPORT + BACKGROUND),
                        f"at least {len(unclear)} of {len(steps)} steps have p > 0.05 (more with the raw runs, see REVIEW.md): {'; '.join(unclear)}")

    def test_BEN6_ranking_is_not_independent_of_unseen_errors(self):
        """'Relative rankings between models remain unbiased' is false for F1: errors nobody noticed change the order"""
        a, b = RUNS["p1_gemini-4-carbon_high"], RUNS["p1_gpt-6.3-astra_xhigh"]
        order = lambda gold: f1(a["d_tp"], bad(a), gold) > f1(b["d_tp"], bad(b), gold)
        flip = next((n for n in range(1, 60) if order(111 + n) != order(111)), None)
        self.control(flip, "expected the order to change")
        self.refute(BACKGROUND, "Relative rankings between models remain unbiased", f"{flip} unnoticed errors swap carbon@high and astra@xhigh")

    def test_BEN7_remaining_error_table_counts_some_cues_twice(self):
        """Wrong fixes are counted both as 'missed' and as 'bad', so two rows overstate the remaining errors"""
        rows = re.findall(r"\(`([\w.-]+)@(\w+)`, \$[\d.]+\) \| (\d+) / 1,184", BACKGROUND)
        self.control(len(rows) == 4, f"expected 4 table rows, got {rows}")
        want = {(m, e): 111 - RUNS[f"p1_{m}_{e}"]["d_tp"] + RUNS[f"p1_{m}_{e}"]["d_reg"] for m, e, _ in rows}
        self.assertEqual({(m, e): int(n) for m, e, n in rows}, want)

    def test_BEN8_numbers_in_the_text_do_not_match_the_data(self):
        """The frontier table omits a point, the spend check is off by $0.30, and three descriptions are wrong"""
        with self.subTest("frontier table"):
            best, frontier = -1.0, set()
            for r in sorted(P1, key=lambda r: (r["cost"], -r["d_f1"])):
                if r["d_f1"] > best:
                    best = r["d_f1"]
                    frontier.add(f"{r['model']}@{r['effort']}")
            section = REPORT.split("Every point along the single-pass Pareto frontier")[-1].split("Honorable mentions")[0]
            self.assertEqual(frontier - set(re.findall(r"`([\w.-]+@\w+)`", section)), set())
        with self.subTest("spend within pennies"):
            ours = sum(r["cost"] if r["phase"] == "p1" else r["p2_cost"] for r in RUNS.values() if r["model"].startswith("gpt"))
            billed = float(re.search(r"OpenAI Subtotal\*.*?\$([\d.]+)", REPORT)[1])
            claimed = re.search(r"OpenAI \[\$[\d.]+\][^\n]*?matched[^\n]*?to within pennies", REPORT)
            self.control(ours > 9 and billed > 9, f"totals look wrong: {ours}, {billed}")
            self.assertFalse(claimed and abs(billed - ours) > 0.10, f"OpenAI: billed ${billed:.2f}, reports add up to ${ours:.2f}")
        with self.subTest("carbon@high reasoning tokens"):
            self.refute(REPORT, "~240k reasoning tokens", f"the data says {RUNS['p1_gemini-4-carbon_high']['reas_tok']:,}")
        with self.subTest("orders of magnitude"):
            ratio = RUNS["p1_gemini-4-carbon_high"]["reas_tok"] / RUNS["p1_gpt-6.3-astra_xhigh"]["reas_tok"]
            self.refute(REPORT, "orders of magnitude more concise", f"for carbon@high the ratio is {ratio:.1f}x")
        with self.subTest("Sonnet 'too conservative'"):
            worst = max(P1, key=bad)
            self.control(worst["model"] == "claude-sonnet-5-5", "Sonnet should have the most bad edits")
            self.refute(REPORT, "were far too conservative", f"{worst['run_id']} made {bad(worst)} bad edits, the most of all 40 runs")

    def test_BEN10_judges_were_compared_under_different_settings(self):
        """The top-ranked judge got batches of 15 edits, all others 40; the report does not say so"""
        sizes = {(j[1], j[5]) for q in run_phase2.PROVIDER_QUEUES.values() for j in q if j[0] == "diff"}
        self.control(len({n for _, n in sizes}) > 1, "batch sizes should differ")
        self.assertTrue(re.search(r"--pass2-chunk-size 15|batch(es)? of 15", REPORT), f"undisclosed: {sorted(sizes)}")

    def test_BEN12_published_scores_cannot_be_rechecked(self):
        """Only totals are published: without per-cue verdicts nobody can recheck a score or compare two runs cue by cue"""
        keys = set(next(iter(RUNS.values())))
        self.control("d_tp" in keys, "totals should be there")
        self.assertIn("verdicts", keys, "needs one verdict per episode and cue number (no subtitle text, so no copyright problem)")
