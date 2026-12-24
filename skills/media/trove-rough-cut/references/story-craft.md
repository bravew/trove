# From sheets to a first cut

Read this before writing `draft.json` and before answering a request that
changes the story.

## Visual review before the draft

`analyze` writes `analysis.json` and `analysis.md`. `chapters` groups files by
capture time and place. For each video, check the shake estimate, flags,
median frame difference, possible speech share and unflagged ranges of at
least two seconds. A static camera may be filming a crucial moment. A night
scene may look like a covered lens. For photos, compare sharpness only within
a burst. `detail` measures edges, not importance.

Open every sheet. Record what you saw in `JOB/notes.json`, for example:

```json
{
  "files": {
    "m001": {"kind":"wide", "what":"A boat rounds the pier", "use":[{"in":"4.5", "out":"9", "why":"Reveals the port"}]},
    "m002": {"kind":"detail", "what":"A hand on the mooring rope"},
    "m003": {"skip":"Duplicate of m002 with the hand cut off"}
  },
  "story":"Follow the boat into port, then cut to the rope pulling tight.",
  "missing":[{"scene":"Arrival", "what":"View from the quay", "why":"Show who is waiting", "search":"quay crowd wide daylight", "where":"Local folder, then Pexels"}]
}
```

Run `analyze --notes JOB/notes.json`. You can add notes in batches. A file's
new note replaces its old one. Supply the complete `missing` list when you
change it. Use `[]` if nothing is missing. No note authorizes a search.
Never put identifying details, exact positions or file paths in search terms.

Use `story` and `use` as the basis of the draft below. Check cuts against the
actual frames and speech. `storyboard build` includes the ideas once the
review is complete. Set `broll_ideas` in the draft to override them. Scene
strips show source pictures, not final titles, crops or grading. Missing or
offline media can leave a gap in a strip. Check each label against its row.

## Choosing

1. Read every sheet in capture order. Note what happens, not what is visible:
   "the boat leaves", not "boat".
2. Keep a shot that shows a place for the first time, a face reacting, an
   action from start to end, or a detail that explains the place. Leave out
   the second-best take, and say so.
3. Give each kept shot a reason in `what`. If the only reason is "it looks
   nice", it is b-roll or it goes.
4. Look closer with `sheet ID --from --to --fps 5` when a cut depends on a
   few frames, for example a hand, a door or a ball.

## Ordering

- Capture order is the default. When you move a scene, write why in the notes.
- Open with the shot that makes somebody stay, usually 3 to 8 seconds. It may
  come from later in the trip.
- One scene is one place or one idea. Start it wide, then go closer. Two wide
  shots in a row feel like a restart.
- End on a view, a goodbye or a sound that fades. Do not end on a cut-off word.

## Lengths

| Shot | Usual length |
|---|---|
| Detail or reaction | 1.5 to 3 s |
| Ordinary action | 3 to 6 s |
| Wide view or arrival | 4 to 8 s |
| Somebody speaking | As long as the sentence |
| Photo | 2.5 to 4 s |
| Title | About 0.3 s a word, at least 2 s |

A person needs about two seconds to understand a new wide view. Speed comes
from shorter middles, not from removing every pause.

## Cutting

- Start after the camera settles and end before it swings away.
- Cut during a movement, or when the eye has seen enough. Avoid cutting between
  two nearly identical views of one subject: change the size or cover the join.
- Never cut inside a word. `preview` lists cuts that land in speech and the
  nearest pause. A transcript helps and is never required.
- Use `cut` by default. A dissolve says that time has passed.
- B-roll goes over speech that continues, and shows what is being said.

## The draft

`storyboard build --from draft.json` turns this into a timeline. Times are
seconds or `H:MM:SS.mmm`. The script snaps them to frames.

```json
{
  "title": "Montreal, October 2026",
  "assumptions": ["YouTube, 16:9", "length follows the footage"],
  "scenes": [
    {
      "title": "Old Port at sunset",
      "items": [
        { "media": "m014", "in": "12.4", "out": "17.2", "what": "Kids reach the rail" },
        { "media": "m020", "in": "3", "length": "2.5", "over": true, "offset": "1", "what": "Boat passes" },
        { "media": "m031", "length": "3", "what": "Skyline", "move": "push-in", "transition": "dissolve 0.4" },
        { "type": "title", "text": "Two days later", "length": "2" }
      ]
    }
  ],
  "left_out": [
    { "media": "m015", "in": "0", "out": "41", "reason": "Lens covered", "evidence": "sheets/scan-004.jpg" }
  ]
}
```

- `media` takes an id, a path or a unique file name.
- `over` puts the item on top of the shot before it. The sound underneath
  continues.
- `place` takes a pin id or a name. Without it, the scene uses the pin that
  most of its footage belongs to.
- `assumptions` lists every question that was not asked.
- List every range you rejected. The user can restore it by its ID.
- A new draft for an existing job must keep locked shots under the same id.
  Prefer editing the storyboard, because a draft replaces the whole order.

## Answering a request

The user writes in plain words, in chat or under "Requests". Change
`storyboard.md` the way the user would, run `storyboard check`, show the
changes, then run `storyboard apply --done "1=what you did"`. To add a shot, add
a row with an empty ID. Start `What` with `Over from 1.2 s:` to lay it over the
shot above. If a request could mean two things, ask before changing anything.
