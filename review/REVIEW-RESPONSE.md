# Defensive Evaluation of `REVIEW.md`, `EPISODES.md`, `proofs/`, and `remediation.patch` (Re-Review: Round 4, Commit `eb3f188`)

Re-evaluated on 2026-12-28 against baseline commit `25c5bc8` and Round 4 commit `eb3f188` on `worktree-exhaustive-review` (`REVIEW.md`, `EPISODES.md`, `run_proofs.py`, `proofs/`, and the 6,024-line `remediation.patch` across 26 files).

- **Baseline verification (`25c5bc8`):** All **83 automated proofs** run cleanly (`83 REPRODUCED`, `0 BROKEN`).
- **Patched verification (`25c5bc8` + Round 4 `remediation.patch`):** Applies cleanly across all 26 files (`24` modified + `bench_common.py` and `gold_transcript.sha256.json`), achieves **`83 FIXED` (100% of automated proofs, including `BEN12`)**, and passes all **30 unit tests** (`18` original + `12` new) in `tests/test_vd_rip_utils.py` (`OK`).
- **Independent statistical & verdict verification (`scored_results.json`):** All **6,569 exported per-cue verdicts** across the 60 benchmark runs were independently summed and permutation-tested (20,000 trials):
  - **0 mismatches** between the 6,569 per-cue verdicts and the published `d_tp`, `d_wrong`, `d_polish`, `d_reg`, `t_tp`, `t_wrong`, `t_polish`, `t_reg`, and F1 totals across all 60 runs.
  - All six `BEN15` wrong-answer reward counts reproduce (`E02:179` 55/60, `E07:58` 35/60, `E11:84` 15/60, `E16:222` 13/60 on the wrong branch of 21 total `TP`s, `E02:164` 5/60, `E01:60` 4/60).
  - Every paired permutation p-value cited in `REVIEW.md` and `season1-report.md` reproduces to two decimal places (`BEN5`: **9 of 11** frontier steps have `p > 0.05`; `neon@xhigh` vs. `carbon@high` `p = 0.172`, vs. `astra@xhigh` `p = 0.181`; `BEN4` Pass-2 `full` vs. single-pass: `astra@xhigh` `p = 0.847`, `opus@max` `p = 0.786`, `wonder@xhigh` `p = 0.365`).

---

## Executive Verdict

1. **Ready for merge after one targeted 4-line fix (`LLM6`):**
   Round 4 (`eb3f188`) resolved all 10 defects flagged in the Round 2/3 version of `REVIEW-RESPONSE.md`—and went beyond our recommendations in several places (expanding unspaced-script support to Thai, Lao, Burmese, and Khmer; allowing CJK name repairs when the repaired name also appears in a neighboring cue; exporting all 6,569 per-cue verdicts and SHA-256 transcript checksums; and switching `gold_eval.py` to the corrected 109-cue dialogue gold set by default while preserving `--published-gold`).
2. **One remaining medium-severity bug in Round 4 (`LLM6` / `extract_json_object`):**
   Adversarial testing uncovered **one genuine bug** introduced in Round 4's `extract_json_object` prose-scanning loop (`vd_rip_utils/srt_proofread.py:338-353`): if a model wraps a valid JSON answer in prose whose leading or trailing text contains an illustrative brace/bracket snippet matching `JSON_START_RE` (e.g., ```` ```json\n{"edits": [{"id": 1, "text": "Oh, Velma!"}]}\n```\nNote: schema uses {"id": 1, "text": ...}. ````), `extract_json_object` hits `JSONDecodeError` on the prose snippet, **discards the already-parsed valid JSON answer**, and—when the snippet mentions `"id": 1`—causes `_ask_until_covered` to falsely lock Cue #1 as a recitation-filter hit and exit `0` with Cue #1 unfixed. A 4-line fix is given in Section 2.1 below.
