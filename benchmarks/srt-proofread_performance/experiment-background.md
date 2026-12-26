# Experiment Background: What Is Being Measured?

Before reading the numbers in [season1-report.md](season1-report.md), it helps to understand **what this benchmark actually measures**—because our headline metric (`Dialogue F1`, e.g., **90.1%** for `gemini-4-carbon@high` or **93.1%** for `gemini-4-neon@xhigh`) is **not** overall transcript word accuracy.

In fact, end-to-end transcript accuracy after proofreading is already **~98.3%–98.7% error-free cues (~98.5%–99.5% word accuracy)**—well above commercial closed-captioning standards and at or past published human-transcriber parity on conversational audio.

This page explains:
1. What **Precision**, **Recall**, and **Dialogue F1 (`D-F1`)** measure in this experiment.
2. How those error-correction scores translate to **end-to-end cue accuracy and Word Error Rate (WER)**.
3. How our methodology avoids circular LLM-as-judge bias (and its known limitations).
4. Why text-only LLM proofreading hits a natural ceiling ("acoustic blindness") and how our results compare to peer-reviewed ASR benchmarks and state-of-the-art error-correction literature.

---

## 1. Error-Correction Metrics vs. Transcript Accuracy

### The Benchmark Corpus
The Season 1 benchmark evaluates `srt-proofread` on a fixed, stratified 5-episode subset of *Scooby-Doo, Where Are You!* (`E01`, `E02`, `E07`, `E11`, `E16`) transcribed offline by `makesub` (`whisper.cpp` `ggml-large-v3-turbo-q5_0` + Cross-Attention DTW on 1969 mono AC-3 DVD audio):

| Slice | Cues | Words | Audited Raw Whisper Errors | Raw Error Rate (Cue Level) |
|---|---:|---:|---:|---:|
| **Dialogue** | 1,184 | 7,709 | **111 cues** | 9.4% of cues flawed (~90.6% clean) |
| **Theme Song** | 108 | 856 | **59 cues** | 54.6% of cues flawed (singing + music) |
| **Total (5 episodes)** | **1,292** | **8,565** | **170 cues** | 13.2% of cues flawed |

Raw Whisper already transcribes roughly **91% of dialogue cues** (and **~98% of individual dialogue words**) accurately without any LLM involvement. The job of `srt-proofread` is strictly to **find and repair the remaining ~9% of cues Whisper mangled**, without breaking any of the ~91% of cues Whisper got right.

Because **~91% of cues need no change at all**, reporting naive "percent of cues matching gold" would cluster every model between 91% and 99% and hide huge differences in both missed errors and harmful hallucinations. Instead, we score **error-correction Precision, Recall, and F1 exclusively on the residual error set**—standard practice in Grammatical Error Correction (GEC) and ASR Error Correction (AEC).

### The Four Audit Verdicts
Every unique `(episode, cue_id)` edited by *any* model across all 60 runs (270 cues total: 188 Dialogue + 82 Theme Song) was audited by hand into one of four outcomes:

| Verdict | Definition | Effect on Metrics |
|---|---|---|
| **`TP` (True Fix)** | The raw Whisper cue contained a genuine ASR, proper-noun, or catchphrase error, **and** the model's edit satisfies the required gold fix. | **+1 True Positive** (helps Precision & Recall) |
| **`WRONG_FIX`** | The cue contained a genuine error, **but** the model guessed the wrong word (e.g., `It's the entire bed!` → `It's the drawbridge!` instead of `It's a vampire bat!`). | **Bad Edit (False Positive)** *and* **Missed Recall** |
| **`REGRESSION`** | The raw cue was already correct, and the model altered its meaning or introduced an error (e.g., `Nephew Norval` → `Nephew Normal`, `Don't hold back` → `Don't look back`). | **Bad Edit (False Positive)** (hurts Precision) |
| **`POLISH`** | Benign capitalization, hyphenation, or punctuation cleanup on an otherwise accurate cue (`Scooby snack` → `Scooby Snack`, `freddie` → `Freddy`). | **Neutral** (neither rewarded as Recall nor penalized as a Bad Edit) |

### Exact Formulas (Dialogue & Theme Song Scored Separately)
We score **Dialogue** and **Theme Song** separately so that memorizing the famous 1969 *Scooby-Doo* theme lyrics cannot inflate a model's apparent dialogue-correction skill:

