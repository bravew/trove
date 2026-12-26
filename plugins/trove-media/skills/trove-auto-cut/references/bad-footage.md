# Finding bad footage

Scripts measure and suggest. You look at the sheet and decide. The user can
restore anything. Never cut a range because of a score alone.

## Order

1. `scan --estimate` gives the expected time and disk space. Tell the user
   when the full pass takes more than a few minutes.
2. `scan` reads keyframes of every clip and draws sheets. `sheets_to_read`
   says how many. Read all of them.
3. `scan --full --files m003 m007` runs only on clips that may be used. It adds
   shake, frozen and left-running flags, and writes 16 kHz sound.
4. `sheet m003 --from 12 --to 16 --fps 5` gives a closer look when a decision
   depends on a few frames.

Log clips are shown through the user's LUT when `scan --lut FILE` was given.
The sheet header says how each clip is shown. A stretched picture is for
viewing only.

## Flags

| Flag | Signal | Looks the same but is fine | Check |
|---|---|---|---|
| `dark` | Low average brightness and no bright points | A fade, a deliberate black | Is there anything to see before and after? |
| `covered` | Almost no detail and an even tone | Fog, a plain wall, a clear sky | Can you name what the picture shows? |
| `blurred` | The strongest edges are soft | A deliberate soft shot, rain on glass | Is the subject soft, or only the background? |
| `frozen` | No change between frames | A locked-off graphic | Does the sound continue? |
| `jittery` | Shake after the smooth camera path is removed | A chase, a rough road | Keep an exciting moment and note "worth stabilising". |
| `left_running` | Steady, plain and quiet at one end of a clip | A tripod shot, a time-lapse | Is there a subject? |
| `too_short` | Under half a second | None | Usually a mis-press. |

A `shake` status of `unknown` means the frames could not be matched, for
example through a train window. It never means "shaky". Look at the sheet.

Three things no flag can tell you. Check for them on every sheet:

- **Sideways or upside down.** Files do not always carry a rotation flag.
  Record it with `scan --rotate m017=90` (degrees clockwise). Leave a
  deliberate tilt alone.
- **Near duplicates.** Suggest the best take and list the rest as left out.
- **Private things.** Faces of strangers, screens, documents, number plates.
  Point them out to the user.

## Writing a reason

Every left-out range gets a plain reason and the sheet that shows it:
"Lens covered by a finger", with `sheets/scan-004.jpg`.

The thresholds are provisional. They come from synthetic clips and a small
number of real ones, from few kinds of camera.