3. **Three optional low-severity polish items** (`read_whisper_json` `\0` / interleaved `[_...]` token guard, `muxsub` case-insensitive repeated-stem check + `"vts"` in `GENERIC_WORDS`, and `docs/alignment-deep-dive.md:16` spectrogram frame wording) are noted in Section 2.2.

| Triage Category (All 84 Findings) | Count | Finding IDs |
|---|---:|---|
| **Accept finding & Round 4 fix as-is** | **83** | `SRT1`, `SRT2`, `SRT3`, `SRT4`, `SRT5`, `SRT6`, `PATCH1`, `PATCH2`, `PATCH3`, `PATCH4`, `D2P1`, `D2P2`, `DATA1`, `DATA2`, `DATA3`, `DATA4`, `UX1`, `RPT1`, `LLM1`, `LLM2`, `LLM3`, `LLM4`, `LLM5`, `LLM7`, `LLM8`, `LLM9`, `LLM10`, `LLM11`, `GUARD1`, `GUARD2`, `SEC1`, `SEC2`, `SEC3`, `SEC4`, `SEC5`, `CTX1`, `CTX2`, `TEST1`, `TEST2`, `MK1`, `MK2`, `MK3`, `MK4`, `MK5`, `MK6`, `MK7`, `MK8`, `MK9`, `MK10`, `MK11`, `MK12`, `MUX1`, `MUX2`, `MUX3`, `MUX4`, `MUX5`, `MUX6`, `MUX7`, `MUX8`, `MUX9`, `MUX10`, `MUX11`, `MUX12`, `DOC1`, `DOC2`, `DOC3`, `DOC4`, `DOC5`, `BEN1`, `BEN2`, `BEN3`, `BEN4`, `BEN5`, `BEN6`, `BEN7`, `BEN8`, `BEN9`, `BEN10`, `BEN11`, `BEN12`, `BEN13`, `BEN14`, `BEN15` |
| **Accept finding, apply 4-line prose-loop fix** | **1** | `LLM6` (`extract_json_object` in `vd_rip_utils/srt_proofread.py`) |
| **Total** | **84** | *(Plus optional Section 2.2 polish items and `chmod -R go-w` on the main checkout)* |

---

## 1. Round 4 Verification: All 10 Round 2/3 Issues Confirmed Resolved

1. **`GUARD1` + `GUARD2` short CJK clauses & non-space scripts (`common.py`, `srt_proofread.py`):**
   - Added `UNSPACED` (covering CJK, kana, Thai, Lao, Burmese, and Khmer) with shared `word_tokens` and `count_words`.
   - Restricted `one_word` to `n_orig <= (2 if unspaced else 1) and n_new <= 2`, keeping 1–2 character homophone/name fixes (`"Eye!" → "I!"`, `"弗雷" → "芙蕾"`, `"はい！" → "ねえ！"`) working at `0.50` while rejecting 3–4 character CJK/Thai sentence rewrites (`"我不知道" → "明天去吃饭"`, `"行くよ" → "全然違う"`, `"คุณอยู่ที่ไหน" → "ฉันไม่รู้เลย"`).
   - Scaled the neighbour-copy length-growth threshold to `len(orig_toks) + run - 1` (`+ 4` chars for `UNSPACED`, `+ 2` words for spaced scripts) so repairing `"行こう、スクビ" → "行こう、スクービー"` is no longer rejected when the next cue also contains `"スクービー"`.
2. **`MK11` + `MK7` + `MK12` byte-split UTF-8 tokens (`makesub.py:read_whisper_json`):**
   - Replaced `errors="ignore"` with `errors="surrogateescape"` + `SPLIT_CHAR_RE` across `\0`-joined token strings, reassembling split 2–4 byte UTF-8 characters into the token where the character starts and preserving both exact text (so `split_line` works) and onset `t_dtw` (so `word_times` works).
