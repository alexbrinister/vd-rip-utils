# Finished subtitles: what is wrong, and where

Checked on 2026-12-27: the 41 finished files of *Scooby-Doo, Where Are You!* in the library, Seasons 1 to 3. I only read them. Times are minutes:seconds in the video.

- **Season 1** was compared line by line with human-made subtitles.
- **Seasons 2 and 3** have nothing to compare with. I searched for patterns and transcribed doubtful lines again, so there are probably more faults than listed.
- In Seasons 1 and 2, proofreading changed only words: no times and no lost lines. The faults below come from Whisper or `makesub`, see [MK7](REVIEW.md#mk7) to [MK10](REVIEW.md#mk10).

## The two reported episodes

**S01E02, opening out of step: confirmed.** Over the music, Whisper only guessed when the lines start, and `makesub` didn't use the better word times ([MK7](REVIEW.md#mk7)). Lines 2 to 6 come 2.8 to 4.5 s too early, from 0:07 to 0:24. One line is shown twice, at 0:24 and 0:27. After that the opening is in step.

**S01E01, no subtitles for minutes: not in the file.** The first subtitle comes at 0:14, and there are 52 in the first five minutes. The track has the same settings as in the other 40 episodes, and VLC and mpv show it from the NAS. That points to the player or the media server. To check, play the file in VLC on a computer: new lines should appear at 0:49, 0:56 and 0:59. The file also has faults of its own, see the tables below.

## Six files have the name of another episode

The title cards in the videos show it. The disc order differs from the broadcast order.

| File name | Video |
|---|---|
| S01E02 A Clue for Scooby-Doo | Hassle in the Castle |
| S01E03 Hassle in the Castle | A Clue for Scooby Doo |
| S01E14 Go Away Ghost Ship | Spooky Space Kook |
| S01E15 Spooky Space Kook | Go Away Ghost Ship |
| S02E03 Scooby's Night With a Frozen Fright | Jeepers, It's the Creeper |
| S02E04 Jeepers, It's the Creeper | Scooby's Night with a Frozen Fright |

The episode numbers in this file are those of the file names.

## Opening song

Only 13 of 41 episodes are completely right.

| Episodes | What you see |
|---|---|
| S01E10, Season 3 except E01, E07, E08, E12 | Correct |
| S03E01, S03E07, S03E12 | One line comes 8 s too early (0:40 instead of 0:48) |
| S01E02 | Lines 2 to 6 come 2.8 to 4.5 s too early, from 0:07 to 0:24 |
| S01E05 | One short line until 0:30, then almost nothing until 1:00 |
| All other episodes of Seasons 1 and 2 | One short line in the first 30 seconds, although singing starts at about 0:07 |
| S01E04, S01E12, S02E02, S02E04, S02E07, S02E08 | In addition, the second half is shown as one or two blocks of 13 to 30 seconds |
| S03E08 | Nothing before 0:30 |

**Repair:** all 17 episodes of Season 1 use the same recording of the song. The correct lines of S01E10 fit the other 16 if they are moved by the measured difference (0 to 1.1 s). The 8 episodes of Season 2 share another recording, so one correct version is enough for all of them.

## Season 1

183 of 3,881 spoken lines (4.7%) are missing or unrecognizable. For 109 of them (2.8%) nothing is on screen. Most are short shouts in chase scenes, such as "Help!". 42 of 2,328 compared lines (1.8%) start more than a second too early or too late.

| Episode | Missing lines | Nothing on screen | Several missing in a row | Lines that stay too long | Other lines more than 1.5 s off |
|---|---:|---:|---|---|---|
| E01 | 10 of 179 | 7 | 13:21–13:29 (2 lines) | 16:49, 29 s: probably invented<br>17:40, 8 s: probably invented<br>18:18, 10 s: comes 9 s too early | 9:46 (2.1 s early) |
| E02 | 4 of 186 | 4 | – | 15:56, 9 s: several lines in one block | 10:32 (1.6 s late) |
| E03 | 14 of 263 | 7 | – | 6:23, 10 s: comes 8 s too early | – |
| E04 | 7 of 231 | 3 | – | 8:07, 17 s: probably invented<br>14:24, 23 s: several lines in one block | 5:42 (5.4 s early), 8:49 (3.3 s early) |
| E05 | 8 of 259 | 1 | – | 6:33, 19 s: several lines in one block | 5:41 (1.8 s early), 18:39 (3.4 s early) |
| E06 | 14 of 245 | 6 | 11:10–11:19 (3 lines) | – | 12:51 (4.6 s early) |
| E07 | 7 of 254 | 1 | – | 10:29, 30 s: several lines in one block | 15:52 (1.7 s early) |
| E08 | 9 of 255 | 2 | – | – | 15:15 (1.9 s late), 17:57 (2.5 s early) |
| E09 | 7 of 201 | 3 | – | – | 7:33 (2.7 s late), 8:41 (1.5 s early), 16:58 (1.7 s late) |
| E10 | 13 of 226 | 12 | 16:42–17:06 (6 lines) | – | 6:34 (2.4 s early), 6:46 (2.3 s early) |
| E11 | 19 of 218 | 16 | 9:35–9:41 (3 lines)<br>9:49–9:58 (2 lines)<br>12:08–12:41 (5 lines) | – | – |
| E12 | 12 of 230 | 7 | 14:18–14:28 (3 lines) | 7:05, 21 s: probably invented | 6:07 (1.8 s early) |
| E13 | 12 of 224 | 10 | 15:29–15:42 (3 lines)<br>15:50–15:55 (2 lines)<br>18:07–18:14 (2 lines) | 13:52, 6 s: real, stays too long | 15:20 (2.6 s late) |
| E14 | 10 of 281 | 7 | 9:17–9:35 (4 lines) | – | – |
| E15 | 13 of 241 | 7 | 5:24–5:30 (2 lines) | – | 6:24 (3.9 s early), 6:31 (2.0 s early), 6:42 (3.2 s early), 12:07 (1.9 s early), 12:17 (3.7 s early) |
| E16 | 11 of 218 | 6 | 5:57–6:09 (2 lines) | 8:21, 11 s: comes 10 s too early | 3:52 (2.3 s early) |
| E17 | 13 of 170 | 10 | 4:13–4:24 (2 lines)<br>19:33–19:48 (3 lines) | – | – |

## Seasons 2 and 3

The stretches in the last column have no subtitles for 25 seconds or more. Many are just music.

| Episode | Lines that stay too long | Stretches to check |
|---|---|---|
| S02E01 | – | 1:06–1:37, 18:26–18:55 |
| S02E02 | 9:11, 13 s: only part of what is said<br>15:32, 8 s: only part of what is said<br>18:55, 22 s: probably invented | 4:13–4:39, 10:12–10:48, 18:13–18:42 |
| S02E03 | 8:30, 9 s: comes 6 s too early<br>12:50, 12 s: not confirmed | 4:58–5:24 |
| S02E04 | 4:16, 20 s: several lines in one block<br>11:07, 26 s: probably invented | 1:06–1:37, 10:04–10:37, 16:55–17:25 |
| S02E05 | 11:56, 23 s: invented, a song is sung here | 1:06–1:32 |
| S02E06 | 16:07, 19 s: probably invented<br>16:37, 19 s: probably invented<br>16:57, 29 s: probably invented | 17:26–17:53 |
| S02E07 | 1:52, 24 s: several lines in one block | 9:50–10:17 |
| S02E08 | 12:21, 13 s: several lines in one block | – |
| S03E01 | – | 10:04–10:41, 18:11–18:38 |
| S03E02 | 13:18, 22 s: probably invented | – |
| S03E03 | – | 2:35–3:05, 9:22–10:02, 12:28–12:54, 17:17–17:52 |
| S03E04 | 6:00, 17 s: real, stays too long | 8:31–9:05, 12:03–12:43 |
| S03E05 | 16:05, 21 s: probably invented | 1:41–2:22, 6:22–6:55, 15:29–16:05 |
| S03E06 | – | 9:02–9:29 |
| S03E07 | – | 10:20–10:49 |
| S03E08 | – | 5:29–6:06, 6:52–7:19, 11:16–11:42, 11:44–12:12, 12:35–13:00 |
| S03E09 | – | 1:35–2:07, 3:52–4:21, 10:51–11:16 |
| S03E10 | 14:00, 18 s: comes 14 s too early | 2:52–3:18 |
| S03E11 | 8:37, 28 s: several lines in one block | – |
| S03E12 | – | 1:06–1:33, 7:54–8:37, 17:20–17:48 |
| S03E13 | – | 1:06–1:37, 18:06–18:34, 18:41–19:08, 19:24–19:53 |
| S03E14 | 9:00, 19 s: probably invented | 8:20–9:00, 11:19–11:49 |
| S03E15 | – | – |
| S03E16 | – | – |

**Repeated lines:** S03E04 shows the same question 22 times (14:13–14:35), and the conversation behind it is missing. A new transcript of the episode has it. In S03E01, "Hmm." appears seven times (14:41–15:05).
