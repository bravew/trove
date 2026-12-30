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

## Know the trip first

A cut that only follows the clock is a list of clips. Before proposing a story,
work out and record under `context`:

| Find out | From |
|---|---|
| Days, times and the order of places | Capture times, GPS, station and shop signs, tickets, screens |
| What each place is | Signs in the picture first, then a web search for that name |
| Weather and events on those dates | Sweat, umbrellas and what people say, then local news and weather reports |
| Who is there and how they relate | What they call each other. Faces and age prove nothing |
| What the people care about | Repeated words, jokes, complaints, what they film twice |
| How it changes | A plan that failed, a promise, a fear, something that comes back later |

```json
{
  "context": [
    {"fact":"Night train from Porto on 3 May", "evidence":"m031 at 4 s, departure board", "sure":"confirmed"},
    {"fact":"It rained all day", "evidence":"web: weather report for that date; m033 wet ground", "sure":"likely"},
    {"fact":"Whether the two adults are a couple", "evidence":"never said", "sure":"unknown"}
  ],
  "interview": [
    {"question":"What should lead?", "options":["The missed train", "The food", "The two cities"], "answer":"The missed train"}
  ]
}
```

- `confirmed` is seen, heard or told by the user. `likely` rests on research or
  inference, so word it carefully on screen. `unknown` has to be asked.
- Search only public facts: the place, the date, the event. Never send names,
  faces, file names, a home, a hotel or exact coordinates.
- A sign outranks a search result. If the two disagree, ask.

## The interview

Write each option from this footage, never from a stock list. "People lead: the
missed train and the rain jokes" is an option. "Cinematic" is not.

- Offer stories that differ in what leads: the people, the places, the clock or
  one subject. Name the clips behind each.
- Say what a choice costs: "vertical crops the wide shots".
- Ask about people before naming a relationship, and offer "keep it unsaid".
- Keep people's names out of titles, subtitles and file names unless the user asks
  for them. A name they give you to explain who is who is not a request to show it.
  If they do want names, show a still of each person with the name before you render.
- List private or unkind moments you found, such as somebody asleep, a child, a
  stranger's face or a joke at someone's expense, and ask which to leave out.
- Offer openings taken from real moments, and say what each would show.
- For a trip with several places, ask whether a map should show the way, and in
  which look. See `references/map-pins.md`.
- Two rounds of up to four questions are usually enough. Ask again later when
  something new is uncertain.

## Give it a line

Write the film in one sentence with a change in it: "They miss the last ferry,
and the night they did not plan becomes the best one." Then:

- Set up the promise or question early, let it return, and pay it off late.
- Each scene moves that line or explains a place it needs. Cut the rest.
- Tell strangers where and when they are at each jump in place or day.
- Alternate: a loud scene and a quiet one, a wide place and a face.

## Titles, voices and effects

Titles are animated labels. A new film starts with `ribbon`; a title that stands
alone becomes a `chapter` over a dark, soft view of the shot beside it.

| Style | Use |
|---|---|
| `ribbon` | A band from the edge: places and days, the usual choice |
| `stamp` | Ink on paper, a little turned: arrivals, travel, food |
| `ticket` | A stub and a paper card: stations, shows, museums, markets |
| `lower-third` | A bar and two quiet lines: people, documentary, photo films |
| `chapter` | Large and centred with a rule: a new day or part |
| `postcard` | Holiday lettering with a sea-blue outline and coral drop shadow: cruises, beaches, resorts. It also serves a title on its own. On macOS it uses Wawa SC and SignPainter unless the film sets its own fonts |
| `plain`, `label`, `big`, `poster` | Still words: a sentence low down, a small corner tag, a jump in time, a punchline under faces |

Each label takes its colour from the footage under it, stands in the calmest
corner, keeps 5% from every edge and brings a ground of its own when its words
could not be read. The storyboard records what was measured, so every export
shows the same label. Choose on the film's own pictures, never from the names:

```sh
... labels --stills --job JOB                   # one sheet: every style, coming in and at rest
... labels --style stamp --job JOB              # for every title without a style of its own
... labels --accent "#c42c1e" --motion fade --job JOB
... shot t004 --style ticket --position top-right --job JOB   # one title; --style film undoes it
```

- Motions are `slide`, `rise`, `wipe`, `pop` and `fade`; places are the four
  corners, the four sides and `center`. Give them only when the user wants
  something else than the style's own motion and the measured place.