3. **`MK8`–`MK12` on unspaced scripts & `< 500 ms` partial cuts (`makesub.py`):**
   - Added `begins_word` (handling small kana, prolonged sound marks, Thai/Lao dependent vowels, combining marks, and opening quotes `「『（“`), `columns` (East Asian width `WF` = 2 columns), and `SENTENCE_END_RE` (`[.?!…。？！｡؟۔।]` + closing quotes/brackets), and wired `word_tokens` / `count_words` through `split_line`, `stuck_passages`, loop collapsing, `thin`, and `new_st`/`min_dur`.
   - Changed `split_line`'s `< 500 ms` check to skip only the offending cut (`continue`) rather than aborting every cut in a long block.
4. **`settle_strays` / `split_line` `> 8s` pause handling (`makesub.py`):**
   - Added `is_speech` (`>= 3` words spread over time): `split_line` now divides two real-speech halves separated by `> 8s` even without sentence-ending punctuation, and `settle_strays` picks `next(filter(is_speech, parts), ...)` before falling back to `max(reversed(parts), key=len)`.
5. **`scan_cues` numeric dialogue & `"10:30 --> lunch"` (`common.py`):**
   - `BROKEN_TIMESTAMP_RE` now distinguishes damaged timestamps from spoken ranges like `"10:30 --> lunch"` after internal blank lines, and `number < following < number + 10` preserves single-line spoken years like `"1984"` before an unindexed cue. (Claude's pushback on `"Room\n2"` immediately above an unindexed timestamp with no blank line is fair: without a blank line, `2` after cue `1` is genuinely ambiguous with Cue #2's index.)
6. **`MUX2` single-season flat `--srt-dir` (`muxsub.py`):**
   - Added `is_generic_name` + `srt_choice_note`, refusing generic episode/disc names (`E01`, `1`, `Episode 12`, `title_t00`, `A1_t03`, `Disc 1 Title 2`, `第1話`) in flat `--srt-dir` even when only a single season folder is scanned, while permitting distinctive stems (`S02E03`) with an explicit `note: used ...` line.
7. **`_items_of` empty-list error dicts (`srt_proofread.py`):**
   - Fixed: `{"data": [], "error": "rate limit"}` and `{"edits": [], "errors": ["rate limit"]}` now raise `ValueError` instead of counting as 0 edits.
8. **`BEN15` default gold answers (`gold_eval.py`):**
   - Fixed: `DIALOGUE_GOLD` now uses the 6 corrected answers by default (109 dialogue errors, treating edits to the 2 already-correct Whisper cues `E02:164` and `E11:84` as regressions), while `--published-gold` reproduces the published tables.
9. **`BEN1` top-level `|` + `.*` (`gold_eval.py`):**
   - Fixed via `alternatives(pattern)` splitting top-level `|` branches before `.*` gap exclusion.
10. **`BEN5` count sync & `BEN12` verdicts (`REVIEW.md`, `scored_results.json`, `gold_transcript.sha256.json`):**
    - Both `"7 of 10"` and `"9 of 11"` are explained clearly in `REVIEW.md:783-787`, and all 6,569 per-cue verdicts + transcript SHA-256 hashes are now included and verified by `TestBenchmarkData`.

---

## 2. Remaining Bug & Minor Polish Notes in Round 4

### 2.1 MEDIUM — `extract_json_object` discards already-parsed valid JSON (and can falsely lock cues) when surrounding prose contains brace/bracket snippets (`LLM6`, `vd_rip_utils/srt_proofread.py:338-353`)