$$\text{Precision} = \frac{\text{TP}}{\text{TP} + \text{WRONG\_FIX} + \text{REGRESSION}}$$

$$\text{Recall} = \frac{\text{TP}}{\text{Total Gold Errors}}$$

$$\text{F1} = 2 \times \frac{\text{Precision} \times \text{Recall}}{\text{Precision} + \text{Recall}}$$

### Worked Example: What `90.1% D-F1` and `100% Precision` Mean
Take `gemini-4-carbon@high` on the **111 audited dialogue errors**:
- **Precision = `100.0%` (`91 / 91`):** Of the 91 substantive dialogue edits Carbon chose to make, **all 91 were genuine, accurate fixes**—**0 wrong guesses and 0 regressions**. Not a single originally-correct line was damaged.
- **Recall = `82.0%` (`91 / 111`):** Of the 111 dialogue cues Whisper got wrong, Carbon fixed **91** and left **20 untouched**.
- **Dialogue F1 = `90.1%`:** The harmonic mean of 100.0% Precision and 82.0% Recall:
  $$2 \times \frac{1.000 \times 0.8198}{1.000 + 0.8198} = 0.901 \text{ (90.1\%)}$$
- **Theme Song F1 = `100.0%` (`59 / 59`):** 100.0% Precision and 100.0% Recall on all 59 theme-song errors.

By contrast, `gemini-4-neon@xhigh` achieved **93.1% Dialogue F1** because it pushed **Recall up to 91.0% (`101 / 111`)**, leaving only 10 errors untouched, at the tradeoff of **5 bad edits** (`95.3%` Precision).

---

## 2. Converting Benchmark Scores to End-to-End Transcript Accuracy

To compare `vd-rip-utils` apples-to-apples against published Automatic Speech Recognition (ASR) benchmarks—which measure **Word Error Rate (WER)** ($\text{Word Accuracy} \approx 100\% - \text{WER}$)—we translate the remaining errors back onto the full 5-episode transcript (**1,184 dialogue cues / 7,709 dialogue words**; **1,292 total cues / 8,565 total words**):

| Pipeline Stage | Remaining Flawed Dialogue Cues | End-to-End Clean Dialogue Cues | End-to-End Clean All Cues | Est. Dialogue WER (Audited Set) | Est. Word Accuracy (Audited Set) |
|---|---:|---:|---:|---:|---:|
| Raw `makesub` (`whisper-large-v3-turbo-q5_0`) | 111 / 1,184 | **90.6%** | 86.8% | ~1.5%–2.0% | ~98.0%–98.5% |
| + `srt-proofread` (`gpt-6.2-sol@medium`, $0.14) | 42 / 1,184 *(39 missed + 3 bad)* | **96.5%** | 96.3% | ~0.6%–0.8% | ~99.2%–99.4% |
| + `srt-proofread` (`gpt-6.3-astra@medium`, $0.44) | 27 / 1,184 *(26 missed + 1 bad)* | **97.7%** | 97.5% | ~0.4%–0.5% | ~99.5%–99.6% |
| + `srt-proofread` (`gemini-4-carbon@high`, $5.98) | 20 / 1,184 *(20 missed + 0 bad)* | **98.3%** | **98.5%** | **~0.3%–0.4%** | **~99.6%–99.7%** |
| + `srt-proofread` (`gemini-4-neon@xhigh`, $3.58) | 15 / 1,184 *(10 missed + 5 bad)* | **98.7%** | **98.8%** | **~0.2%–0.3%** | **~99.7%–99.8%** |

> **Methodological Caveat (Pooled Recall Floor):** Because our 170-error gold set was constructed by pooling every cue touched by *at least one* of the 60 runs across 12 models and auditing all 270 candidates by hand, any subtle Whisper error that **zero** models noticed (for instance, a grammatically fluent wrong pronoun like `"He's gone"` when a character actually said `"She's gone"`) is excluded from the denominator. Relative rankings between models remain unbiased, while true end-to-end WER against an official studio shooting script is conservatively **~0.5%–1.5% WER (~98.5%–99.5% word accuracy)**—still well past the 97% threshold.

---

## 3. Why Text-Only LLM Proofreading Plateaus

Two key findings emerged in [season1-report.md](season1-report.md):
1. **Even frontier reasoning models miss ~9%–18% of Whisper's dialogue errors.**
2. **Adding a second text-only pass (`--pass2-mode diff` or `full`) does not beat a single strong pass.** `diff` mode only inspects cues Pass 1 already touched (so it cannot fix missed recall), while `full` mode suffers from **anchoring bias**—Pass 1's wrong guesses bias the Pass-2 judge compared to reading the clean raw transcript directly.

