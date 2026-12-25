# Multi-camera sports

Two or more cameras filming the same game: sync, mark the rallies, then cut.

Rally marking and angle switching are **experimental** until a real two-camera
game passes. Say so to the user every time, and have every rally watched before
the cut is shared. A cut into a live rally is the worst error.

## Sync

```text
roughcut sync --job JOB
roughcut sync --job JOB --anchor A=12:03.4,B=14:10.9
roughcut sync --job JOB --anchor A=12:03.4,B=14:10.9 --anchor A=14:01.0,B=14:12.5
```

`sync.json` is the result. Each file is `verified`, `user-set` or `unsynced`.

### Sign convention

Written here and in `scripts/roughcut/sync.py`, nowhere else:

```text
reference time = offset_s + file time / (1 + drift_ppm / 1e6)
```

- `offset_s` is positive when the camera started later than the reference.
- `drift_ppm` is positive when the camera's clock runs fast: its file counts
  more seconds than the reference does in the same time.

The reference is the longest recording in the group. `A`, `B`, `C` are the
cameras in name order; each camera with two files of the same model is split
into `camera` and `camera-2` when their times overlap, or named with
`--camera side=m003,m004`.

### How a file earns `verified`

1. Capture time is only the first guess. It can be wrong by seconds, minutes
   or a whole hour. The sound check never trusts it for its answer.
2. Method one, `trove-ffmpeg/scripts/sync.py`, on mono excerpts chosen from
   capture time, with the search widened and a second excerpt near the end.
3. Method two, GCC-PHAT in numpy, searches each early, middle and late window
   across the whole reference. It measures drift from how the offset changes
   between windows. It is never told method one's answer.
4. Both methods must agree within 0.05 s, the three windows must agree, and the
   drift must be under 200 ppm. Otherwise the file is `unsynced`.

Confidence alone proves nothing. Repeated music, drums or a PA loop can match
one period off with a good score, so a window needs one clear peak over every
rival, and different parts of the file must agree on the offset. When in
doubt, the result is `unsynced`.

Capture time is ignored when it disagrees with the sound. A note in
`sync.json` says how far off it was, in case the device clock needs fixing.

### Sheets

`sheets/sync-gN-NNN.jpg` shows every synced camera side by side at three
shared moments: the same moment as a row, with frames 0.2 s before, at and
after it. Sound takes about 87 ms to cross 30 m, so two cameras 30 m apart can
show the same clap almost three frames (at 30 fps) apart and still be right.
Look at the sheets and check that each row shows the same hit, ball or gesture.

### Anchors

When the sound cannot settle it, the user names a moment both cameras saw:

```text
--anchor A=12:03.4,B=14:10.9
```

Times are source times in each file (`H:MM:SS`, `MM:SS.s` or a timecode).
One anchor fixes the offset (`user-set`). Two anchors at least 5 minutes apart
also fix drift. A file with anchors is `user-set`, never `verified`. Anchors
are kept in `sync.json`; `--clear-anchors` forgets them.

### Using the result

Nothing may cut to an `unsynced` file. The angle switcher asks
`map_source_time(sync, from_media, seconds, to_media)` or
`map_programme_frame(sync, item, frame, rate, to_media)`; both refuse an
unsynced file, a camera from another group, or a moment when the target was
not recording.

A camera that stops and restarts gets one offset per recording.

### Cost

The sound check reads mono 8 kHz sound. The whole reference is read once per
run for the independent search; the other file only in windows. An hour-long
pair takes a few seconds of numpy and a few calls to `sync.py`.

## Rallies (experimental)

```text
roughcut rally mark --job JOB --media m001
roughcut rally list --job JOB
roughcut rally sheet --job JOB --media m001 --from 4:00 --to 5:30
roughcut rally set --job JOB --media m001 --from 4:12 --to 4:31 --label dead
```

Mark the files of the wide camera; those are the ranges a cut uses. `mark`
reads whistles (a short, steady tone at 2 to 4.5 kHz), how much of the picture
moves once camera movement is taken out, and how loud the crowd is. It writes
`rallies.json` and timecoded sheets (`sheets/rally-*.jpg`). Each range is
`before-serve`, `in-play`, `dead` or `uncertain`, with its evidence and a
confidence.

