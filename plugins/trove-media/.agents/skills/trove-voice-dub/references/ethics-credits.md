# Ethics, Consent & Open-Source Attribution

## Voice Cloning Consent Gate

VoiceDub requires `--consent-confirmed` on every `voicedub tts` run, including `--only` patches, whenever a real-speaker voice-cloning backend (`mlx-audio`, `qwen-tts`, `f5-tts`, `chatterbox`) is selected:

- Only clone voices when the user owns the content, has explicit speaker permission, or is dubbing licensed/synthetic characters.
- Never bypass or auto-confirm consent on behalf of the user.
- `voice_cloning_consent` in `dub.json` is an audit record of a consented run. It does not authorize later runs, and setting it by hand does nothing.
- When consent is absent or uncertain (e.g., dubbing third-party creator videos), use consent-safe non-cloned backends: `--backend mlx-voice-design` (synthetic VoiceDesign ref -> Base consistency pass), `--backend mlx-custom-voice`, or `--backend edge-tts`.

## Disclosure & Credits (`PROJECT/CREDITS.txt`)

`voicedub mix` writes `PROJECT/CREDITS.txt` summarizing the source language, target language, and open-source components used. Recommend adding a clear AI-dubbing disclosure line to video descriptions or end credits.

## Upstream Component Licenses (verify before commercial distribution)

- **VoiceDub:** MIT License
- **FFmpeg:** LGPL/GPL depending on system build
- **Demucs (`htdemucs`):** MIT License
- **Faster-Whisper / MLX-Whisper:** MIT License
- **Qwen3-TTS (`Qwen3-TTS-12Hz-*`):** Apache-2.0 License
- **Edge-TTS:** LGPL-3.0-only AND MIT (uses Microsoft Edge Read Aloud online service)
- **F5-TTS / Chatterbox / pyannote.audio:** Check individual model checkpoint licenses on Hugging Face before commercial redistribution.
