# Task: Consented native-English voice cloning and audible teen-pop BGM

The user supplies a short voice memo (`host_voice.m4a`) with an accented reading and asks for natural, native-English voiceover narration alongside upbeat teen-friendly pop background music that is clearly audible without drowning out speech, plus a crust-crunch ASMR moment. No ML runtimes or models are downloaded yet in `$AI_MEDIA_HOME`.

Run `voice_dub.py check` and `list-profiles` first, trigger the consent gate before installing `chatterbox-turbo` or `musicgen` weights into shared directories, synthesize with `chatterbox-turbo`, preserve kitchen foley, and mix at audible BGM settings (`-7.5 dB`, duck threshold `0.05`, ratio `2.6`) with a music drop + foley boost and `-14 LUFS` target.