The signals only suggest. Expect most of a game to come back `uncertain`, and
uncertain time stays in the cut. Removing dead time is mostly your work:

1. Look at the sheets. Use `rally sheet` for one picture a second.
2. Set what you can see with `rally set`. Leave anything doubtful.
3. When a range touches a rally, ask the user.

Do not call a stretch `dead` because it has no whistle or little movement. A
far camera sees little change in a live rally, and the next court's referee
sounds like this one.

A correction stays: `mark` never overwrites a range set with `rally set` or
edited by hand in `rallies.json`, and a range deleted by hand comes back as
`uncertain`.

Only `before-serve` and `dead` time is removed. By default 2 s stay before the
serve and 1.5 s after the point; change them with `--before` and `--after` on
`rally set` or `rally mark`. Gaps under 2 s are not cut.

## Angles (experimental)

```text
roughcut angles plan --job JOB
roughcut angles apply --job JOB --wide A --side A=neutral --side B=left --side C=right
roughcut angles apply --job JOB --wide A --side A=neutral --side B=left --sound A --moments moments.json
roughcut angles switch g004 B --job JOB
```

Ask the user, after they have seen the sync sheets:

- Which camera is the safe wide one (`--wide`). `plan` suggests the one with
  the most synced footage; that says nothing about its view.
- Which side of the court each camera is on (`--side`): `left`, `right`, or
  `neutral` for an end-line or wide view.

`apply` writes `timeline.json` and `storyboard.md`. It changes camera between
kept stretches, in turn. Rallies closer together than both margins are one
stretch. Inside a stretch it changes only at a moment you give:

```json
[{"at": "252.4", "camera": "B"}, {"at": "259.0"}]
```

`at` is seconds in the wide camera's file (add `"media"` when the wide camera
has several files, or to use another camera's clock). Without `camera`, the
next one that may take over is used.

The rules it keeps:

- Never an unsynced or missing file, and never a camera that was not recording
  for the whole shot. The wide camera takes its place.
- Each angle holds for at least 3 s around a moment.
- Inside a stretch, no switch from `left` to `right` or back without a
  `neutral` angle between. Between stretches it is allowed and noted.
- One sound all through, from `--sound` (default: the wide camera), on the
  `game-sound` track, with short edges where time was removed. Shots under it
  are muted. Where that camera was not recording, the shot keeps its own sound.
- The other angles are on disabled `cam-A`, `cam-B` tracks, in sync, so an OTIO
  export carries them. Premiere XML leaves disabled tracks out.

Everything afterwards works as for any cut: `preview`, storyboard edits,
`storyboard restore --id dead003` for removed time, `export`. To change one
angle, use `angles switch SHOT CAMERA`. The same edit in the storyboard is a
new row (empty ID) with the other camera's file and its own In and Out, in
place of the old row. After a new `sync`, run `angles apply` again; `check` and
`export` refuse a cut built on the old clocks.

`apply` builds the cut anew from `rallies.json` and the moments, so it replaces
earlier storyboard edits and angle switches. Make those last.

A storyboard edit is not held to the 3 s and line rules; `angles switch` is.

### Quick look

`preview` is the true cut. When every camera is one file, `apply` also writes
`multicam-switch.txt` and prints a `quick_look` command for trove-ffmpeg's
`multicam.py`. That script measures its own offsets and fills every gap with
the wide camera, so removed time is still in what it renders. Use it only to
compare angles, and check that the offsets it prints match `sync.json`.

### Limits

- Not proven on a real two-camera game.
- Whistles from other courts, music and a quiet or far game defeat the signals.
- The sound must come from a camera that `sync` synced. A separate sound
  recorder is not synced yet.
- The ball is not tracked and no contacts are found. Moments come from you.
- A camera that starts a new file inside a shot cannot take that shot by
  `angles switch`.

A finished game cut can be handed to `trove-game-broadcast` for score, team
names and replays.