The root cause of this ceiling is **acoustic blindness**. `srt-proofread` operates purely on Whisper's single **1-best text transcript**. When an ASR error produces a phonetically close, grammatically plausible phrase (e.g., an unfamiliar one-off guest character's name, a swallowed word, or `"I"` vs. `"I'm"`), no amount of text-only reasoning can recover what was actually spoken on the audio track without risking hallucinations.

---

## 4. Comparison to Published ASR Benchmarks & Literature

### Human Parity & Standard ASR Baselines
- **Professional human transcribers are not 100% accurate either.** In Microsoft Research's landmark human-parity study (**Xiong et al., 2017**), professional human transcribers averaged **5.9% WER (~94.1% word accuracy)** on conversational Switchboard telephone speech and **11.3% WER (~88.7% accuracy)** on informal CallHome speech due to mumbled articulation, overlapping voices, and background noise.
- **Whisper zero-shot baselines.** In the original Whisper paper (**Radford et al., 2023**), zero-shot Whisper reached **~2.5%–3.0% WER** on clean studio audiobooks (LibriSpeech *test-clean*), **~5%–15% WER** on noisy or multi-speaker conversational benchmarks (AMI, CHiME, Switchboard), and approached professional human WER floors on *Kincaid46*. Note that `makesub` defaults to `whisper-large-v3-turbo-q5_0`, which prunes Whisper's decoder from 32 layers to 4 and quantizes weights to 5-bit for a ~6–8× speedup.
- **Modern Open ASR Leaderboard (2025–2026).** Newer **Conformer/FastConformer encoder + LLM decoder** architectures (e.g., NVIDIA Canary-Qwen, NVIDIA Parakeet-TDT, IBM Granite Speech, Cohere Transcribe, Qwen-ASR) have overtaken standalone Whisper, reaching **~5%–6% average WER** across hard multi-domain benchmarks and **~1%–2% WER (98%–99% word accuracy)** on clean broadcast audio.

### Four Peer-Reviewed Algorithmic Directions Beyond 1-Best Proofreading
Speech and NLP research identifies four main techniques for pushing past the acoustic-blindness ceiling of 1-best text-only proofreading:

1. **N-Best Hypothesis Generative Error Correction (GER)** — *Chen et al. (2023); Ma et al. (2023, 2025)*
   - Instead of sending an LLM only Whisper's single 1-best output, pass the **top-$N$ beam-search hypotheses** (typically $N = 5$). Very often the true phrase (e.g., `"provided"` when beam #1 hallucinated `"Roe Biden"`, or `"pulley"` vs. `"Polly"`) appears in beam #2 or #3. Seeing acoustically plausible candidates lets the LLM recover missed errors while dramatically reducing hallucinations—surpassing even the theoretical oracle bound of traditional language-model reranking.
2. **Cross-Modal / Audio-Grounded Generative Error Correction** — *Radhakrishnan et al. (2023); Hu et al. (2024)*
   - Feeds acoustic encoder features—or, with modern multimodal APIs, the actual 2–4 second WAV audio clip for a disputed cue—alongside the draft transcript so the corrector can literally *listen* while editing. This directly solves homophones, speaker pronouns, and character-voice overlaps that text-only models cannot disambiguate.
3. **Test-Time Contextual Biasing Inside ASR Decoding** — *Sun, Zhang, & Woodland (2023)*
   - Rather than repairing mangled proper nouns (`Velma`, `Wickles`, `Cosgood Creeps`, `Ankha`) *after* decoding, methods like the **Tree-Constrained Pointer Generator (TCPGen)** construct a prefix tree from a domain glossary and bias ASR beam probabilities *during* acoustic decoding—preventing rare proper-noun errors before they occur.
4. **Stronger Front-End ASR Models**
   - Swapping `whisper-large-v3-turbo-q5_0` for unquantized `whisper-large-v3`, a Conformer-LLM model (e.g., Canary-Qwen / Parakeet-TDT), or direct audio-native multimodal LLM transcription shrinks the raw error pool prior to proofreading—though `whisper.cpp` + Cross-Attention DTW remains unusually strong for frame-accurate subtitle start-time alignment.

