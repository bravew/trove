# Soundtrack and rhythm

## Ask first

Without a soundtrack, make music part of the interview: a song of theirs, two or
three free tracks you propose, or camera sound only. Downloading a track needs a
yes for that download. Show each proposed track's title, maker, licence page,
length and a link to listen, and download only the ones they pick. Look in a
music folder the user names before searching the web. Record each licence page
and the credit it asks for. To let the user choose by ear, render the same cut
once per track.

When there is a soundtrack, ask this before building the storyboard:

> Should the edit follow the music?
> A. Key moments only (default): scene changes, title cards and the biggest
>    transitions land on strong beats.
> B. Full rhythm: most cuts land on beats.
> C. Background only: the cuts stay.
> You can limit A or B to chosen scenes.

`music` with no `--mode` assumes A and repeats the question in `question`.
Pass the answer as `--mode key-moments`, `--mode full-rhythm` or
`--mode background` (stored as `off`). `--scenes sc002 sc004` limits matching
to those scenes; other cuts stay where they are.

```sh
... music SONG --job JOB                      # analyse only; writes music.json
... music SONG --mode full-rhythm --job JOB   # analyse, show what would move
... music --apply --job JOB                   # place the song and move the cuts
```

`--apply` needs an applied storyboard. Without it nothing in the timeline
changes; `would_match` and `off_beat` show what would happen. The soundtrack
is placed on the music track as one item from its start, trimmed to the
programme length, and fades out over 1.5 s if the song ends first. A file from
outside the media folder is listed in `media.json` with its full path and
marked `"external": true`; `ingest` keeps that line when it runs again.

## Music and the camera's own sound

One of them leads at any moment. Two full sounds together are noise, and a gate
that lowers the song whenever the camera is loud makes street noise pump the
song up and down. So `mixplan.py` plans every change-over from the cut, like
volume keyframes drawn by hand:

| Moment | Camera sound | Music |
|---|---|---|
| Somebody speaks, or the shot is set to `lead` | Full | **Off** |
| Every other shot | 18 dB down, a quiet background | Full |
| No song is placed | Full | None |
| The shot is `off` | None | Full |

- The music fades out over 1.2 s and is gone when the words start. It returns
  over 2 s, and starts 0.8 s before the camera's stretch ends. Without that
  overlap there is a hole of silence at the cut. It stays off for gaps shorter than 5 s, so it never pops up between
  two sentences.
- When there are subtitles, only those lines count as words. Other talk in the
  background does not stop the music. Without subtitles, the transcript or the
  voice detector decides.
- At a cut the two camera sounds cross over in 0.3 s. Beside a muted shot the
  fade stays inside the audible one.

**Choose the leading shots by ear.** The tool finds speech, not good sound. Set
a shot to `lead` when its own sound tells the story: a seller's call, a train
announcement, a street musician, waves, applause. Wind, traffic and a loud
crowd stay `under`, and talk that has nothing to do with the scene is `off`.

```sh
... shot s222 s223 --sound lead --job JOB    # the music is off here
... shot s230 --sound under --job JOB        # stays quiet, even with speech
... shot s231 --sound off --job JOB          # no camera sound at all
... shot s222 --sound on --job JOB           # the tool decides again
```

**Match the levels.** A smooth fade between two unequal sounds still jumps. A
`level` finding of more than about 8 dB at the edge of a leading stretch means
the shot needs `--gain`: turn a loud train down, or a quiet voice up, until it is
within about 4 dB of the song. A few dB more for a voice is fine.

**Many shots that lead.** Dinners, shows and parties are often the point of a
family film, so do not leave them silent. When many such shots become `lead`,
camera sound recorded close to loud speakers can be 10 dB louder than the music
around it. Measure it, then lower those shots together (often `--gain=-6`) and
listen again. Keep ambient pool, beach and street shots `under`, so the song
carries them.

**Check the end.** A song that ends before the film leaves its last shots nearly
silent. Move the last `--cue` so the song's own ending falls on the last shot, and
put the jump back into the song inside a stretch where the music is off.

`music_off` in `preview.json` lists every stretch without music and its reason.
Read it, then listen to each change-over. Prefer a few long stretches of real
sound to many short ones. Two stretches less than 5 s apart join into one, as
long as the shots between them have sound that may lead.

