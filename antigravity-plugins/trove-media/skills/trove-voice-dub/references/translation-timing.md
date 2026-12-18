# Translation, Utterance Merging & Timing Budget Guide

Dubbing fails most often at segmentation and translation: raw Whisper often splits mid-sentence (breaking `EN <-> ZH/JA` word order), and literal translations expand by 25–45%, forcing unnatural speech speedups.

## Word-Level Sentence Re-Segmentation

In Stage 2 (`voicedub asr`), `merge_utterances()` inspects word-level timestamps (`resegment_by_sentences()` when word timestamps are complete, else chunk-level merging) to eliminate mid-sentence Whisper splits without losing outdoor pauses:

- Flattens word tokens chronologically across consecutive same-speaker Whisper chunks.
- Splits strictly at speaker turns, terminal sentence punctuation (`.`, `!`, `?`, `。`, `！`, `？`, `…`, ignoring abbreviations like `U.S.` / `Dr.`), and long ambient/breath pauses `>= 0.75 s`.
- Splits run-on sentences exceeding `12.0 s` only at natural internal pauses (`>= 0.25 s`), clause punctuation (`,`, `;`, `，`, `；`), or conjunctions.
- Coalesces adjacent short (`< 2.2 s`) complete sentences of the same speaker when gap `< 0.50 s` and combined duration `<= 8.5 s` — keeping phrasing crisp without ever cutting mid-sentence.

Pass `--no-merge` to `voicedub asr` only when you intentionally need strict raw Whisper chunk boundaries.

## Preserving Emotion, Energy & Internal Pause Rhythm

Each segment in `PROJECT/translation.json` includes acoustic hints extracted by Stage 2:

- `prosody`: `energy_rel_db`, `energy_tag` (`soft`, `normal`, `emphatic`), and `source_cps`.
  - Match the speaker's register (`soft` → calm/intimate phrasing; `emphatic` → punchy/decisive wording). Stage 5 mirrors `energy_rel_db` (`±3.5 dB` bounded) in the final mix.
- `speech_sec`, `source_islands`, `target_char_goal`: acoustically measured active speaking spans from `vocals.wav`. Aim near `target_char_goal` (within `target_char_budget`) so speakers' mouths do not move in silence during long pauses.
- `internal_pauses`: pauses `>= 0.35 s` detected inside the source utterance (`after_word`, `at_sec`, `duration_sec`).
  - Place natural punctuation (`，`, `——`, `…`, `;`) at equivalent syntactic breaks in `target_text` so TTS mirrors the source cadence instead of rushing through dramatic beats.

## Two-Pass Context Translation

When editing `PROJECT/translation.json`:

1. **Pass 1 — Glossary & Tone:**
   - Fill `glossary` with consistent translations for product names, proper nouns, and technical terms.
   - Review `speaker_casting` (`ref_audio`, `ref_text`, optional `voice_override`, and `voice_design` for `--backend mlx-voice-design`).
   - Check speaker assignment. Energy diarization (no `HF_TOKEN`) can label a whole dialogue `SPEAKER_00`; reassign each segment's `speaker` from the content and add a `speaker_casting` entry for each new id. Cloning backends also need that entry's `ref_audio` to point at a clip of that speaker.
   - List non-verbal vocal sounds (laughs, screams, gasps) that ASR skipped in `keep_source`: `[{"start": 16.6, "end": 19.4, "reason": "shout, no words"}]`. In full-dub, `align` lays the original vocal stem into the dialogue track for those ranges. `validate` rejects a range without a `reason`, past the end of the source, or overlapping a dubbed line, since original words would play under the dub. Voiceover mode ignores the list.
2. **Pass 2 — Meaning + Duration Budget:**
   - Translate for spoken rhythm and intent, not word-for-word structure.
   - Keep each `target_text` at or below `target_char_budget`.
   - Preserve natural pause boundaries (commas and short sentences match cuts cleanly).

## Approximate Spoken Rates (`chars/sec`)

| Language | Approximate Rate | Notes |
| :--- | :--- | :--- |
| English (`en`), French (`fr`), Portuguese (`pt`) | ~14.5 chars/s | Keep contractions natural (`don't`, `we'll`) |
| Spanish (`es`), Italian (`it`) | ~15.0 chars/s | Slightly faster syllable cadence |
| German (`de`) | ~13.5 chars/s | Prefer concise compound phrases |
| Mandarin (`zh`) | ~5.2 chars/s | High information density per character |
| Japanese (`ja`), Korean (`ko`) | ~6.2–6.5 chars/s | Omit redundant honorific padding when tight |

## Resolving `needs_retranslation` Outliers

If `voicedub align` reports any segment with `"status": "needs_retranslation"`:

1. Read `recommended_max_chars` in `PROJECT/timeline.json` for that segment ID.
2. Tighten `target_text` in `PROJECT/translation.json` (drop filler words, merge clauses, use shorter synonyms).
3. Run fast partial patching — do **not** re-run Stages 1–2 or untouched segments:

```bash
uv run --project "$SKILL_DIR/scripts" voicedub validate --dir "$PROJECT"
uv run --project "$SKILL_DIR/scripts" voicedub tts --dir "$PROJECT" --only seg_004,seg_011
uv run --project "$SKILL_DIR/scripts" voicedub align --dir "$PROJECT"
```