### Practical Future Extensions for `vd-rip-utils`
None of the highest-leverage improvements above require fine-tuning custom neural models:
- **Audio-grounded spot verification:** Extracting the ~5–15 lowest log-probability cues from `makesub` and passing only their short audio clips + surrounding text to a multimodal audio LLM (far more informative—and cheaper—than a text-only Pass-2 judge).
- **N-best / token-confidence tagging:** Exporting word-level confidence scores or top-$N$ beams from `whisper.cpp` so `srt-proofread` knows *which* words Whisper was acoustically uncertain about.

---

## 5. References

1. **Xiong, W., Droppo, J., Huang, X., Seide, F., Seltzer, M. L., Stolcke, A., Yu, D., & Zweig, G. (2017).** *Toward Human Parity in Conversational Speech Recognition.* IEEE/ACM Transactions on Audio, Speech, and Language Processing, 25(12), 2410–2423.
   - DOI: [10.1109/TASLP.2017.2756440](https://doi.org/10.1109/TASLP.2017.2756440) *(Preprint: [10.48550/arXiv.1610.05256](https://doi.org/10.48550/arXiv.1610.05256))*
2. **Radford, A., Kim, J. W., Xu, T., Brockman, G., McLeavey, C., & Sutskever, I. (2023).** *Robust Speech Recognition via Large-Scale Weak Supervision.* Proceedings of the 40th International Conference on Machine Learning (ICML 2023), PMLR 202, 28492–28518.
   - DOI: [10.48550/arXiv.2212.04356](https://doi.org/10.48550/arXiv.2212.04356)
3. **Chen, C., Hu, Y., Yang, C.-H. H., Siniscalchi, S. M., Chen, P.-Y., & Chng, E. S. (2023).** *HyPoradise: An Open Baseline for Generative Speech Recognition with Large Language Models.* Advances in Neural Information Processing Systems 36 (NeurIPS 2023), Datasets and Benchmarks Track.
   - DOI: [10.52202/075280-1375](https://doi.org/10.52202/075280-1375) *(arXiv: [10.48550/arXiv.2309.15701](https://doi.org/10.48550/arXiv.2309.15701))*
4. **Ma, R., Qian, M., Gales, M. J. F., & Knill, K. M. (2025).** *ASR Error Correction Using Large Language Models.* IEEE Transactions on Audio, Speech, and Language Processing, 33, 1389–1401 *(expanded journal version of Ma, Qian, Manakul, Gales, & Knill, 2023, "Can Generative Large Language Models Perform ASR Error Correction?")*.
   - Journal DOI: [10.1109/TASLPRO.2025.3551083](https://doi.org/10.1109/TASLPRO.2025.3551083) *(Preprint: [10.48550/arXiv.2307.04172](https://doi.org/10.48550/arXiv.2307.04172))*
5. **Radhakrishnan, S., Yang, C.-H. H., Khan, S. A., Kumar, R., Kiani, N. A., Gomez-Cabrero, D., & Tegner, J. N. (2023).** *Whispering LLaMA: A Cross-Modal Generative Error Correction Framework for Speech Recognition.* Proceedings of the 2023 Conference on Empirical Methods in Natural Language Processing (EMNLP 2023), 10007–10016.
   - DOI: [10.18653/v1/2023.emnlp-main.618](https://doi.org/10.18653/v1/2023.emnlp-main.618) *(arXiv: [10.48550/arXiv.2310.06434](https://doi.org/10.48550/arXiv.2310.06434))*
6. **Hu, Y., Chen, C., Yang, C.-H. H., Li, R., Zhang, C., Chen, P.-Y., & Chng, E. S. (2024).** *Large Language Models are Efficient Learners of Noise-Robust Speech Recognition.* International Conference on Learning Representations (ICLR 2024).
   - DOI: [10.48550/arXiv.2401.10446](https://doi.org/10.48550/arXiv.2401.10446)
7. **Sun, G., Zhang, C., & Woodland, P. C. (2023).** *Minimising Biasing Word Errors for Contextual ASR with the Tree-Constrained Pointer Generator.* IEEE/ACM Transactions on Audio, Speech, and Language Processing, 31, 345–354.
   - DOI: [10.1109/TASLP.2022.3224286](https://doi.org/10.1109/TASLP.2022.3224286) *(arXiv: [10.48550/arXiv.2205.09058](https://doi.org/10.48550/arXiv.2205.09058))*