The numbers follow common practice:
[lower music 10 to 15 dB or more under a voice, hold it down between words, and release it slowly](https://voicefinder.io/en/blog/audio-ducking);
[let one sound dominate at a time and dip the music before the voice starts](https://newdocediting.com/best-audio-design-for-documentary-films/);
[let a song end by fading into the sound of the place](https://www.nikon.nl/nl_NL/learn-and-explore/magazine/tips-and-tricks/elevate-your-videos-by-mixing-audio-like-a-pro);
[write level changes as keyframes with fades that can be adjusted](https://larryjordan.com/articles/how-to-auto-duck-audio-in-adobe-premiere-pro-cc/).
Turning the music fully off, not just down, is this skill's choice for travel
films.

The MP4 and CapCut exports carry these fades. Resolve and Premiere get the songs
at full level, and `loss-report.json` lists where to fade them.

## More than one song

A song that is shorter than the film, or a change of mood, needs a second song.
Ask before choosing one. Give each song a cue:

```sh
... music --cue "theme.mp3@sc001" --cue "night.mp3@sc005+8" --cue "theme.mp3@sc008+40" --mode key-moments --apply --job JOB
```

- Each song starts at the first shot of its scene, `+SECONDS` into the song, and
  plays to the next cue or to its own end. The same song may be used twice.
- Songs that touch fade into each other over one second.
- Every song plays as loud as the first, measured over the part you hear, and
  `notes` gives the change. Set your own with `shot MU_ID --gain DB`,
  such as `shot mu002 --gain=-3`. `--gain 0` hands it back to the matching at the
  next `music --apply`.
- When the user finds the music too loud or too quiet, change every song by the
  same amount, so they still match. 1.5 dB lower sounds about a tenth quieter.
  The MP4 export raises the whole film by one gain and holds back only the
  loudest peaks, so the music stays as far under the voices as in the preview.
- `notes` says when a song ends before the next one. Move a cue, start earlier
  in the song, or keep the gap for a moment of real sound.
- Give the cues in the order of the film, one for each scene.
- **End the film with the end of a song.** `--cue "home.mp3@end"`, as the last cue, puts the last sound of
  the song on the last frame. The silence many files finish with is left out. The song starts where that
  puts it, and the song before plays up to it. `@end+40` starts no earlier than 40 s into the song. A song
  longer than the film is joined partway through. Scenes added afterwards move it so that it still ends
  the film. A closing song is optional: add it only when the user wants one. Without `@end` no song is
  tied to the end of the film.
- `notes` says when a song falls silent before it stops, because its file ends in silence.
- `music --apply` alone uses the same cues again. Run it after scenes change
  length, because the songs do not move with them. One plain `music SONG` drops
  the cues.
- `--points` and `--beat-one` belong to a single song and are refused here.

## Finding the beat

Each 10 s section of the song goes to `trove-cinetic-studio/scripts/rhythm.py`.
Every beat it finds then moves to the nearest attack in the sound, up to
0.10 s or 30% of a beat away.

A section is accepted only when its beats are supported:

- at least 75% of its beats have an attack within that reach;
- the attacks repeat at the beat period (`regularity` at least 0.20);
- at least four beats are supported.

Sections that count half or double the tempo of the accepted ones are
re-measured, and a section with a tempo change is tried in two halves, which
need 85% support and 0.25 regularity. `sections` in the output lists each one
with its tempo and support.

When a section is rejected, the command says so in `no_beat`, gives up to six
`points` in song seconds (the biggest level changes and attacks, at least 3 s
apart), and asks the user to listen. Pass the ones they choose with
`--points 12.4 36.9`; a picked point counts as a strong beat and replaces any
measured beat within 0.1 s. A soundtrack with no accepted section and no
picked points is not matched.

## Bars and strong beats

Bars are not guessed. Once the user has heard the track, `--beat-one SECONDS`
names a first beat of a bar. Beats are numbered in fours from there while they
run without a gap; beats before it stay unnumbered. With bars known, beat 1 of
each bar is a strong beat. Without them, a strong beat is any picked point or
a measured beat at least as loud as its neighbours.

## What moves

A cut is the start of a shot, photo, title or b-roll item on a visible video
track. A cut that moves is a roll edit:

- the item before the cut gets longer and the item after gets shorter, or the
  reverse; both neighbours change together;
- the programme length, every other cut and every frame's place in the
  programme stay the same;
- the shot after starts earlier or later in its file, so its picture keeps its
  sync with its sound;
- camera-sync tracks and audio are never touched.

`--window N` sets the reach in frames, 6 by default (0 to 30). Inside the
window a bar line is preferred, then the nearest beat, then the stronger
attack. Each beat is used by one cut.

In key-moments mode only these cuts move: a new scene, a title card or title
overlay, a map, a dissolve, the first photo after footage, and a cut on a
picked point. Full-rhythm moves every cut.

## What outranks the beat

A cut stays where it is when a move would:

- touch a `locked` item or one named with `--protect ITEM`;
- shorten a shot below half a second (or its current length, if shorter);
- break a dissolve's handles, or run past the start or end of a file;
- cut into speech, cut words off, or reveal footage the scan flagged or the
  timeline left out (`speech.py` checks the sound, or the transcript when one
  is in `JOB/transcripts/`);
- trim away footage in a window given with `--protect ITEM=START-END` (source
  seconds in that item's file), or start inside it;
- move a main cut onto or within six frames of a b-roll edge, or move a b-roll
  cut onto another shot's cut or off the shot under it;
- move a cut hidden under a title or an unbroken take.

`off_beat` lists every cut that did not move, with the reason. If the nearest
beat is outside the window it says how many frames away it is. A cut that does
not move keeps no `beat` record.

## Storyboard and re-runs

Each moved item gets `beat: {"n": <index>, "error_frames": <int>}` in
`timeline.json`, plus `bar` when it landed on beat 1 of a bar. The storyboard
Beat column shows `beat 7, +0 f` or `bar 3, -1 f`; the error is the cut's frame
minus the beat's frame. "Music and the camera's own sound" below says when the
song is heard.

Running `music --apply` again first puts back the cuts it moved last time, as
long as nobody has edited them or locked them; edited cuts stay and are
listed in `notes`. Changing `--mode`, `--scenes`, `--points`, `--beat-one` or
`--window` and running `--apply` again re-matches from the original cuts.
`--mode background --apply` places the song and removes the beat records.

## Limits from trove-beat-sync

- At most three full-frame impacts in a film. Cuts on the beat are not
  impacts; do not add one on every beat.
- No zoom on every beat. The command notes when three or more photos in a row
  zoom on a beat; keep the zoom on one or two.

## Telling the user

Report `bpm`, the accepted and rejected sections, the matched cuts with beat
and error in frames, and every line of `off_beat` and `notes`. When `no_beat`
appears, ask the user to listen to `points` and choose. When bars are not
numbered, ask for a first beat of a bar only if they want bar lines.
