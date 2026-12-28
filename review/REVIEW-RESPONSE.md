# Defensive Evaluation of `REVIEW.md`, `EPISODES.md`, `proofs/`, and `remediation.patch` (Re-Review: Rounds 2 & 3)

Re-evaluated on 2026-12-27 against commit `25c5bc8` and the updated Round 2 / Round 3 review artifacts in this directory (`REVIEW.md`, `EPISODES.md`, `run_proofs.py`, `proofs/`, and `remediation.patch`).

- **Baseline verification (`25c5bc8`):** All **83 automated proofs** run cleanly (`83 REPRODUCED`, `0 BROKEN`).
- **Patched verification (`25c5bc8` + updated `remediation.patch`, 4,615 lines across 24 files):** Applies cleanly, produces `82 FIXED, 1 REPRODUCED` (`BEN12`, which intentionally awaits re-running `gold_eval.py` against local raw benchmark reports), and passes all **26 unit tests** in `tests/test_vd_rip_utils.py` (`OK`).

---

## Executive Summary

1. **Major improvement over Round 1:**
   - **Round 2 (`EPISODES.md`, `MK7`–`MK12`, `BEN14`, `BEN15`):** Comparing the 41 finished *Scooby-Doo* library episodes against audio and human-made Season 1 subtitles uncovered **8 genuine, high-value findings** that static code review alone could not catch—most notably `MK7`–`MK12` (Whisper DTW word-vs-segment timing drift over music, lingering end timestamps, repetition loops, and byte-split UTF-8 tokens) and `BEN15` (6 wrong gold answers in `gold_eval.py`, including Hanna-Barbera's trademark-safe parodies `"Rin Din Din"` and `"Laddie"` where 55/60 and 35/60 LLM runs hallucinated `"Rin Tin Tin"` and `"Lassie"` and were rewarded as True Positives).
   - **Round 3 (response to Round 1 `REVIEW-RESPONSE.md`):** Cleanly resolved **15 of the 19 bugs/regressions** reported in Round 1 (`LLM1`/`LLM2` off-by-one cue skipping, `LLM7` `<think>` leak into recitation locking, `PATCH2` BOM + indexless Cue #1 shift, `SRT1`+`MUX6` `-f srt`, `DATA3`/`MUX10` recursive `-o` inside input dir, `RPT1` incomplete/missing `--from-report` failure, `D2P1` multi-line diffs, `SEC1` dropping `./.env` auto-load, `SEC4` redirect target reporting, `TEST2` temp-`HOME` isolation, `MUX1` full `streamhash` + metadata comparison, `MUX4` up-front `--lang` validation, `BEN2`/`BEN9`/`BEN11`, and `distil` DTW preset exclusion) and tightened the proof tests that previously had permissive `or r.rc != 0` / `or r.err.strip()` loopholes.
2. **Assessment of the 4 retained design choices (`REVIEW.md` §3):**
   - **`DATA4`, `LLM4`, and `BEN5` are now sound and acceptable** (with a 1-line count sync needed on `BEN5` between `REVIEW.md:751` `"7 of the 10"` and `season1-report.md:3` `"9 of the 11"`).
   - **`MUX2` still leaves a silent wrong-subtitle hazard** whenever `muxsub Show -r --srt-dir srts` runs while only one season subfolder exists under `Show/` (e.g. `Show/S2/E01.mkv` silently embeds flat Season 1 `srts/E01.srt`).
3. **Remaining / newly introduced bugs to fix before applying `remediation.patch`:**
   Adversarial testing of the updated patched codebase uncovered **8 concrete issues** (3 in Round 3 rewrites, 3 in the brand-new Round 2 `makesub.py` DTW/CJK code, and 2 in benchmark files):
   - **`GUARD1` + `GUARD2` interaction (`srt_proofread.py`):** `one_word = len(orig_text.split()) == 1 and n_orig <= 4` sets `limit = 1.0` on **every 3–4 character Chinese or Japanese clause** (`"你在哪里" → "完全不同的"`, `"我不知道" → "明天去吃饭"`, `"行くよ" → "全然違う"` all pass with `violated = False`).
   - **`MK11` + `MK7`/`MK12` interaction (`makesub.py`):** Decoding `whisper-cli` JSON with `errors="ignore"` strips split UTF-8 bytes out of individual token `"text"` strings while keeping the intact character in `seg["text"]`, which **disables `split_line` (`MK12`)** and **erases `word_times` (`MK7`)** on single-word split-byte CJK segments.
   - **`MK8`–`MK12` ASCII space/punctuation assumptions (`makesub.py`):** `split_line`, `stuck_passages`, loop collapsing, and `thin`/end-time estimates rely on `.split()`, `startswith(" ")`, and ASCII `(".", "?", "!")`, so multi-sentence Japanese/Chinese blocks never split and 10× repeated unspaced Japanese/Chinese loops are neither retried nor collapsed.
   - **`settle_strays` tie-breaking (`makesub.py`):** `max(reversed(parts), key=len)` discards the first spoken half of a `<= 10`-word cue across an `> 8s` pause on equal word counts (e.g. 3 words + 8.6s pause + 3 words shifts subtitle start **8.9s late**).
   - **`scan_cues` boundary heuristics (`common.py`):** `limit - end <= gap` silently deletes numeric dialogue (`"1984"` or trailing `"2"`) when an indexed cue (`gap = 0`) is followed by an unindexed cue without a blank line; and internal blank lines or numeric lines followed by dialogue like `"10:30 --> lunch"` raise `ValueError: unreadable timestamp`.
   - **`extract_json_object` & `_normalize_edit_list` (`srt_proofread.py`):** Prose containing `[` before a multi-item or empty bare JSON list (`"Checked cues [1..60]:\n[...]"` or `"Checked [1..60]:\n[]"`) fails `json.loads`, and vacuous `all(... for item in [])` turns HTTP-200 error payloads with an empty list (`{"data": [], "error": "rate limit"}`) into `{"edits": []}` (0 edits, exit code `0`).
   - **`BEN15` (`gold_eval.py`):** `season1-report.md` discloses the 6 wrong gold answers, **but `gold_eval.py` still keeps all 6 wrong regexes active**, continuing to reward `"Rin Tin Tin"` / `"Lassie"` hallucinations on any future benchmark evaluation.
   - **`BEN1` (`gold_eval.py`):** `other_changes` skips `.*` splitting whenever `"|" in pattern`, leaving `("E02.srt", 160)` (`r"\band\b.*old spring|\ban old spring\b"`) blind to same-or-longer-length middle-word corruption.

| Triage Category (All 84 Findings) | Count | Finding IDs |
|---|---:|---|
| **Accept finding & updated fix as-is** | **70** | `SRT1`, `SRT3`, `SRT4`, `SRT6`, `PATCH1`, `PATCH2`, `PATCH3`, `PATCH4`, `D2P1`, `D2P2`, `DATA1`, `DATA2`, `DATA3`, `DATA4`, `UX1`, `RPT1`, `LLM1`, `LLM2`, `LLM3`, `LLM4`, `LLM5`, `LLM7`, `LLM8`, `LLM9`, `LLM10`, `LLM11`, `SEC1`, `SEC2`, `SEC3`, `SEC4`, `SEC5`, `CTX1`, `CTX2`, `TEST1`, `TEST2`, `MK1`, `MK2`, `MK3`, `MK4`, `MK5`, `MK6`, `MUX1`, `MUX3`, `MUX4`, `MUX5`, `MUX6`, `MUX7`, `MUX8`, `MUX9`, `MUX10`, `MUX11`, `MUX12`, `DOC1`, `DOC2`, `DOC3`, `DOC4`, `DOC5`, `BEN2`, `BEN3`, `BEN4`, `BEN5`*, `BEN6`, `BEN7`, `BEN8`, `BEN9`, `BEN10`, `BEN11`, `BEN12`, `BEN13`, `BEN14` |
| **Accept finding, apply targeted fix revision** | **13** | `SRT2`, `SRT5`, `LLM6`, `GUARD1`, `GUARD2`, `MK7`, `MK8`, `MK9`, `MK10`, `MK11`, `MK12`, `BEN1`, `BEN15` |
| **Accept finding, add warning/guard to retained design** | **1** | `MUX2` |
| **Total** | **84** | *(Plus `BEN5` 1-line count sync in `REVIEW.md:751` and `chmod -R go-w` on main checkout)* |

---

## 1. Round 3 Verification: Round 1 Issues Confirmed Resolved

All 15 of the following Round 1 patch defects from the initial `REVIEW-RESPONSE.md` were re-tested adversarially and are **resolved**:

1. **`PATCH2` + `SRT2` UTF-8 BOM off-by-one cue shift:** Fixed. `TIMESTAMP_LINE_RE` now begins with `^\ufeff?\s*`, `_TS` accepts `\d+` fractional digits, and `parse_srt` / `apply_edits_preserving_layout` share `read_srt_text` + `scan_cues` symmetrically.
2. **`SRT1` + `MUX6` spaceless `-->` crashing `muxsub`:** Fixed by passing `"-f", "srt"` before `"-i", str(srt_path)` in `muxsub.py`.
3. **`DATA3` / `MUX10` `without_earlier_output` overwriting files in sub-folders:** Fixed by removing `without_earlier_output` and enforcing `check_output_outside_inputs` on `--recursive`.
4. **`RPT1` missing/incomplete `--from-report` entries exiting `0`:** Fixed. `frozen_edits_for` now raises `ValueError` when an episode has no report entry, `pass1_complete is False`, or `cue_count` mismatches.
5. **`D2P1` multi-line diff corruption, `Warning:`/`FAILED:` log injection, stdout flush, and `--diff` target collisions:** All four sub-issues are fixed.
6. **`LLM1` / `LLM2` mid-edit `length` truncation skipping the cut-off cue:** Fixed via `_resume_id` (retrying `trunc_id` on mid-item cuts, advancing to `_last_id + 1` on between-item or server-closed `finish_reason in ("length", "content_filter", "recitation")` cuts, and locking a cue only if the *same* cue truncates twice at the start of a request).
7. **`LLM2` Pass-2 `diff` crashing on 1st-item truncation:** Fixed by adding `except ValueError` recovery and unjudged-cue accounting in `review_edits_with_pass2_diff`.
8. **`LLM7` unclosed `<think>` leaking draft cue IDs into `_extract_truncated_edit_id`:** Fixed by stripping `<think>` blocks before building `ValueError` messages and failing cleanly on reasoning-only responses.
9. **`SEC1` partial `./.env` blacklist:** Fixed by never auto-loading `./.env` from `cwd` (printing a warning to pass `--env-file ./.env` instead).
10. **`SEC4` silent 3xx redirect target & `TEST2` disabled dotenv discovery:** Both fixed (`HTTP 3xx: redirect to <Location>`, and `IsolatedTestCase` using a temp `HOME` + mocked `__file__`).
11. **`MUX1` 200-packet check missing audio/chapter/tag edits:** Fixed by `contents_without_subtitles` / `check_only_subtitles_differ` comparing full `-f streamhash` hashes of all video and audio streams plus stream dispositions, tags, `start_time`, chapters, and container metadata (verified across repeated `--in-place` runs on MKV with attached cover art and MP4 with `attached_pic` + audio track names; note only that full `streamhash` reads both `tmp_out` and `output_video` sequentially on large Blu-ray rips).
12. **`MUX4` invalid `--lang` typos (`jp`, `english`):** Fixed by validating 3-letter `[a-z]{3}` codes up front and exiting with code `2`.
13. **`BEN2` `KeyError`, `BEN9` `"a" if done else "w"` + `reasoning_effort` mismatch warning, `BEN11` `MPLCONFIGDIR`:** All fixed.
14. **Section 10 `distil` Whisper models:** Fixed in `infer_dtw_preset` (`if "distil" in name: return None`).
15. **Proof-suite `or r.rc != 0` / `or r.err.strip()` loopholes (`test_SRT1`, `test_D2P2`, `test_LLM2`, `test_LLM6`, `test_RPT1`, `test_SEC1`, `test_MUX1`, `test_MUX2`):** Tightened across `proofs/` and mirrored by 8 new unit tests in `tests/test_vd_rip_utils.py`.

---

## 2. Assessment of Claude's 4 Retained Design Choices (`REVIEW.md` §3)

### 2.1 `DATA4` (`makesub` `.srt.bak` backups) — **ACCEPT**
Adding `--no-backup` and automatically unlinking `old_srt` when `old_srt.read_bytes() == out_srt.read_bytes()` resolves our operational concern (no opt-out and unbounded `.bakN` clutter across identical re-runs) while protecting hand-corrected `.srt` files by default.

### 2.2 `LLM4` (retrying `ConnectionError` / `IncompleteRead`, not `TimeoutError`) — **ACCEPT**
Retrying HTTP `429`/`502`/`503`/`504`, float `Retry-After`, `ConnectionError` (excluding `ConnectionRefusedError`), and `http.client.IncompleteRead`—while *not* auto-retrying client-side `TimeoutError`—is a defensible trade-off: mid-transfer TCP drops (`ConnectionResetError`, `RemoteDisconnected`, `IncompleteRead`) are recovered automatically, whereas an under-configured `--timeout 120` on a slow thinking model fails fast instead of silently billing 4× in the background.

### 2.3 `BEN5` (paired permutation test on raw runs + lower-bound proof docstring) — **ACCEPT (sync 1 count)**
Running a cue-level paired permutation test on the raw run reports on disk (finding `p = 0.17` and `p = 0.18` between `gemini-4-neon@xhigh` and `gemini-4-carbon@high` / `gpt-6.3-astra@xhigh`) and documenting `best_case_p` in `proofs/test_docs_and_benchmark.py` purely as a summary-only lower bound addresses our Round 1 statistical objection.
- **Minor prose sync needed:** `REVIEW.md:751` states *"7 of the 10 could be chance"* (computed on the 10 steps of the unpatched 11-row frontier table), whereas patched `season1-report.md:3` states *"of the 11 steps in the frontier table (section 2), 9 could be chance"* (computed on the 11 steps after `BEN8` inserted `muse-ember@high`). Update `REVIEW.md:751` so both documents cite the post-`BEN8` 11-step (`9 of 11`) figure (or note both).

### 2.4 `MUX2` (`-r --srt-dir` flat-folder fallback) — **NEEDS SAFEGUARD**
- **What changed:** `muxsub.py` changed `names_repeat` from per-stem (`stem in repeated`) to batch-wide (`bool(repeated)` across all discovered videos). That fixes `Show/S2/E02.mkv` *when* `Show/S1/E01.mkv` is also present in the same scan.
- **Residual silent wrong-subtitle bug (reproduced):** Whenever only one season subfolder is present under `Show/` (for instance, the user ripped Season 2 into `Show/S2/E01.mkv` after moving/archiving Season 1, or `S1/` used `S01E01.mkv` while `S2/` uses `E01.mkv`) and `srts/` contains flat Season 1 `E01.srt`, `repeated` is empty (`names_repeat = False`). Running `muxsub Show -r --srt-dir srts -o out` **exits `0` and silently embeds Season 1's `srts/E01.srt` into `out/S2/E01.mkv` without a single warning**.
- **Recommended fix:** If you want to keep flat `--srt-dir` support for `-r` when episode stems are globally unique (`S01E01`, `S02E01`), either:
  1. Only allow flat fallback without warning when `rel_path.parent == Path(".")`, and when `rel_path.parent != Path(".")` require an explicit flag (or print a clear `note:`/`Warning:` naming `S2/E01.mkv <- srts/E01.srt (flat fallback)` and refuse generic `E\d+` episode-only stems across subdirectories), or
  2. Disable flat fallback whenever `rel_path.parent != Path(".")`.

---

## 3. Assessment of New Round 2 Findings (`MK7`–`MK12`, `BEN14`, `BEN15`) & `EPISODES.md`

All **8 new Round 2 findings** and the diagnostic notes in `EPISODES.md` are **valid and well-evidenced**:

- **`MK7` (High), `MK8` (Medium), `MK9` (Medium), `MK10` (High), `MK11` (Medium), `MK12` (Medium):** Accurately diagnose real `whisper.cpp` + DTW failure modes over DVD music/effects tracks (coarse guessed segment boundaries ignoring word-level `t_dtw`, cues staying on screen for 20–30s over silence, 1-cue-per-minute dropouts reported as plain success, decoder repetition loops such as the 22× repeated question in `S03E04`, byte-split multi-byte UTF-8 tokens in `-ojf` JSON, and 25–30s multi-sentence blocks never split at internal pauses). Also verified against installed `whisper-cli` (`libwhisper.so.1.9.5`) that `-ot <ms> -d <ms> -ojf -dtw` offsets segment `offsets` and `t_dtw` consistently.
- **`BEN14` (High):** Completely fair. Presenting `"~98.3%–98.7% error-free cues"` as end-to-end subtitle quality without noting that 4.8% (51/1,055) of spoken lines in the same 5 episodes were missed or unrecognizable by Whisper—and that subtitle timing is unscored—overstated end-to-end pipeline completeness. Patched `experiment-background.md` states this clearly and accurately.
- **`BEN15` (High):** Exceptional catch. Hanna-Barbera intentionally used trademark-safe dog-hero parodies (`"Rin Din Din"` in `E02:179` and `"Laddie"` in `E07:58`); 55/60 and 35/60 LLM runs "corrected" them to `"Rin Tin Tin"` and `"Lassie"`, and the human pool audit mistakenly enshrined those LLM hallucinations in `DIALOGUE_GOLD` (along with 4 other misheard clips: `E11:84` `"friend"`, `E16:222` `"like, in reverse yet"`, `E02:164` `"we can't"`, `E01:60` `"Let's eat"`), inflating `"0 bad edits / 100.0% precision"` claims on 12 of 13 runs.

---

## 4. Remaining & Newly Introduced Bugs in `remediation.patch`

Every issue below was reproduced directly against `25c5bc8` + updated `remediation.patch`.

### 4.1 HIGH (for CJK) — `GUARD1` + `GUARD2` interaction disables change-ratio guardrails on all 1–4 character Chinese/Japanese subtitles (`srt_proofread.py`)
- **Where:** Patched `vd_rip_utils/srt_proofread.py:555-558`:
  ```python
  if max_change_ratio >= 0.50:
      one_word = len(orig_text.split()) == 1 and n_orig <= 4
      limit = 1.0 if one_word and n_new <= n_orig + 1 else max_change_ratio + (0.05 if n_orig <= 3 else 0.0)
  ```
- **Why it fails:** `n_orig <= 4` was written so 2-character Chinese proper names like `"弗雷" → "芙蕾"` (`n_orig == 2`) pass `test_guardrails_for_single_words_and_scripts_without_spaces`. However, because Chinese and Japanese do not use spaces (`len(orig_text.split()) == 1` is *always* `True`), `n_orig <= 4` classifies **every 3- and 4-character Chinese or Japanese sentence/idiom** as `one_word = True` with `limit = 1.0` (up to `n_new == 5` completely unrelated characters!).
- **Reproduced against patched `edit_violates_guardrails(..., 0.65)` (and `0.50`):**
  - `"你在哪里"` (*"Where are you?"*) → `"完全不同的"` (*"Completely different"*) → **`False` (accepted)**
  - `"我不知道"` (*"I don't know"*) → `"明天去吃饭"` (*"Go eat tomorrow"*) → **`False` (accepted)**
  - `"おやすみ"` (*"Good night"*) → `"全然違うよ"` (*"Totally different"*) → **`False` (accepted)**
  - `"行くよ"` (*"Let's go"*) → `"全然違う"` (*"Totally different"*) → **`False` (accepted)**
- **Fix:** Allow `limit = 1.0` only for a single space-delimited non-CJK word (`n_orig == 1`) **or** at most a **2-character** CJK word/name (`len(orig_toks) <= 2` and `n_new <= 2`):
  ```python
  is_cjk = bool(re.search(f"[{_CJK}]", orig_text + new_text))
  one_word = (n_orig <= 2 and n_new <= 2) if is_cjk else (len(orig_text.split()) == 1 and n_orig == 1 and n_new <= 2)
  ```
  This keeps `"Eye!" → "I!"`, `"Eight!" → "Ate!"`, `"Gimme." → "Give me."`, and `"弗雷" → "芙蕾"` passing at `0.50`, while rejecting 3–4 character CJK sentence hallucinations.

### 4.2 MEDIUM–HIGH — `MK11`'s `errors="ignore"` breaks `MK7` DTW word timing and disables `MK12` line splitting on split-UTF-8 CJK segments (`makesub.py`)
- **Where:** Patched `vd_rip_utils/makesub.py:711` (`json.loads(json_path.read_text(encoding="utf-8", errors="ignore"))`), interacting with `word_times` (`289-298`) and `split_line` (`319-322`).
- **Why it fails:** When `whisper-cli` splits a 3-byte UTF-8 CJK character (e.g. `行` = `\xe8\xa1\x8c`) across two BPE tokens (`b'{"text": " \xe8\xa1", "t_dtw": 420}'`, `b'{"text": "\x8c\xef\xbc\x81", "t_dtw": 430}'`), the segment's top-level `"text"` field still contains valid UTF-8 (`" 行！"`), whereas `errors="ignore"` silently strips `\xe8\xa1` and `\x8c` from the individual token `"text"` strings (turning them into `" "` and `"！"`):
  1. **`MK7` regression (lost DTW timestamps):** Neither `" "` nor `"！"` matches `re.search(r"\w", ...)`, so `word_times(seg)` returns **`[]`**. In our test (`offsets: 0..7000`, `" 行！"` spoken at `4.2s`), `dtw_json_to_srt` emitted the unaligned guessed window `00:00:00,000 --> 00:00:07,000` instead of `~00:00:03,900 --> 00:00:04,750`. Even in multi-word segments, stripping the first character's bytes loses the first word's `t_dtw`, shifting the subtitle start to the *second* token!
  2. **`MK12` regression (`split_line` disabled):** `"".join(t["text"] for t in tokens).strip()` is missing `"行"`, so `!= seg["text"].strip()` at `makesub.py:321` immediately aborts (`return [seg]`) on **every** multi-sentence CJK segment containing any byte-split BPE token.
- **Fix:** Reconstruct split multi-byte UTF-8 across adjacent tokens in each segment (or decode raw JSON bytes by stitching/repairing raw bytes across consecutive `"text": "..."` token entries—or at minimum decode raw bytes with `errors="replace"` (`\ufffd`), merge adjacent tokens containing `\ufffd` by re-encoding/reassembling from `seg["text"]`, or treat `\ufffd` as a word character for `t_dtw` and align token spans against `seg["text"]`). Note that stitching raw non-ASCII bytes across consecutive token `"text": "..."` literals in the raw JSON `bytes` buffer is ~15 lines of Python and restores exact characters + exact `t_dtw` for both `word_times` and `split_line`.

### 4.3 MEDIUM — `MK8`, `MK9`, `MK10`, and `MK12` assume space-delimited words and ASCII sentence punctuation, failing on Japanese and Chinese (`makesub.py`)
- **Where:** Patched `vd_rip_utils/makesub.py`:
  1. **`MK12` (`split_line`, lines `325-339`):** Starts a new word only when `str(t["text"]).startswith(" ")` and checks `sentence_ends` only for `(".", "?", "!")`. Because Japanese and Chinese do not put spaces between words or sentences and end sentences with `"。"`, `"？"`, `"！"`, a 14-second Japanese segment with three sentences separated by 4-second pauses (`" 行くよ。ちょっと待って。危ないよ。"`) produces `len(words) == 1` and **never splits (`len(split_line(seg)) == 1`)**.
  2. **`MK10` (`stuck_passages` line `375` & loop deduplicator line `492`):** `stuck_passages` requires `len(words[i]) >= 3` where `words = re.findall(r"\w+", ...)`, and the post-retry loop filter requires `len(run[0][2].split()) >= 3`. On an unspaced Japanese or Chinese sentence repeated 10× every second (e.g. `" どうしたの？"` × 10), `re.findall(r"\w+", ...)` has length `1` and `.split()` has length `1`, so **`stuck_passages` returns `[]` and all 10 duplicate cues survive**.
  3. **`MK8` / `MK9` (`dtw_json_to_srt`, lines `453, 466, 470`):** `len(orig_txt.split())` treats a 25-character Japanese/Chinese sentence as `1` word for `thin` (`<= 6`), lingering end-time trimming (`first + len(...) * 0.3`), and `min_dur` (`len(...) * 0.22`).
- **Fix:** Share the `_CJK`-aware `_words()` tokenizer between `common.py`, `srt_proofread.py`, and `makesub.py`; in `split_line`, start a new word boundary on CJK tokens (or after CJK punctuation `"。？！…"`) as well as leading `" "`, and include `"。？！…"` (plus closing CJK brackets `"」』）"`) in `sentence_ends`.

### 4.4 LOW–MEDIUM — `settle_strays` tie-breaking drops the first half of a `<= 10`-word cue across an `> 8s` dramatic pause (`makesub.py`)
- **Where:** Patched `vd_rip_utils/makesub.py:310-315`:
  ```python
  if len(times) <= 10:
      parts = [times[:1]]
      for earlier, later in zip(times, times[1:]):
          if later - earlier > 8:
              parts.append([])
          parts[-1].append(later)
      times = max(reversed(parts), key=len)
  ```
- **Reproduced result:** For a 6-word line with 3 words at `[1.0, 1.3, 1.6]`, an `8.6s` dramatic pause (no sentence-ending period, so `split_line` keeps it as one cue for `<= SHORT_LINE`), and 3 words at `[10.2, 10.5, 10.8]`, `settle_strays(..., 0.8, 11.0)` returns **`[10.2, 10.5, 10.8]`**, shifting the subtitle's appearance to `9.9s`—**8.9 seconds after the first 3 words were spoken**.
- **Fix:** Only discard an early cluster before an `> 8s` gap when it is clearly a small stray outlier (e.g. `len(best) >= 2 * len(first_cluster)` or `len(first_cluster) <= 2 < len(later_cluster)`), or let `split_line` split even `<= SHORT_LINE` cues whenever an internal pause exceeds `4–5s`.

### 4.5 MEDIUM — Two remaining `scan_cues` edge cases in `common.py` (`SRT1` / `SRT2` / `SRT5`)
- **Where:** Patched `vd_rip_utils/common.py:128-158`:
  1. **Silent deletion of numeric dialogue when an indexed cue is followed by an unindexed cue without a blank line:**
     Line `148` tests `(number is not None and (following == number + 1 or limit - end <= gap))`. Because a standard indexed cue (`1\n00:00:01,000 --> ...`) has `gap = 0`, `limit - end <= gap` (`0 <= 0`) is **`True`** whenever the next timestamp immediately follows a numeric dialogue line with no blank line!
     - Reproduced: `"1\n00:00:01,000 --> 00:00:02,000\n1984\n00:00:03,000 --> 00:00:04,000\nTwo\n"` parses as `[(1, ''), (2, 'Two')]` (**`"1984"` is deleted**).
     - Reproduced: `"1\n00:00:01,000 --> 00:00:02,000\nRoom\n2\n00:00:03,000 --> 00:00:04,000\nNext\n"` parses as `[(1, 'Room'), (2, 'Next')]` (**`"2"` is deleted**).
     - **Fix:** `limit - end <= gap` was meant for cues with a *positive* blank-line gap (`gap > 0`) after their index (`1\n\n00:00:...`); change `limit - end <= gap` to `gap > 0 and limit - end == gap` (and require `not lines[end - 2].strip()` or `following == number + 1` when `gap == 0`).
  2. **False-positive `unreadable timestamp` crash on `"10:30 --> lunch"` after an internal blank line or numeric dialogue line:**
     Line `131` raises `ValueError` whenever `^\ufeff?\s*\d+:\d+.*-->` follows a blank line or a decimal line—even **inside** a cue body (`"1\n00:00:01,000 --> 00:00:02,000\nSchedule:\n\n10:30 --> lunch\n\n2\n..."` or `"1\n00:00:01,000 --> 00:00:02,000\n2\n10:30 --> lunch\n\n"` both crash with `ValueError: unreadable timestamp '10:30 --> lunch'`).
     - **Fix:** Require at least *two* colon-separated time fields on at least one side of `-->` (`\d+:\d+:\d+.*-->|-->\s*\d+:\d+:\d+`)—or a malformed fractional separator—before declaring a `-->` line an unreadable SRT timestamp rather than `"10:30 --> lunch"` dialogue.

### 4.6 LOW–MEDIUM — `extract_json_object` fails on `[` in leading prose, and `_normalize_edit_list` accepts empty-list API error objects (`srt_proofread.py`)
- **Where:** Patched `vd_rip_utils/srt_proofread.py:298-338`:
  1. **Leading `[` in prose before a bare JSON array:** `s[max(s.find("["), 0) : s.rfind("]") + 1]` grabs from the *first* `[` in prose. Reproduced: `'Checked cues [1..60]:\n[{"id": 1, "text": "A"}, {"id": 2, "text": "B"}]'` and `'Checked cues [1..60]:\n[]'` both raise `ValueError: Model did not return a valid JSON object`. Scanning `[` / `{` offsets with `json.JSONDecoder().raw_decode` solves this cleanly.
  2. **Vacuous `all(...)` on empty list in error dicts:** In `_normalize_edit_list`, `all(isinstance(item, dict) and "id" in item for item in value)` evaluates to **`True` whenever `value == []`**. Reproduced: `'{"data": [], "error": "rate limit exceeded"}'` returns `{'edits': []}` instead of raising `ValueError`. Require `bool(value)` (or no `"error"` / `"errors"` key on unknown dict wrappers) when matching unlabelled lists.

### 4.7 MEDIUM — `BEN15` leaves all 6 known-wrong ground-truth answers active in `gold_eval.py`
- **Where:** `benchmarks/srt-proofread_performance/gold_eval.py` vs. `season1-report.md:42-57` and `proofs/test_docs_and_benchmark.py:139-145`.
- **Issue:** `remediation.patch` documents the 6 wrong gold answers in `season1-report.md` (and `test_BEN15` only checks `"Rin Din Din" in REPORT and "Laddie" in REPORT`), **but leaves `DIALOGUE_GOLD` in `gold_eval.py` unchanged**. Anyone running `gold_eval.py` on a new model—or regenerating `scored_results.json` for `BEN12`—will still reward `"Rin Tin Tin"` / `"Lassie"` hallucinations as `TP` and penalize accurate `"Rin Din Din"` / `"Laddie"` / `"friend"` / `"we can't"` outputs as `WRONG_FIX` or `REGRESSION`.
- **Recommendation:** Correct the 6 entries in `gold_eval.py` (optionally keeping `--gold-set v1` to reproduce the historical table in `season1-report.md`, while defaulting to the corrected `v2` gold set).

### 4.8 LOW — `BEN1` (`gold_eval.other_changes`) skips `.*` wildcard splitting when `"|" in pattern`
- **Where:** Patched `benchmarks/srt-proofread_performance/gold_eval.py:254-258`:
  ```python
  parts = [p for p in pattern.split(".*") if p]
  if len(parts) > 1 and "|" not in pattern:
  ```
- **Reproduced result:** `("E02.srt", 160)` (`r"\band\b.*old spring|\ban old spring\b"`) contains both `.*` and `|`. On `"We found a box and five golden rings near the old spring today."` → `"We found a box and SIX TOTALLY HALLUCINATED WORDS HERE old spring today."`, `other_changes` covers the entire `and ... old spring` span and returns **`0`**.
- **Fix:** Split on top-level `|` alternatives first, pick the alternative that matched `new`, and then split *that* alternative on `.*`.

---

## 5. Recommended Merge Checklist

1. Apply the targeted fixes in **Sections 2.3, 2.4, and 4.1–4.8** above to `remediation.patch` (and add regression assertions for 3–4 char CJK guardrails, split-UTF-8 CJK `word_times`/`split_line`, unspaced CJK `split_line`/`stuck_passages`, and single-season `MUX2` flat `--srt-dir`).
2. Run `chmod -R go-w` on the main repository checkout to clear the 148 world-writable paths noted in `REVIEW.md` Section 10.
3. Re-run `gold_eval.py` against the raw benchmark runs on disk to populate `BEN12`'s per-cue `verdicts` (and, if desired, publish both historical `v1` and `BEN15`-corrected `v2` scores in `scored_results.json`).
