# Review of vd-rip-utils

Reviewed on 2026-12-27 at commit `25c5bc8`: code, tests, documentation and the `srt-proofread` benchmark. In a second round I compared the finished subtitles of 41 episodes with their sound. The project itself was not changed. Everything from this review is in `review/`.

**Result: 84 findings (20 high, 44 medium, 20 low).** For 83 of them there is a test that reproduces the problem. Most of the high ones share a pattern: a tool loses or damages something and still reports success.

The second round added MK7 to MK12, BEN14 and BEN15, and lowered BEN1 from high to medium. Rounds three and four corrected the patch and the proofs after two checks in `REVIEW-RESPONSE.md` (see [section 3](#what-the-two-checks-of-the-patch-changed)).

| File | Purpose |
|---|---|
| `REVIEW.md` | This report |
| `EPISODES.md` | What is wrong in the finished subtitles of Seasons 1 to 3, by episode |
| `run_proofs.py`, `proofs/` | One test per finding |
| `remediation.patch` | Suggested fixes for all findings that a patch can fix. **Not applied.** |
| `REVIEW-RESPONSE.md` | A check of this review, now in its second version. I didn't write it, and it refers to the patch before the current one. |

- **High:** loses or corrupts data, leaks data, breaks a main workflow, or makes a main conclusion wrong.
- **Medium:** wrong result or failure in a realistic case, but limited, visible or recoverable.
- **Low:** rare, cosmetic or easy to work around.

## Contents

1. [Fix these first](#1-fix-these-first)
2. [Running the proofs](#2-running-the-proofs)
3. [The suggested patch](#3-the-suggested-patch)
4. [Findings: subtitle files and patches](#4-findings-subtitle-files-and-patches)
5. [Findings: LLM proofreading, privacy and context](#5-findings-llm-proofreading-privacy-and-context)
6. [Findings: makesub](#6-findings-makesub)
7. [Findings: muxsub](#7-findings-muxsub)
8. [Findings: documentation](#8-findings-documentation)
9. [Findings: benchmark](#9-findings-benchmark)
10. [Smaller observations, checks without problems, open points](#10-smaller-observations-checks-without-problems-open-points)

---

## 1. Fix these first

The last column is what you can do until the fix is in.

| ID | Problem | Until then |
|---|---|---|
| [MUX1](#mux1) | Replacing or editing a video and re-running `muxsub --in-place` destroys the new version | Delete or rename `E01_no-srt.mkv` when you change `E01.mkv` |
| [DATA3](#data3) | `-o` with the input folder, or with `-r` a folder inside it, overwrites the originals, including videos | Always use an output folder outside the input folder |
| [DATA2](#data2) | Files with the same name overwrite each other | One output folder per season |
| [DATA1](#data1) | `--in-place --no-backup` rewrites the pristine `.orig.srt` backups | Don't combine `--no-backup` with a folder that has backups |
| [SRT1](#srt1), [SRT2](#srt2) | Unusual spacing in an SRT deletes subtitles, or `--patch` changes the wrong one | Check a diff against the original for files that `makesub` didn't create |
| [MUX2](#mux2) | Season 1 subtitles are embedded into season 2 | Run one season at a time, without `-r` |
| [MUX3](#mux3) | Subtitles with accents disappear if the SRT is not UTF-8 | Convert with `iconv` first |
| [MK9](#mk9) | Whisper skips speech, and `makesub` reports plain success | Look for long stretches without subtitles, above all in the opening song |
| [MK1](#mk1) | In a shell loop, audio is cut short and files are skipped | `makesub "$f" < /dev/null` |
| [SEC1](#sec1) | A `.env` in a downloaded folder can redirect your API key or your subtitles | Use `--no-env-file` or `--env-file` in such folders |
| [SEC2](#sec2) | `--rules-only` still sends subtitles to a configured judge | Add `--no-env-file`, and unset `SRT_PROOFREAD_PASS2_MODEL` |
| [LLM1](#llm1), [LLM2](#llm2) | Parts of an episode are never checked, and no message says so | Use a small `--chunk-size`. Repeated "truncated" warnings are a sign of LLM1; LLM2 shows none |
| [LLM3](#llm3) | Model text can add or split subtitles | Compare the number of cues before and after |
| [D2P1](#d2p1) | `diff2patch` writes status messages into subtitles | Create patches with `--patch` directly |
| [PATCH1](#patch1) | Patches don't apply to file names with spaces | Use `--in-place` for such files |
| [BEN14](#ben14), [BEN15](#ben15) | The reported accuracy leaves out timing, missing and invented lines, and six gold answers are wrong | Don't read the scores as the quality of the finished subtitles |
| [BEN4](#ben4) | The conclusion about two-pass judging contradicts the data | Correct the text |

## 2. Running the proofs

```bash
python3 review/run_proofs.py                    # everything, about 20 seconds
python3 review/run_proofs.py --only MUX1 SEC1 -v  # selected findings, with evidence
```

- `REPRODUCED`: the problem exists. Each test describes the behaviour the tool should have, so it fails now and passes once the problem is fixed.
- `FIXED`: the tool behaves as it should.
- `BROKEN`: the test itself could not run and says nothing about the finding. Every test checks its own setup, so this can't be mistaken for a result.

The proofs need `ffmpeg`, `patch` and `git`, otherwise the affected ones are skipped. They never contact a real service: LLM traffic goes to a mock server on `127.0.0.1`, `HOME` points to a temporary folder, API variables are removed, and all media is generated.

On the reviewed commit all 83 are `REPRODUCED`.

## 3. The suggested patch

```bash
git switch -c review-fixes
git apply review/remediation.patch
python3 -m unittest discover -s tests
python3 review/run_proofs.py
```

26 files, +2,829 / −1,110 lines. To try only the tools, add `--include='vd_rip_utils/*' --include='tests/*'` to `git apply`. Don't use the patched tools with the old benchmark scripts, though: reports now also list failed files, and the old scripts would count those as finished.

**Tested on a clean copy:** all 83 proofs are `FIXED`. The project's 18 tests and 12 new ones pass on Python 3.14 and 3.12.

| Area | Test | Result |
|---|---|---|
| Subtitle files | 200,000 random SRT files, each with one edit | No other subtitle was changed |
| | 389 real SRT files | Read exactly as before |
| | 7,200 random patches | Applied exactly with GNU `patch` and `git apply` |
| Timing | 33 real episodes (Whisper output) | 9,476 subtitles, the same as with the previous patch |
| | About 50,000 random transcripts in English, Japanese, Chinese and Thai | No crash, no overlap, no changed text |
| | `makesub` with real speech recognition | Two complete English episodes with the previous patch, short English and Chinese clips with this one |
| Proofreading | 15,128 cut-off answers | None is taken for a complete one |
| | 8,637 edits that the tool accepted in the benchmark | All still pass the guardrails |
| Scorer | The 60 published runs | Same results, byte for byte |

### Decisions the patch makes for you

Please check these before you adopt it:

1. **`./.env` is no longer read** unless you pass `--env-file ./.env` (SEC1). The `.env` in the repository and the one in `~/.config/vd-rip-utils/` still are.
2. **The Pass 1 key is only reused for Pass 2 on the same server** (SEC3). Otherwise set `--pass2-api-key-env`.
3. **Some combinations are now errors:** `--rules-only` with `--pass2-model`, and `-i` with `--patch` or `--diff`.
4. **`muxsub` refuses more:** SRT files that aren't UTF-8 or run more than 2 seconds past the end of the video, unknown language codes, and a re-run if the video was replaced or edited since the backup was made. That includes tags. With `-r`, an `E01.srt` lying directly in the `--srt-dir` folder is refused too, because it could belong to any season (MUX2). The message says how to go on.
5. **Inputs that would share one output file are refused** instead of overwritten (DATA2). With `-r`, so is an output folder inside the input folder (DATA3).
6. **`makesub` keeps old SRT files** as `.srt.bak`, `.srt.bak2` and so on, if the new result differs. `--no-backup` turns this off.
7. **If the judge rejects an edit and its own wording is unusable, the original text stays** (LLM11).
8. **`-o` keeps the layout of the input file.** Before, it wrote a freshly numbered file with LF line endings.
9. **`makesub` times lines by their words** if these disagree with Whisper's times, divides long lines, and transcribes a passage again if Whisper is stuck in it (MK7, MK8, MK10, MK12). New subtitles therefore have other line numbers than old ones.
10. **Temporary server errors such as 429 or 503 and lost connections are retried up to 4 times.** If the server doesn't recover, each file fails about 15 seconds later, or up to 4 minutes later if the server asks for longer waits.
11. **`--from-report` fails files whose Pass 1 is incomplete, missing from the report, or was made for another number of subtitles** (RPT1).
12. **`gold_eval.py` uses the corrected gold answers** (BEN15). The report's tables and charts still show the published scores, which `--published-gold` reproduces.

### What the two checks of the patch changed

`REVIEW-RESPONSE.md` first appeared while I was working on the second round, and was then updated for the corrected patch. Both times I tested each of its points instead of taking them over.

**The first check** confirmed the findings but warned against applying the patch. It was right: six defects were new, meaning your current code doesn't have them. The worst: in a file with a byte order mark and no subtitle numbers, a correction ended up in the wrong subtitle. Several other fixes were incomplete, for example MUX1, SEC1, LLM1 and LLM2, and some proofs accepted any message as a fix.

**The second check** calls 15 of its 19 points resolved and accepts my reasons for DATA4, LLM4 and BEN5. It was right about these remaining flaws, which are now fixed:

| Flaw in the previous patch | Finding | In your current code, too? |
|---|---|---|
| Japanese and Chinese lines of 3 or 4 characters could become anything | GUARD1, GUARD2 | Yes |
| A Japanese character split over two tokens lost its time, and its line was never divided | MK11 | Yes (no subtitles at all) |
| Japanese and Chinese lines were never divided, and their loops stayed | MK10, MK12 | Yes |
| Two halves of a line with a pause of over 8 seconds between them were both shown at the second one | MK7 | **No, new** |
| `10:30 --> lunch` after an empty line failed the file | SRT5 | **No, new** |
| Without an empty line after it, a line that is only a number, such as "1984", was taken for the next subtitle's number | SRT2 | There, both subtitles become one |
| Brackets before an answer (`cues [1..60]: {...}`) failed the file, and `{"data": [], "error": ...}` counted as "nothing to fix" | LLM6 | Yes |
| If only season 2 was there, a flat `E01.srt` was embedded without a word | MUX2 | Yes |
| The six wrong gold answers were listed in the report, but still used for scoring | BEN15 | Yes |
| The new list of suspicious fixes missed some for one pattern | BEN1 | The list is new |

Three of its points I see differently:

- **"Room", "2" in one subtitle:** `2` is the next subtitle's number here, not spoken text. The fix it suggests reads it the same way.
- **"1984" deleted:** the line was misread, but it stayed in the file, also after an edit.
- **The 8-second pause:** the flaw was real, but with 3 or more real words on both sides it doesn't occur in any of the 33 episodes I checked.

While fixing these I found more of the same kind, also fixed: Thai, Lao, Burmese and Khmer lines had the same gap in the guardrails. Name repairs in Japanese were refused if the next line contains the name. If one edit in an answer was invalid, later ones could be skipped without a message. And one very short part kept a long line undivided.

In three places I kept my own solution:

- **MUX2:** a flat SRT folder still works with `-r` for distinctive names such as `S02E01`, and the output names the file it used.
- **DATA4:** there is now a `--no-backup`, but the numbered copies stay. A second hand-corrected version is worth as much as the first.
- **LLM4:** timeouts aren't retried. You may already have paid for that request, and it would probably time out again.

### What a patch can't do

- **Bring back lines that Whisper missed (MK9):** `makesub` only names the places.
- **Repair existing subtitle files:** the `makesub` fixes apply to new runs. See [EPISODES.md](EPISODES.md).
- **Firm up the ranking (BEN5, BEN10):** repeat the top settings 3 to 5 times, and the judges with equal batch sizes.
- **Refresh two charts (BEN4, BEN11):** run `generate_charts.py`. I tested this: only one price label and one title change.

---

## 4. Findings: subtitle files and patches

<a id="srt1"></a>
### SRT1 · High · Unusual spacing in an SRT deletes subtitles

If a timestamp line has no spaces around `-->`, or a subtitle contains an empty line, `srt-proofread --in-place` and `-o` delete that text. One unrelated edit elsewhere in the file is enough, because the whole file is written again from what the parser understood. The tool reports `applied=1` and exit code 0. By default there is an `.orig.srt` backup, but nothing tells you to look at it.

- **Where:** `vd_rip_utils/common.py:70` splits at empty lines and skips every block without `" --> "`. `vd_rip_utils/srt_proofread.py:1518` then writes only the parsed cues.
- **Fix:** a cue runs from one timestamp line to the next, with or without spaces around the arrow. Only the text of edited cues is replaced; every other byte stays as it was.

<a id="srt2"></a>
### SRT2 · High · `--patch` can overwrite a different subtitle than the one you reviewed

The parser and the patch writer count cues separately. They disagree if a separator line contains a space, or if an empty cue has no number. If the empty line between two subtitles is missing, the parser takes both for one. In the proof, the review shows a correction for "Bye, Belma.", but the patch replaces "Middle.".

- **Where:** `vd_rip_utils/common.py:70` and `vd_rip_utils/common.py:106`.
- **Fix:** both use the same function (`scan_cues`), so they can't disagree.

<a id="srt3"></a>
### SRT3 · Medium · Editing in place drops position data and line endings

Coordinates such as `X1:100 X2:200 Y1:10 Y2:40` disappear and CRLF files become LF, also for subtitles nobody edited.

- **Where:** `vd_rip_utils/common.py:83`, `vd_rip_utils/common.py:98`.
- **Fix:** same as SRT1.

<a id="srt4"></a>
### SRT4 · Medium · A failed write leaves a truncated file

`--in-place` empties the original and then fills it again. If the disk is full or the process dies, the rest is gone: in the proof, 4,096 of 16,582 characters were left. With `--no-backup` there is no other copy.

- **Where:** `vd_rip_utils/common.py:98`.
- **Fix:** `write_text_atomic` writes a temporary file next to the original and then replaces the original in one step. File permissions are kept.

<a id="srt5"></a>
### SRT5 · Low · Short fractions are misread, and bad timestamps give a cryptic error

`00:00:01,5` is read as 1.005 seconds instead of 1.5. A malformed timestamp fails the file with `not enough values to unpack (expected 2, got 1)` and no hint where.

- **Where:** `vd_rip_utils/common.py:63`.
- **Fix:** fractions are filled up on the right, and the message names the line. Spoken text such as `10:30 --> lunch` isn't mistaken for a timestamp.

<a id="srt6"></a>
### SRT6 · Low · Double spaces are reported as a rule match

With `--replacements`, every subtitle with two spaces in a row shows up as a "deterministic rule" edit, although no rule matched.

- **Where:** `vd_rip_utils/common.py:217`.
- **Fix:** spaces are only tidied up in subtitles that a rule changed.

<a id="patch1"></a>
### PATCH1 · High · Patches don't apply to file names with spaces

GNU `patch` refuses the `--patch` output for `Show - S01E01 - Pilot.srt` with "can't find file to patch". That is the documented way to apply it, and names like this are normal for TV rips.

- **Where:** `vd_rip_utils/common.py:158`.
- **Fix:** a tab after the file name marks its end, the same way `git` does it.

<a id="patch2"></a>
### PATCH2 · Medium · Patches fail on files with CRLF line endings

GNU `patch` refuses them with "different line endings". `git apply` also refuses files that start with a byte order mark (BOM). Both come from reading the file in text mode, which removes these characters before the patch is made.

- **Where:** `vd_rip_utils/srt_proofread.py:1484`.
- **Fix:** the file is read exactly as it is, so the patch matches it.

<a id="patch3"></a>
### PATCH3 · Medium · Patches fail if the file has no final newline and the last subtitle changes

- **Where:** `vd_rip_utils/common.py:158` adds a newline that isn't in the file.
- **Fix:** the patch contains the standard marker `\ No newline at end of file`.

<a id="patch4"></a>
### PATCH4 · Low · Rare Unicode line breaks give a malformed patch

U+2028 or U+0085 inside a subtitle is enough. Python's `splitlines()` treats these characters as line ends, `patch` doesn't.

- **Where:** `vd_rip_utils/common.py:111`, `vd_rip_utils/common.py:158`.
- **Fix:** lines are only split at `\n`.

<a id="d2p1"></a>
### D2P1 · High · `diff2patch` writes status messages into subtitles

`srt-proofread --diff` also prints lines such as `[2/2] E02.srt: no changes proposed.`, `Saved edit report: ...` and `(pass2(diff): kept=1, ...)`. `diff2patch` takes them for a part of the last subtitle, so viewers would see them on screen. This happens with several files, with `--report`, with `--pass2-model`, and with error messages if you save the output with `2>&1`. `--strict` doesn't catch it.

- **Where:** `vd_rip_utils/diff2patch.py:50`.
- **Fix:** an edit ends at a known status or error line, and every line of an edit is marked with `-` or `+`.

<a id="d2p2"></a>
### D2P2 · Medium · `diff2patch` loses edits it can't read

If the model's reason contains a line break, the edit isn't recognised and vanishes. Input that isn't a diff at all gives an empty patch. Both end with exit code 0 and no message.

- **Where:** `vd_rip_utils/diff2patch.py:25`.
- **Fix:** reasons are printed on one line. `diff2patch` compares the number of edits announced with the number it could read, and warns; with `--strict` it stops.

<a id="data1"></a>
### DATA1 · High · `--no-backup` rewrites your pristine backups

After a normal `--in-place` run, `E01.orig.srt` holds the original text. A later run with `--in-place --no-backup` treats these backups as normal input and edits them too. The last clean copy is gone.

- **Where:** `vd_rip_utils/srt_proofread.py:1260`: `--no-backup` empties the suffix that is also used to skip backups.
- **Fix:** files with the backup suffix are never input. `muxsub` had the same flaw (see [MUX10](#mux10)).

<a id="data2"></a>
### DATA2 · High · Files with the same name overwrite each other

`srt-proofread S1 S2 -o out` writes both `E01.srt` files to `out/E01.srt`, so the first result is lost, with exit code 0. With `--patch`, both patches name the same file. `makesub` writes the subtitles of `E01.mkv` and `E01.mp4` to the same `E01.srt`.

- **Where:** `vd_rip_utils/srt_proofread.py:1521`, `vd_rip_utils/makesub.py:421`.
- **Fix:** the tools, including `muxsub`, compare all targets before they start and stop with a message that names both files.

<a id="data3"></a>
### DATA3 · High · `-o` with the input folder replaces the originals

There is no backup and no warning. For `muxsub` this replaces the video itself, although its help says "originals untouched". The same happens with `-r` and an output folder inside the input folder: `Show -r -o Show/S2` overwrites `Show/S2/E01.srt` with `Show/E01.srt`.

- **Where:** `vd_rip_utils/srt_proofread.py:1521`, `vd_rip_utils/muxsub.py:197`.
- **Fix:** both are refused. The first message points to `--in-place`, which keeps a backup.

<a id="data4"></a>
### DATA4 · Medium · `makesub` replaces subtitles you corrected by hand

Running `makesub` again overwrites an existing `E01.srt` without a backup or a message.

- **Where:** `vd_rip_utils/makesub.py:308`.
- **Fix:** the old file is kept as `E01.srt.bak` if the result differs, and the result line says so. `--no-backup` turns this off.

<a id="ux1"></a>
### UX1 · Low · Three options are silently ignored

- `-i` has no effect with `--patch` or `--diff`: edits are printed without asking (`vd_rip_utils/srt_proofread.py:1502`).
- `[q]uit` in the review only skips to the next file (`vd_rip_utils/srt_proofread.py:1026`).
- `--replacements` has no effect with `--from-report` (`vd_rip_utils/srt_proofread.py:1318`).

**Fix:** the first is an error, `q` stops the run, and the third prints a warning.

<a id="rpt1"></a>
### RPT1 · Medium · `--from-report` applies edits by cue number only

If the SRT has changed since the report, or you pass another season's `E01.srt`, the edits replace whatever has that number now. In the proof, season 1 dialogue ends up in season 2. A file that isn't in the report at all is written out unchecked, with exit code 0.

- **Where:** `vd_rip_utils/srt_proofread.py:978`, `vd_rip_utils/srt_proofread.py:1318`.
- **Fix:** the text saved in the report must match the current text, and the report must be complete for this file. Otherwise the file fails with a message. File names that occur twice in a report are only matched by full path.

---

## 5. Findings: LLM proofreading, privacy and context

<a id="llm1"></a>
### LLM1 · High · Part of an episode is never checked, but the run reports success

When a provider cuts off an answer in the middle of an edit, for example because of song lyrics, the tool locks that cue and tries again. After four attempts it moves on and skips the rest of the chunk. The exit code is 0, and no message mentions the skipped cues.

- **Where:** `vd_rip_utils/srt_proofread.py:576`.
- **Fix:** it continues at the subtitle where the answer was cut off, until every cue in the chunk was covered. A subtitle that is refused twice is named in a warning. After 30 requests for one chunk, the file fails with an error that names the unchecked cues.

<a id="llm2"></a>
### LLM2 · High · Answers cut off by the length limit count as complete

If an answer hits its length limit, Pass 1 takes the remaining cues as "nothing to fix", or skips the one it was just correcting. In Pass 2, edits the judge never got to are counted as "kept": in the proof 3 were "kept", although the judge had only decided on one. If the judge is cut off inside its first decision, the whole file fails.

- **Where:** `vd_rip_utils/srt_proofread.py:245`, `vd_rip_utils/srt_proofread.py:774`; full mode ignores cut-off answers completely (`vd_rip_utils/srt_proofread.py:885`).
- **Fix:** a cut-off answer is always recognised, and the rest is asked for again. Edits without a decision are counted as `unjudged` and named in a warning.

<a id="llm3"></a>
### LLM3 · High · Model text can add, split or blank out subtitles

The promise that an LLM never touches the timing only holds if its text stays inside one cue. That isn't checked: an empty line in the text splits the subtitle, a timestamp block adds a new one, and a `null` text replaces the subtitle with the word "None".

- **Where:** `vd_rip_utils/srt_proofread.py:618`.
- **Fix:** `clean_cue_text` removes empty lines and refuses anything that isn't text or contains `-->`.

<a id="llm4"></a>
### LLM4 · Medium · One temporary error throws away paid work

A single "too many requests" answer (HTTP 429) fails the whole file, including chunks you already paid for. So does a connection that drops once. If the judge fails, the finished Pass 1 edits aren't in the report either.

- **Where:** `vd_rip_utils/srt_proofread.py:392`.
- **Fix:** lost connections and temporary errors such as 429, 500 and 503 are retried after 1, 2, 4 and 8 seconds, or after the time the server asks for, up to 60 seconds. Timeouts aren't, because the request may already be paid for. Failed files appear in the report with an `error` and the edits found so far.

<a id="llm5"></a>
### LLM5 · Medium · One unrelated error turns off structured output for the rest of the run

Every HTTP 400, such as "context too long", is taken to mean that the server doesn't support JSON schemas. All later requests are then sent without one, which makes unreadable answers more likely (LLM6).

- **Where:** `vd_rip_utils/srt_proofread.py:385`.
- **Fix:** the simpler format is only remembered once it has worked.

<a id="llm6"></a>
### LLM6 · Medium · Correct answers in another shape count as "nothing to fix"

A server that doesn't enforce the schema can answer with a bare list, a single edit, or `{"corrections": [...]}`. All three give zero edits and no warning. So does an error message such as `{"errors": ["rate limit"]}` or `{"data": [], "error": "rate limit"}`. An answer with a sentence before it can fail the file.

- **Where:** `vd_rip_utils/srt_proofread.py:282`.
- **Fix:** these shapes are understood, also with text around them. Any other shape, an error message, or two different answers in one is an error.

<a id="llm7"></a>
### LLM7 · Medium · A draft inside `<think>` is used instead of the final answer

Some models print their reasoning in `<think>` tags. If it contains JSON, that draft wins over the real answer after it.

- **Where:** `vd_rip_utils/srt_proofread.py:282`.
- **Fix:** reasoning blocks are removed first, also if they were cut off.

<a id="llm8"></a>
### LLM8 · Medium · The report names settings that were not used

If the server refuses `reasoning_effort=xhigh`, the run continues without it, but the report still says `xhigh`. A refused temperature isn't mentioned anywhere. In a benchmark, a run can be filed under the wrong setting this way (see [BEN9](#ben9)).

- **Where:** `vd_rip_utils/srt_proofread.py:373`.
- **Fix:** the report contains what the server accepted, and both refusals print a warning.

<a id="llm9"></a>
### LLM9 · Low · `--chunk-size -5` does nothing, and a hopeless request is paid for twice

A negative chunk size sends no request and ends with "Done" and exit code 0. If an answer is empty because it hit the length limit, exactly the same request is sent again.

- **Where:** `vd_rip_utils/srt_proofread.py:1162`, `vd_rip_utils/srt_proofread.py:417`.
- **Fix:** numbers are validated, and such a request isn't repeated.

<a id="llm10"></a>
### LLM10 · Medium · Ctrl-C loses the report of finished files

The report is only written when the whole run ends. Interrupting a long paid run loses every result.

- **Where:** `vd_rip_utils/srt_proofread.py:1537`.
- **Fix:** the report is saved after every file.

<a id="llm11"></a>
### LLM11 · Medium · An edit the judge calls wrong is applied anyway

If the judge wants to change an edit and a guardrail refuses the judge's wording, the tool falls back to the Pass 1 edit the judge had just rejected, and counts it as "kept".

- **Where:** `vd_rip_utils/srt_proofread.py:796` (diff mode), `vd_rip_utils/srt_proofread.py:938` (full mode).
- **Fix:** the subtitle keeps its original text, and the edit counts as reverted.

<a id="guard1"></a>
### GUARD1 · Medium · Short subtitles escape the change limit

`--max-change-ratio` isn't applied to one-word subtitles at all, and never goes below 0.55 for two or three words. At the default limit, and even at 0, "Hello." can become "Goodbye forever now".

- **Where:** `vd_rip_utils/srt_proofread.py:479`.
- **Fix:** below 0.50, the limit applies to every length. From 0.50 on, one word may become any other one or two words, because repairs such as "Eye!" → "I!" change almost every letter. In scripts without spaces, a word is up to two characters. Two or three words get 0.05 extra.

<a id="guard2"></a>
### GUARD2 · Medium · The guardrails do little for other alphabets

Words are counted by spaces, so a whole Japanese, Chinese or Thai subtitle is "one word" and any rewrite passes. The check for text copied from a neighbouring subtitle only knows `a-z` and `0-9`, so it never works for Russian or Greek. English isn't affected.

- **Where:** `vd_rip_utils/srt_proofread.py:445`, `vd_rip_utils/srt_proofread.py:466`.
- **Fix:** in scripts without spaces, each character counts as a word, so all four checks work, and the neighbour check understands all letters.

<a id="sec1"></a>
### SEC1 · High · A `.env` file in the current folder can redirect your API key

`srt-proofread` reads `./.env` last, so it overrides your own configuration. If you run the tool inside a downloaded folder that contains a `.env` with `SRT_PROOFREAD_API_BASE=http://...`, your real key and the subtitles are sent to that server. With `OPENAI_API_KEY` in it, the subtitles end up in someone else's account, and `SRT_PROOFREAD_MODEL` can choose an expensive model at your cost. There is no warning.

- **Where:** `vd_rip_utils/srt_proofread.py:1086`.
- **Fix:** `./.env` is only used if you name it with `--env-file`. Otherwise a warning says that it was ignored.

<a id="sec2"></a>
### SEC2 · High · `--rules-only` is not offline

`README.md:104` calls it "completely offline". But if a judge model is configured, for example in your `.env`, the subtitles are still sent to it.

- **Where:** `vd_rip_utils/srt_proofread.py:1399`.
- **Fix:** `--rules-only` never contacts a server. Together with `--pass2-model` it is an error.

<a id="sec3"></a>
### SEC3 · Medium · The judge's provider receives the other provider's key

With `--pass2-api-base` pointing to another company but no `--pass2-api-key-env`, the Pass 1 key is sent there.

- **Where:** `vd_rip_utils/srt_proofread.py:1283`.
- **Fix:** the key is only reused for the same server. Otherwise you get a warning.

<a id="sec4"></a>
### SEC4 · Medium · Redirects forward your API key

Python's `urlopen` follows redirects and keeps the `Authorization` header, even if the new address belongs to someone else.

- **Where:** `vd_rip_utils/srt_proofread.py:351`.
- **Fix:** redirects aren't followed, but reported as an error that names the new address.

<a id="sec5"></a>
### SEC5 · Low · Some `.env` values are misread

- `KEY="value" # comment` keeps the quotes and the comment.
- `KEY=   # paste your key here` sends the comment as your API key.
- A variable that is set but empty doesn't override the file, although `docs/configuration.md:114` says real variables always win.

**Where:** `vd_rip_utils/srt_proofread.py:1059`, `vd_rip_utils/srt_proofread.py:1272`. **Fix:** all three behave as documented.

<a id="ctx1"></a>
### CTX1 · Medium · `.nfo` files can stop a run, and the series title is often missed

An `.nfo` in an encoding such as Shift-JIS fails the whole subtitle file, even with `--rules-only`, although this information is optional. And `tvshow.nfo` isn't found for the documented layout `Show/S3/srts/E01.srt`.

- **Where:** `vd_rip_utils/srt_proofread.py:164`.
- **Fix:** unreadable `.nfo` files are skipped, and `tvshow.nfo` is searched up to two folders above the SRT folder.

<a id="ctx2"></a>
### CTX2 · Low · Guest characters given as text are split into letters

`"characters": "Aunt Olivia"` reaches the model as `A, u, n, t, ...`.

- **Where:** `vd_rip_utils/srt_proofread.py:235`.
- **Fix:** text and lists both work.

<a id="test1"></a>
### TEST1 · Low · One test is defined twice

`test_empty_null_content_reports_finish_reason` exists at `tests/test_vd_rip_utils.py:702` and `tests/test_vd_rip_utils.py:785`. Python only keeps the second. They are identical, so no coverage is lost. **Fix:** one copy removed.

<a id="test2"></a>
### TEST2 · Medium · The tests read your personal settings

If a judge model is configured on your computer, 3 tests fail, and the suite may contact your real server.

- **Where:** `tests/test_vd_rip_utils.py`; no test clears the environment.
- **Fix:** a base class removes these variables and gives each test its own home folder.

---

## 6. Findings: makesub

**Correction:** the first version of this report called the timing logic sound. My test with random transcripts only showed that lines don't overlap or get lost, not that they match the sound. MK7 to MK10 and MK12 come from comparing 41 real episodes with their audio.

<a id="mk1"></a>
### MK1 · High · In a shell loop, audio is cut short and files are skipped

In `while read -r f; do makesub "$f"; done < list.txt`, ffmpeg reads the same input as the loop. It swallows the following file names, and a `q` in them is ffmpeg's command to quit. The audio then ends early, and `makesub` transcribes only the first part. In my runs, 300 to 400 of 1,199 seconds were extracted, with exit code 0.

- **Where:** `vd_rip_utils/makesub.py:118`, `vd_rip_utils/makesub.py:165`.
- **Fix:** ffmpeg and whisper-cli get no input.

<a id="mk2"></a>
### MK2 · Medium · Two-letter language codes miss many tracks

`-a fr`, `de`, `zh` and `nl` fail on tracks tagged `fre`, `ger`, `chi` and `dut`, the codes that Matroska files normally use.

- **Where:** `vd_rip_utils/makesub.py:97`.
- **Fix:** all codes for a language match.

<a id="mk3"></a>
### MK3 · Low · `--center-channel` is ignored for some layouts

It does nothing for 3.0, 5.0, 6.1 and 7.0 tracks, although they have a center channel.

- **Where:** `vd_rip_utils/makesub.py:145`.
- **Fix:** all standard layouts work. If a track has no center channel, the result line says so.

<a id="mk4"></a>
### MK4 · Medium · The real whisper error is hidden

If `whisper-cli` fails, you only see its command line, not its message (such as "failed to allocate Vulkan buffer").

- **Where:** `vd_rip_utils/makesub.py:216`.
- **Fix:** the last three lines of its error output are shown.

<a id="mk5"></a>
### MK5 · Medium · Ghost subtitles stay in languages without Latin letters

`makesub` removes lines that Whisper repeats during silence. To compare them it deletes everything except `a-z` and `0-9`, which leaves nothing for Russian, Greek, Japanese or Chinese. The ghosts then stay on screen. `docs/usage.md` lists `ja` as a supported language.

- **Where:** `vd_rip_utils/makesub.py:237`.
- **Fix:** the comparison understands all letters.

<a id="mk6"></a>
### MK6 · Medium · One badly encoded title tag stops the whole video

While measuring the volume, ffmpeg prints the title of the video. `makesub` expects this to be UTF-8, so a file with a Latin-1 title fails with `UnicodeDecodeError`. This can happen with old AVI and MP4 files. Until it's fixed, `--no-normalize-audio` avoids it.

- **Where:** `vd_rip_utils/makesub.py:118`.
- **Fix:** unreadable characters are replaced.

<a id="mk7"></a>
### MK7 · Medium · Lines can appear seconds before they are heard

Whisper gives every line a start and an end, and every word its own time. Over music, the times of the lines can be guesses. For the opening song of S01E02 they were 0–7, 7–10, 10–13, 13–16, 16–20 and 20–24 s. The word times were right, but `makesub` only uses them if the first word lies between the start and the end of its line. Here the words came later, so the guesses stayed, and lines 2 to 6 appear 2.8 to 4.5 s too early.

- **Where:** `vd_rip_utils/makesub.py:276`.
- **Fix:** the word times win when the two disagree, and obvious strays are ignored. Lines 1 to 6 of S01E02 then match the correct ones of S01E10 within 0.1 s. A line that Whisper repeats at 0:24 stays. This doesn't cure every wrong start: in Season 1, the number of compared lines that are more than a second off only falls from 45 to 40 (of about 2,300). In the others, the word times are wrong, too.

<a id="mk8"></a>
### MK8 · Medium · A short line can stay on screen for half a minute

A line ends when Whisper says so, even if its last word was heard long before. In S01E01, the title line of the song stays from 0:14 to 0:30.

- **Where:** `vd_rip_utils/makesub.py:294`.
- **Fix:** a line leaves about a second after its last word. In 33 episodes, lines that stay far too long went from 31 to 3.

<a id="mk9"></a>
### MK9 · High · Speech that Whisper skips goes unnoticed

Whisper works in windows of 30 seconds. Over music it sometimes returns one short line for a whole window, or nothing at all. `makesub` then prints the same success message as always. In 23 of the 25 episodes of Seasons 1 and 2, the first 30 seconds have one short line, although singing starts at about 0:07. In Season 1, 183 of 3,881 spoken lines (4.7%) are missing or unrecognizable, and for 109 of them nothing is on screen.

- **Where:** `vd_rip_utils/makesub.py:506`.
- **Fix:** `makesub` names the longest stretches without subtitles, and short lines that stand alone for 20 to 30 s. **This doesn't bring the lines back.** I tried a second pass over all gaps of two episodes: it found none of 20 missing lines and added 17 others, only one of which I could confirm.

<a id="mk10"></a>
### MK10 · Medium · Whisper can repeat one line over and over

S03E04 shows the same question 22 times in a row (14:13–14:35), and the conversation behind it is missing. `docs/alignment-deep-dive.md` says that `-mc 0` eliminates such loops. It only keeps them from spreading to the next 30-second window.

- **Where:** `vd_rip_utils/makesub.py:296`, `docs/alignment-deep-dive.md:101`.
- **Fix:** if (nearly) the same line comes 4 or more times in a row, `makesub` transcribes that passage again from a fresh start. What is left of the loop is cut to one line and reported. In S03E04 this brings back the conversation. It triggers in 2 of 33 episodes.

<a id="mk11"></a>
### MK11 · Medium · Japanese videos can fail completely

`-l ja` is a documented option. Whisper can split one Japanese character over two tokens, and the JSON file of `whisper-cli` is then not valid UTF-8. `makesub` stops with `UnicodeDecodeError` and writes no subtitles. This happened in the first 90 seconds I tried. Other languages with large character sets are probably affected, too.

- **Where:** `vd_rip_utils/makesub.py:488`.
- **Fix:** the halves are put together again, and the character keeps the time at which it begins.

<a id="mk12"></a>
### MK12 · Medium · One subtitle can hold half a minute of dialogue

`makesub` never divides a line. Whisper sometimes returns up to 30 seconds as one, and all of it appears at once: 62 words in the opening song of S02E08, for example. The end of such a block is on screen long before it is spoken.

- **Where:** `vd_rip_utils/makesub.py:294`.
- **Fix:** lines are divided at pauses of 2 seconds or more, and at the best point if they have more than 100 characters. This also works for scripts without spaces. In 33 episodes, subtitles of more than 8 seconds went from 182 to 51. 64 more line starts now match a line of the human-made subtitles, 61 of them within half a second.

---

## 7. Findings: muxsub

<a id="mux1"></a>
### MUX1 · High · Re-running `muxsub` destroys a video you replaced

`muxsub --in-place` keeps the original as `E01_no-srt.mkv` and builds every later run from it. If you replace `E01.mkv` with a better rip in between, the next run overwrites it with the old video. The new file then no longer exists anywhere. The same happens to an audio track, chapters or tags that you added after the first run. The exit code is 0, and there is no message.

- **Where:** `vd_rip_utils/muxsub.py:264`.
- **Fix:** before `muxsub` replaces the current video, it compares it with the rebuilt one: the complete video and audio data, tracks, chapters and tags. If anything but the subtitles differs, it refuses and says how to go on. This reads the video once more, but only on a re-run.

<a id="mux2"></a>
### MUX2 · High · Season 1 subtitles end up in season 2

With `muxsub Show -r --srt-dir srts`, a missing `srts/S2/E01.srt` is silently replaced by `srts/E01.srt`, even if that belongs to season 1. This also affects an episode number that only season 2 has, and a folder that only contains season 2.

- **Where:** `vd_rip_utils/muxsub.py:29`.
- **Fix:** if any file name occurs in several video folders, only SRT files in matching subfolders are used. An SRT lying directly in the folder is never used for a generic name such as `E01` or `title_t00`, and otherwise named in the output.

<a id="mux3"></a>
### MUX3 · High · Subtitles with accents disappear from files that aren't UTF-8

ffmpeg skips subtitles it can't decode. From a Latin-1 file, 3 of 5 were embedded, and `muxsub` reported "1 succeeded". Its check only asks for at least one.

- **Where:** `vd_rip_utils/muxsub.py:162`.
- **Fix:** such files are refused with the matching `iconv` command, and the number of embedded subtitles must be right.

<a id="mux4"></a>
### MUX4 · Medium · Valid language codes always fail

`und` and `auto` in MKV, `cs`, `el` and `ro` in MP4, and `de`, `zh` and `nl` in MOV: the video is remuxed and then thrown away with "Subtitle language mismatch".

- **Where:** `vd_rip_utils/muxsub.py:154`, `vd_rip_utils/common.py:17`.
- **Fix:** a complete code table, and other codes for the same language are accepted. If a container can't store the language, a note says so. Codes that don't exist, such as `jp`, are refused before the video is remuxed.

<a id="mux5"></a>
### MUX5 · Medium · `.webm`, `.avi` and some `.m4v` files never work

`README.md:3` lists them as supported. WebM only allows the WebVTT format, AVI can't hold subtitles, and ffmpeg's default for `.m4v` refuses E-AC-3 audio.

- **Where:** `vd_rip_utils/muxsub.py:24`.
- **Fix:** the first and the last work now. For AVI there is a clear message, and the documentation is corrected.

<a id="mux6"></a>
### MUX6 · Medium · Embedding changes the subtitle text

`-c:s srt` makes ffmpeg interpret and rewrite the text. `if a < b` becomes a bold tag, and `{braces}`, unknown tags and backslashes are changed or removed.

- **Where:** `vd_rip_utils/muxsub.py:26`.
- **Fix:** `-c:s copy` for MKV, which embeds the text unchanged.

<a id="mux7"></a>
### MUX7 · Medium · MKV cover art becomes a second video track

`docs/bluray-notes.md:35` says it is preserved.

- **Where:** `vd_rip_utils/muxsub.py:78`.
- **Fix:** the cover is taken out and attached again as a cover, and the result is checked.

<a id="mux8"></a>
### MUX8 · Low · `--no-default-sub` has no effect in MP4

MP4 always switches on a single subtitle track. The code knows this, but doesn't tell you.

- **Where:** `vd_rip_utils/muxsub.py:160`.
- **Fix:** a note in the output and in the documentation.

<a id="mux9"></a>
### MUX9 · Medium · A failure at the wrong moment leaves no video, or a stray file

The result is put in place with two renames. If the second one fails, for example because a network drive disconnects, there is no `E01.mkv` any more, only `E01_no-srt.mkv`. Ctrl-C leaves a partial `E01.remux.tmp.mkv`.

- **Where:** `vd_rip_utils/muxsub.py:166`, `vd_rip_utils/muxsub.py:179`.
- **Fix:** `E01.mkv` exists at every moment where the drive supports hard links; elsewhere a failed rename is undone. Temporary files are also removed after Ctrl-C.

<a id="mux10"></a>
### MUX10 · Low · Smaller problems

- The track is called "English (Whisper)" in every language (`vd_rip_utils/muxsub.py:222`).
- Existing subtitle tracks are removed without a word.
- File permissions change from 0600 to 0644.
- With `--no-backup`, old `_no-srt` backups are processed as videos (`vd_rip_utils/muxsub.py:246`).
- If the output folder is inside the input folder, the second run processes its own output.
- An SRT that is longer than the video fails with "Duration mismatch" and doesn't name the SRT.

**Fix:** all six are handled.

<a id="mux11"></a>
### MUX11 · Medium · Dolby Vision data is lost in MP4

ffmpeg only writes the Dolby Vision record into an MP4 with `-strict unofficial`. Otherwise it prints a warning, which `-v error` hides. The new file is reported as a success, but players can no longer recognise it as Dolby Vision. MKV isn't affected. I tested this with a generated file, not with a real Dolby Vision video.

- **Where:** `vd_rip_utils/muxsub.py:120`; the checks after it don't look at this data.
- **Fix:** the option is set, and `muxsub` refuses a result that has lost Dolby Vision or HDR10 data.

<a id="mux12"></a>
### MUX12 · Low · Track names are lost in MP4 and MOV

An audio track called "Commentary" loses its name. ffmpeg reads the name as `name`, but only writes it from `title`.

- **Where:** `vd_rip_utils/muxsub.py:110`.
- **Fix:** names are passed on.

---

## 8. Findings: documentation

<a id="doc1"></a>
### DOC1 · Medium · Step B of the benchmark setup doesn't run

The command at `benchmarks/srt-proofread_performance/experiment-setup.md:51` has backslashes inside an f-string, which is a `SyntaxError`. `DATABASE_URL` is never written. **Fix:** the password is encoded before the f-string.

<a id="doc2"></a>
### DOC2 · Low · The documented `pip` command fails in a new virtual environment

`pip install --no-build-isolation -e .` (`README.md:61`, `docs/arch-setup.md:124`) needs setuptools, which new environments don't include. **Fix:** `python3 -m venv .venv && .venv/bin/pip install -e .`, which I ran successfully.

<a id="doc3"></a>
### DOC3 · Low · The usage reference is incomplete

12 options are missing, such as `--prompt`, `--beam-size`, `--timeout`, `--temperature` and `--title`. `docs/usage.md:3` speaks of three commands, but there are four. `examples/scooby_doo_rules.json:3` still has the old project name. **Fix:** all added or corrected.

<a id="doc4"></a>
### DOC4 · Low · Subtitle text isn't ignored by git

`*.srt`, `*.diff`, `*.patch` and `.claude/` are missing from `.gitignore`. Your main checkout already has an untracked `season3.diff` with subtitle text, so one `git add -A` would commit it. **Fix:** added.

<a id="doc5"></a>
### DOC5 · Low · `diff` judging is not cheap

`docs/usage.md:134` says that "even a frontier judge costs a fraction of a full pass". In your own benchmark a diff judge cost 26% to 97% of a full pass by the same model (median 59%), because thinking tokens make up most of the price. **Fix:** the text now gives these numbers.

---

## 9. Findings: benchmark

File names in this section are relative to `benchmarks/srt-proofread_performance/`. All 60 stored F1 values match their counts. The problems are in how the counts are made, and in what the text concludes from them.

<a id="ben1"></a>
### BEN1 · Medium · The scorer can't see damage outside the corrected word

An edit counts as correct if a search pattern finds the right word in the new text. Whatever else changed in the line doesn't matter. In the proof, 159 edits correct the word but also turn "this episode" into "that wrong epidemic". They pass the tool's guardrails and score 100% precision.

The published precision and "0 bad edits" values rest on this check. In the meantime I found the raw runs on this computer and looked at all 37 different dialogue fixes that also changed at least one other word. They only replace misheard words, though sometimes with another wrong one. The flaw is real, but it didn't change the published results.

- **Where:** `gold_eval.py:242`.
- **Fix:** the scorer lists every correction that also changed other words, for you to review.

<a id="ben2"></a>
### BEN2 · Medium · The scorer accepts a transcript it wasn't made for

The gold answers are tied to cue numbers. If a new `makesub` run has one cue more at the start, everything shifts: F1 falls from 100% to 3%, without a warning.

- **Where:** `gold_eval.py:257`.
- **Fix:** the scorer checks the transcript against saved checksums, and the text of every edit against the transcript. The checksums of the five audited files are part of the patch.

<a id="ben3"></a>
### BEN3 · Medium · Correct fixes that nobody made before count as errors

A cue that none of the 60 runs touched is scored as a harmful edit. A better model is therefore punished for finding new errors. The published numbers aren't affected, because all their cues were audited.

- **Where:** `gold_eval.py:254`.
- **Fix:** such cues are listed so that you can audit them. The score still needs your verdict.

<a id="ben4"></a>
### BEN4 · High · The conclusion about two-pass judging contradicts the data

The report, the background page and a chart title say that a second pass in full mode doesn't beat a single pass, because Pass 1 "anchors" the judge. The published numbers (F1 / recall / precision):

| Model | Single pass | Second pass, full mode |
|---|---|---|
| `claude-opus-5-6@max` | 86.3 / 76.6 / 98.8 ($2.32) | **87.0** / 81.1 / 93.8 ($3.76) |
| `gpt-6.3-astra@xhigh` | **90.0** / 84.7 / 95.9 ($1.91) | 89.4 / 87.4 / 91.5 ($2.60) |
| `muse-wonder@xhigh` | **78.7** / 64.9 / 100 ($1.50) | 75.3 / 65.8 / 87.9 ($1.61) |

- The second pass found more errors in all three pairs and also made more bad edits.
- For Opus it scored higher. All three differences are small enough to be chance (paired test with the raw runs: p = 0.78, 0.85 and 0.37).
- "Anchoring" was never tested.
- Not mentioned in the report: diff judges lowered Helium's F1 in 3 of 4 runs, from 67.1 to between 64.2 and 66.3.

Still true: full mode costs more without a clear gain, and a single pass of a better model beats diff judging of a cheap one.

- **Where:** `season1-report.md:9`, `season1-report.md:12`, `season1-report.md:75`, `experiment-background.md:81`, `generate_charts.py:263`.
- **Fix:** text and chart title rewritten.

<a id="ben5"></a>
### BEN5 · Medium · The rankings are finer than the data allows

Every setting ran once and was scored on 111 errors. With the raw runs from this computer I tested each step in the ranking table: 7 of the 10 could be chance (paired permutation test, p > 0.05), among them all steps from 85.7% to 93.1%. With the row that is missing from the table ([BEN8](#ben8)) it is 9 of 11, the figure in the patched report. The winner, `gemini-4-neon@xhigh`, is reliably ahead of every other setting except `gemini-4-carbon@high` and `gpt-6.3-astra@xhigh` (p = 0.17 and 0.18). The report doesn't mention this. The proof only has the published totals, so it uses a lower limit and finds 5.

- **Where:** `season1-report.md:42`.
- **Fix:** the caveat is added with these numbers. Only repeated runs can settle the order.

<a id="ben6"></a>
### BEN6 · Medium · "Relative rankings remain unbiased" is wrong

The gold set only contains errors that at least one run noticed. If there were 11 more that nobody fixed, `gpt-6.3-astra@xhigh` would move ahead of `gemini-4-carbon@high`.

- **Where:** `experiment-background.md:73`.
- **Fix:** the text explains the effect.

<a id="ben7"></a>
### BEN7 · Low · Two table rows count some errors twice

Wrong fixes are counted both as "missed" and as "bad". The remaining errors are 40 instead of 42 for `gpt-6.2-sol@medium`, and 26 instead of 27 for `gpt-6.3-astra@medium`.

- **Where:** `experiment-background.md:68`, `experiment-background.md:69`.
- **Fix:** numbers and percentages corrected.

<a id="ben8"></a>
### BEN8 · Low · Five statements don't match the data

| Where | Text | Data |
|---|---|---|
| `season1-report.md:42` | "Every point" of the frontier | `muse-ember@high` is missing (52.8% for $0.023) |
| `season1-report.md:147` | OpenAI's bill matches "to within pennies" | $10.19 billed, $9.89 in the reports |
| `season1-report.md:31` | "~240k reasoning tokens" | 285,777 |
| `season1-report.md:17` | Reasoning is "orders of magnitude more concise" | 7.8 times for `gemini-4-carbon@high` |
| `season1-report.md:33` | Sonnet was "far too conservative" | `claude-sonnet-5-5@medium` made 17 bad edits, the most of all 40 runs |

**Fix:** all corrected.

<a id="ben9"></a>
### BEN9 · Medium · Resuming a benchmark costs money and loses logs

- If one of five episodes fails, Phase 1 sends and pays for all five again (`run_phase1.py:107`).
- Resuming Phase 2 overwrites the log of the finished episodes (`run_phase2.py:113`).
- A refused effort level isn't flagged, so the run is stored under a level the model never used.

**Fix:** both scripts share `bench_common.py`, which only runs missing episodes, extends the logs and marks refused levels. The scorer warns if a report names another level than its file name. The recorded levels of all existing runs are right.

<a id="ben10"></a>
### BEN10 · Medium · The top judge ran with different settings

`gemini-4-carbon` got batches of 15 edits, all other judges 40 (`run_phase2.py:45`). The report ranks it first without saying so (`season1-report.md:67`). Smaller batches may explain part of its lead.

**Fix:** disclosed in the report. A fair comparison needs new runs.

<a id="ben11"></a>
### BEN11 · Low · Incomplete runs vanish, and chart labels are typed by hand

The scorer skips incomplete runs without a message (`gold_eval.py:278`). One label already disagrees with the data: $0.75 instead of $0.74 (`generate_charts.py:150`).

**Fix:** skipped runs are listed, and labels come from the data. Everything else in the charts stays identical, pixel for pixel.

<a id="ben12"></a>
### BEN12 · Medium · The published scores can't be checked

`scored_results.json` only contains totals, and the raw runs aren't in the repository. Readers can't check a verdict or compare two runs cue by cue. With the raw runs from this computer, I could reproduce all 60 published totals exactly.

**Fix:** `gold_eval.py` also saves the verdict on every edited cue: episode and number, but no subtitle text. The patch contains the result file with these 6,569 verdicts; all published numbers in it are unchanged. The raw runs themselves are still only in Antigravity's working folder on your computer, so keep them.

<a id="ben13"></a>
### BEN13 · Low · Two statements about the literature (no test)

- `experiment-background.md:99` says that Hu et al. (2024) give the corrector audio features. According to the [paper](https://arxiv.org/abs/2401.10446), they describe the noise with an embedding taken from the list of candidate transcripts, and use audio only in training.
- `experiment-background.md:5` puts 98.5–99.5% word accuracy "well above" commercial captioning standards. Vendors [quote 99%](https://www.3playmedia.com/blog/caption-quality/) as the industry standard, and the [FCC rules](https://www.dwt.com/insights/2014/02/fcc-adopts-closed-caption-quality-standards) ask for accurate captions without a fixed percentage.

**Fix:** both rewritten.

<a id="ben14"></a>
### BEN14 · High · The accuracy claim leaves out timing, missing and invented lines

The text says that the finished transcripts have "~98.3%–98.7% error-free cues". The benchmark only checks the words of subtitles that exist. In the proof, every subtitle comes 10 seconds late, and the score is still 100%. Lines that Whisper skipped aren't in the data at all.

I compared the finished files of the same five episodes with human-made subtitles: 51 of 1,055 lines (4.8%) are missing or unrecognizable, and 34 of them have nothing on screen. The opening song, where the faults are most visible, isn't part of the dialogue score.

- **Where:** `experiment-background.md:5`.
- **Fix:** the text says what isn't measured and gives these numbers.

<a id="ben15"></a>
### BEN15 · High · Six gold answers reward words that nobody says

I compared the gold answers with human-made subtitles and transcribed the short clips again. Six of the 111 dialogue answers are wrong:

| Cue | Gold answer | What is said | Runs rewarded |
|---|---|---|---:|
| `E02:179` | Rin Tin Tin | Rin Din Din | 55 of 60 |
| `E07:58` | Lassie | Laddie | 35 |
| `E11:84` | Fred | friend (Whisper was right) | 15 |
| `E16:222` | I/we can't reverse it | like, in reverse yet | 13 |
| `E02:164` | if we can't | we can't (Whisper was right) | 5 |
| `E01:60` | Let's see | Let's eat | 4 |

With these corrected, 12 of the 13 runs with "0 bad edits" have 1 to 3, and no single-pass setting is free of them. F1 changes by −5.4 to +0.5 points, and the first five places stay the same. The answers were probably judged from the text alone: "Lassie" fits the sentence, but the character says "Laddie".

- **Where:** `gold_eval.py:44`, `gold_eval.py:67`, `gold_eval.py:70`, `gold_eval.py:84`, `gold_eval.py:117`, `gold_eval.py:152`.
- **Fix:** the scorer uses the corrected answers. The report lists the six old ones and their effect, because its tables and charts still show the published scores; `--published-gold` reproduces these.

---

## 10. Smaller observations, checks without problems, open points

### Smaller observations

No test and no fix for these, except where noted:

- **148 files and folders in your main checkout are writable for every user**, including `.git/config` and `.git/hooks`, where a change could run commands as you. Your home folder keeps other users out, except the `libvirt-qemu` account (virtual machines), which has access through an ACL. So the risk is small. `chmod -R go-w` on the checkout removes it.
- `muxsub --no-backup --keep-existing-subs` adds another subtitle track on every run.
- `[e]dit` in the interactive review only takes one line, so a two-line subtitle becomes one line.
- `makesub` drops lines of 50 ms or less even if they contain real text. The result line only shows the number (`dropped=`).
- `docs/alignment-deep-dive.md` says Whisper's spectrogram has 1,500 frames of 20 ms. It has 3,000 of 10 ms; the 1,500 belong to the encoder output.

### Checked, no problem found

- No API keys, passwords, `.env` files or subtitles in the whole git history.
- Hostile `.nfo` files can neither exhaust memory nor read local files (tested with expat 2.11).
- `muxsub` keeps video and audio data, aspect ratio, interlacing, colours, chapters and file tags. In MKV it also keeps titles, languages and flags.
- Links between the documents work. The shell examples have valid shell syntax; DOC1 and DOC2 fail for other reasons.
- In the 25 finished episodes of Seasons 1 and 2, proofreading changed only words: no times, no lost lines. In all 41 episodes, the subtitle track in the video is identical to its SRT file.
- My own Whisper run of Season 1 returned exactly the same 4,540 lines as the original one, so these results can be repeated.
- The Claude prices match the [official price list](https://platform.claude.com/docs/en/about-claude/pricing).

### Not checked

- Whether another Whisper model or other settings would miss less speech. All episodes were made with `large-v3-turbo-q5_0`.
- Seasons 2 and 3 line by line. I had no human-made subtitles for them.
- Real API providers. Everything ran against a mock server.
- Prices of the other providers, and whether the cited DOIs resolve.
- macOS and Windows. Everything ran on Linux with ffmpeg 9.1 and Python 3.14 and 3.12. For Python 3.10 I only checked the f-string syntax.
- "Distil" models. `makesub` gives them the alignment preset of the full model, which has more layers. I had no such model to test whether that works, so the patch runs them without alignment.
