# Multi-camera sports

Two or more cameras filming the same game. Sync first; angles come later.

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