- One style for the whole film, and at most one other for a reason, such as
  `chapter` for new days. Ten styles in a film look like a sampler.
- In a draft, `"labels": "stamp"` or `{"style", "motion", "position", "accent"}`
  at the top sets the film's, and the same keys on a title set its own. In
  `storyboard.md` they are words in the last column, `Style`.
- A cut made before labels keeps its plain titles until `labels --style` is run.
- Without Node.js and Chrome a simpler label fades and slides. The notes say so.

`" // "` separates the main line from a smaller second line. Check that no
title covers a face or repeats what is heard. A title must be true: use "Coffee
stop" when the name of the cafe is not certain, and give a quote only to
the person who said it.

Subtitles live in `JOB/subtitles.json`, in source seconds, so they follow the
shot when the cut changes. Each line can carry one or two languages:

```json
{"schema": 1, "show": true, "lines": [
  {"media": "m007", "in": "4.0", "out": "5.5", "text": ["Did we miss it?", "On l'a raté ?"]}]}
```

Tell the user which lines are your reading of unclear speech.

Decide for each shot who is heard. Music goes fully off under speech and under
shots you mark `"sound": "lead"`, and the camera's sound is a quiet background
everywhere else. Give `lead` to good natural sound, such as a seller's call or a
train announcement. Mute shots whose talk or noise has nothing to do with the
scene (`"mute": true`), and lift the quiet voices that matter (`"gain": 6`).
Loud peaks are limited where they happen. See "Music and the camera's own
sound" in `music.md`.

`derive` makes a new clip from a source range: `--freeze`, `--speed`,
`--zoom 1:1.6 --focus 0.4,0.3` to move closer, or `--title` for an opening
title behind the skyline (see `scenes.md`). Only a closer view and a title
keep sound.
Give each effect a reason: a freeze for a punchline, speed for a dull walk, a
slow move closer for a reaction. A film in which every shot has one looks
restless.

**Fonts that suit the place.** System fonts look plain on a travel film. Offer a
pair that fits the trip, such as a Chinese brush face with a Latin serif for a
trip to China, and show samples on the film's own frames before choosing. Use
only fonts whose licence allows it (for example OFL fonts from Google Fonts),
keep them with their licence in `JOB/fonts/`, and set them in the draft:

```json
"title_font": {"cjk": "fonts/mashanzheng/MaShanZheng-Regular.ttf",
               "latin": "fonts/cormorantgaramond/CormorantGaramond.ttf",
               "latin_weight": "SemiBold", "latin_scale": 1.15, "accent": "#c42c1e"}
```

For a cut that already exists, put the same object in a file and run
`storyboard fonts --from JOB/fonts.json`; `--from off` returns to the system fonts.

A brush font often lacks punctuation; the missing letter is taken from the
other font, then from the system.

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

### The whole film

If the user named a length, keep to it. If not, judge one and say why. Do not
fall back on a round number.

1. List the moments that earn their place: the turn in the story, a real line,
   a view nobody should miss. Drop repeats of the same idea.
2. Add up what each needs from the table above. That sum is the honest length.
3. Check it against the goal. A film for strangers must keep moving, so cut the
   weakest third first. A family record can breathe. A vertical short is
   usually under 60 seconds. A shop display needs one calm loop.
4. If a scene has only one good shot, shorten it or join it to another. Never
   stretch thin material to reach a length.

Write the result as `length_reason` in the draft, in one plain sentence such as
"14 strong moments in 5 places, kept brisk for YouTube". It appears in the
storyboard and in the results of `preview`, `check` and `export --to mp4`.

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
  "assumptions": ["YouTube, 16:9"],
  "length_reason": "14 strong moments in 5 places, kept brisk for YouTube",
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
- `gain`, `mute`, `sound`, `labels` and a title's `style` are described above.
- List every range you rejected. The user can restore it by its ID.
- A new draft for an existing job must keep locked shots under the same id.
  Prefer editing the storyboard, because a draft replaces the whole order.

## Answering a request

The user writes in plain words, in chat or under "Requests". Change
`storyboard.md` the way the user would, run `storyboard check`, show the
changes, then run `storyboard apply --done "1=what you did"`. To add a shot, add
a row with an empty ID. Start `What` with `Over from 1.2 s:` to lay it over the
shot above. If a request could mean two things, ask before changing anything.