- **Mechanism:**
  ```python
  while start := JSON_START_RE.search(s, pos):
      rest = s[start.start() :]
      try:
          answer, length = json.JSONDecoder().raw_decode(rest)
      except json.JSONDecodeError:
          salvaged = None if found else _salvage_truncated_array(rest, salvage_key, req_keys)
          if salvaged is None:
              raise ValueError(f"{INVALID_JSON}: {rest[:200]!r}") from None
          return salvaged
  ```
  Whenever a model wraps a valid JSON answer in prose containing an illustrative or malformed snippet that matches `JSON_START_RE` (`\{\s*["}]|\[\s*[{\]]`), `raw_decode` raises `JSONDecodeError` and aborts immediately instead of advancing `pos`:
  1. **Trailing prose throws away a valid answer in `found` (and silently drops edits if `"id": <N>` appears in the note):**
     Reproduced end-to-end via `srt_proofread.main`:
     - Model response 1: ```` ```json\n{"edits": [{"id": 1, "text": "Oh, Velma!", "reason": "typo"}]}\n```\nNote: schema uses {"id": 1, "text": ...}. ```` (`finish_reason="stop"`)
     - Match 1 parses `{"edits": [{"id": 1, "text": "Oh, Velma!", ...}]}` into `found`.
     - Match 2 hits `{"id": 1, "text": ...}` in the trailing note, fails `raw_decode`, sets `salvaged = None` because `found` is non-empty, and raises `ValueError("Model did not return a valid JSON object: '{\"id\": 1, ...'")`.
     - `_ask_until_covered` sees `_damaged_cue_id(exc) == 1`, prints `Warning: response truncated mid-edit on cue #1 (likely provider recitation/content filter); cue #1 is not checked`, **discards the valid `"Oh, Velma!"` edit, and exits `0` leaving `"Oh, Belma!"` unfixed**.
  2. **Leading prose before `[]` or a bare list fails the chunk:**
     Reproduced on `'Note {"Belma" -> "Velma"}:\n[]'` and `'Note {"Belma" -> "Velma"}:\n[{"id": 1, "text": "Oh, Velma!"}]'` — both raise `ValueError: Model did not return a valid JSON object` on `{"Belma"` instead of scanning ahead to the valid JSON array.
- **Recommended fix:** Record failed `start.start()` offsets and keep scanning (`pos = start.start() + 1`); only attempt `_salvage_truncated_array` (or raise `INVALID_JSON`) **after** the loop finishes with `not found`:
  ```python
  failed: list[int] = []
  while start := JSON_START_RE.search(s, pos):
      rest = s[start.start() :]
      try:
          answer, length = json.JSONDecoder().raw_decode(rest)
      except json.JSONDecodeError:
          failed.append(start.start())
          pos = start.start() + 1
          continue
      pos = start.start() + length
      items = _items_of(answer, salvage_key)
      if items is not None and items not in found:  # some models repeat their answer
          found.append(items)
  if not found and failed:
      for at in failed:
          if salvaged := _salvage_truncated_array(s[at:], salvage_key, req_keys):
              return salvaged
      raise ValueError(f"{INVALID_JSON}: {s[failed[0]:][:200]!r}")
  ```

### 2.2 LOW — Three Optional Polish Tweaks

1. **`read_whisper_json` (`vd_rip_utils/makesub.py:314-326`):** Joins token strings with `"\0"` and stitches split UTF-8 surrogates across adjacent tokens. Stripping any literal `"\0"` from individual token texts beforehand (so `.split("\0")` can never shift `zip(tokens, ...)` alignment) and skipping `[_...]` special tokens during surrogate stitching makes this helper completely airtight.
2. **`muxsub.py` stem case-folding & DVD `VTS_01_1` (`vd_rip_utils/muxsub.py:52, 441-443`):** Using `vid.stem.lower()` in `folders_by_stem` / `repeated` (so `S1/pilot.mkv` and `S2/Pilot.mkv` are recognized as repeated) and adding `"vts"` to `GENERIC_WORDS` (for raw DVD `VTS_01_1` stems) closes two minor naming edge cases.
3. **`docs/alignment-deep-dive.md:16`:** Since `remediation.patch` already edits `docs/alignment-deep-dive.md`, line 16 can be updated directly (`3,000 frames at 10 ms per frame, downsampled by the audio encoder to 1,500 frames at 20 ms`) rather than leaving it listed as unfixed in `REVIEW.md` Section 10.
