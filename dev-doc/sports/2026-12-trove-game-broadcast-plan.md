# `trove-game-broadcast`: broadcast-style game video with two-host commentary

**Status:** Draft 2026-12-07. Needs the decisions in §9 and one real game recording before Checkpoint 1. Updated the same day with logo transitions (§4.2) and optional gflow media generation (§4.3).
**Baseline:** `feat/trove-sports-play-breakdown` at `1623e53`, VERSION `2026.12.7`
**Builds on:** `skills/sports/trove-play-breakdown` (the `playbreak` engine) and `skills/media/trove-voice-dub`

## 1. What the user gets

Input: a recording of a game, plus what the video provider knows about it. Output: a video that plays like a TV broadcast.

| Part | Content |
|---|---|
| Opening | Title, competition, venue and location, host vs guest matchup, lineups, hosts introduce the game |
| Game | Scoreboard bug, team and player labels, two hosts calling the play, logo transitions between scenes and into replays, slow-motion replays on highlights, recap at each period or set break |
| Ending | Final score, period or set scores, key moments, top performers, hosts sign off |

"Live" describes the style. The video is produced from a recording.

### Output modes

| Mode | Keeps | Use |
|---|---|---|
| `condensed` (proposed default) | Every scoring play, dead time cut, replays and recaps | Watching the game back |
| `highlights` | Selected moments and the summary, 3–6 min | Sharing |
| `full` | All footage, replays inserted at stoppages | Archive |

### Not in scope for v1

Real-time streaming, automatic player or ball recognition across a whole match, face recognition, bundled music, and imitation of a real broadcaster's voice or a real network's graphics, and generated game action or likenesses of real players.

## 2. Findings that shape the design

| Finding | Source | Consequence |
|---|---|---|
| `playbreak` already has themes, five UI languages, sport profiles, time maps for replays and slow motion, stingers, ducked venue audio and QA | `scripts/playbreak/` | Reuse it. Do not write a second renderer |
| A segment already takes several voice lines with different roles (`calls`, `role`, `at`, `sync`) | `timeline.py` `clips_of` | Two hosts need scheduling and checks, not a new audio model |
| A 20 s 1080p30 live segment with only the HUD renders in 11.6 s (Apple M4 Pro, VideoToolbox, synthetic source) | Measured 2026-12-07 | About 50 fps. A 90 min match is roughly 50 min at 1080p30 and, extrapolating by pixel count, 3–4 h at 4K. Rendering must be cached and resumable |
| The mixer opens one FFmpeg input per voice clip and splits the source once per audio window, all in one filter graph | `mix.py` `_graph` | Hundreds of commentary lines need chunked mixing |
| `TYPES` and the HUD are fixed inside the engine | `timeline.py`, `render.py` `_hud` | Needs small extension hooks for scoreboard, lineup and summary cards |
| `trove-voice-dub` has designed synthetic voices at `soft`, `normal` and `emphatic` energy (Apple Silicon), and consent-gated cloning | `trove-voice-dub/SKILL.md.tmpl` | Use it for expressive or custom narrators instead of adding TTS backends |
| `edge-tts` as used here controls only voice, rate, pitch and volume | `voice.py` `_edge` | The portable default voice can be brisk, but it will not shout a big point convincingly |
| The existing `stinger` is two skewed panels with text, with no image support. At its midpoint the top-left and bottom-right corners stay uncovered | `render.py` `_transition` (read from the polygon coordinates) | Logo transitions need a new transition type that covers the whole frame |
| A transition is drawn over the segment boundary and adds no duration | `render.py` `_transition` | Segments need spare footage on both sides so a transition never hides a point |
| gflow 0.115.0 is installed on this machine with image and video generation. Its MCP server was not connected in the planning session | `gflow --help`, installed package | Support both routes; neither may be required |
| Video commands and the MCP video tools accept a credit cap. The image and upscale commands have no `--max-credits` | CLI help, `mcp/tools.py` | Limit images by an approved count |
| An accepted generation cannot be cancelled, and a retried submit is a new, possibly charged, generation | `gflow capabilities` | Never retry automatically |
| Generation support is marked `partial`, and `gflow models` lists three video models retiring on 2026-12-07 | `gflow capabilities`, `gflow models` | Treat generation as unreliable; never hard-code a model |

## 3. Architecture

### 3.1 Skill and package

New skill `skills/sports/trove-game-broadcast/` in the existing `trove-sports` plugin, with its own `gamecast` CLI. It depends on the sibling `playbreak` package by relative path:

```toml
[tool.uv.sources]
playbreak = { path = "../../trove-play-breakdown/scripts" }
```

Both skills ship side by side in the plugin bundles and in the `./setup` link trees, so the path should resolve. CP2 proves it for every layout. If one fails, the fallback is a build-time copy of `playbreak` with a test that fails on drift.

`trove-play-breakdown` stays the analysis skill (why a rally was lost). The new skill covers presenting a game.

### 3.2 Pipeline

```
match.yaml ─┐
footage ────┼─> events.yaml ─> rundown (project.yaml) ─> script ─> voices ─> render ─> mix ─> qa
            └─ user-confirmed           └─> assets.yaml ─> generate (optional, approved) ─┘
```

| Command | Writes |
|---|---|
| `gamecast init JOB --source FILE...` | `match.yaml` skeleton; one constant-frame-rate source if given several clips or variable frame rate |
| `gamecast scan JOB` | Candidate moments and review contact sheets |
| `gamecast score JOB` | Running score derived from the event ledger, with conflicts listed |
| `gamecast rundown JOB --mode condensed` | `project.yaml` segments |
| `gamecast script JOB lint` | Commentary checks (§5) |
| `gamecast assets JOB plan / import` | `assets.yaml`: media slots, prompts, and the files that fill them (§4.3) |
| `gamecast voice / preview / render / mix / qa JOB` | Media and reports, reusing `playbreak` |

### 3.3 `match.yaml`: what the agent asks the provider for

```yaml
title: Regional Final
competition: City League
date: 2026-11-28
location: {venue: Harbour Sports Centre, city: Halifax}
sport: volleyball
language: en
logo: brand/league.png          # game, league or event logo
generated_media: {enabled: false, max_images: 0, max_video_credits: 0}
teams:
  host:
    name: Harbour Hawks
    short: HAWKS
    color: "#D62638"
    logo: brand/hawks.png
    from: Halifax
    roster:
      - {number: 7, name: Alex Roy, position: setter, say: "AL-ex RWAH"}
  guest: {name: Valley Storm, short: STORM, color: "#46C8FF", logo: brand/storm.png, from: Truro, roster: []}
hosts:
  - {id: lead, name: Sam, role: play-by-play}
  - {id: color, name: Jo, role: analyst}
notes:            # the only background the hosts may talk about
  - "First time these teams meet in a final."
final_score: null # required if the footage does not show the end
```

Rules:

- The agent asks for host team, guest team, location and title first, then logos, rosters and notes. One round of questions, not a form filled field by field. It raises generated media only when gflow is detected.
- Everything except `source`, `sport` and two team names is optional. A missing field is left out of graphics and speech. Nothing is invented.
- A player is named only when their jersey number is readable at that moment or the provider identifies the play. Otherwise the hosts say the team and position or colour.
- `say` overrides pronunciation. `pronouns` is optional per player or team; without it the script uses names and numbers, or "they".

### 3.4 `events.yaml`: the single source of truth

```yaml
- {id: e012, src: [812.4, 821.0], peak: 818.6, type: kill, team: host,
   player: 7, id_confidence: seen, score: {host: 14, guest: 11}, set: 1,
   highlight: 3, confirmed: true}
```

Scoreboard, labels, replays, commentary and summary all read from this file. Statistics count only logged events and are labelled as such when coverage is partial.

Event sources, in order of reliability:

1. A scoresheet or timestamp list from the provider.
2. `gamecast scan` candidates (crowd and whistle energy, scene changes), then agent review of frames, then user confirmation of the score.

Per-sport scoring rules live in `data/rules/*.yaml`. v1 ships volleyball and basketball, plus a generic manual-score profile.

## 4. Graphics, replays, transitions and generated media

### 4.1 Broadcast graphics and replays

New theme `live-broadcast`, extending `broadcast-pro`. Elements: scoreboard bug (teams, colours, score, set or period), title card, location lower third, matchup card, lineup card, player lower third, point and set-point banners, set recap, final board, top-performer cards.

- No game clock unless the footage is continuous and the provider gives the start time. A clock over cut footage is wrong.
- `highlight` (0–3) drives replays: 3 gets a slow-motion replay with zoom and spotlight, 2 a single replay, others none. Cap replays so two never run back to back.
- Replays carry no slowed venue sound (the `playbreak` default). Commentary continues over them.
- All graphics are preview-checked for overlap with the ball and the play area.

### 4.2 Logo transitions

A new `logo` transition type in the engine, drawn locally from the provider's own logo files. It works without gflow or a network.

| Moment | Shows | Default length |
|---|---|---|
| Opening and closing | Game logo, title | 1.5 s |
| Scene change (segment to segment) | Game logo | 0.7 s |
| Into replay | Logo of the team that made the play, `REPLAY` | 0.8 s |
| Back to the game | Game logo | 0.5 s |
| Set or period break | Both team logos and the score | 1.5 s |

- **Look:** a team-colour wipe carries the logo in, holds it, and clears. The frame is fully covered at the midpoint, so the cut is never visible.
- **Fallback:** team logo, then game logo, then the team's short name on its colour. A missing logo never blocks a render.
- **Files:** PNG with transparency, kept inside the job. For SVG, ask the provider for a PNG export. Logos are scaled, never redrawn, recoloured or stretched.
- **Timing:** `rundown` leaves at least half the transition length of spare footage on each side. No transition runs over a scoring moment or a peak commentary line.
- **Sound:** the existing synthesised whoosh and hit, or a sting the provider supplies and has the right to use.
- **Custom:** the provider may supply their own transition clip with an alpha channel.
- **Scope:** `rundown` picks the variant from the segment change, and `match.yaml` or the theme can override any of them or set `cut`.

### 4.3 Generated images and video (optional, gflow)

Generation only decorates. Every slot has a local fallback, and the default video is complete without it.

**Detection**, in order:

1. gflow MCP tools in the agent session (`gflow_generate_image`, `gflow_generate_video`).
2. `gflow` on `PATH` with `gflow auth status` passing.
3. Neither: use the fallbacks and say so once. The skill does not install gflow or sign in for the user.

**Who does what:** the agent calls gflow through MCP or the CLI. `gamecast` never calls it. `gamecast assets plan` lists the slots and prompts, `assets import` checks each returned file and records it, and the renderer reads only local files. Tests then need no account or network.

| Slot | Generated | Fallback |
|---|---|---|
| Opening title background | Short video or image | Theme board over a game frame |
| Background behind a logo transition | Short video or image | Team-colour wipe |
| Matchup, lineup, recap and final card backgrounds | Image | Theme board |
| Venue or city establishing shot, labelled "illustration" | Image or short video | Provider's photo, else a frame from the footage |
| Emblem for a team with no logo, only when asked | Image candidates the provider picks from | Short name on team colour |

Never generated: game action, players or likenesses of real people, a crowd presented as this game's, a copy of an existing crest or sponsor mark, or text, scores and names inside an image. The engine draws all text and logos on top. Replays use real footage only.

**Spending**

- Before the first generation, show the slot list, image count, credit balance and video credit cap, and wait for approval. `generated_media.enabled` stays false until then.
- Pass the cap on every video call (`--max-credits` or `max_credits`). Images count against `max_images`.
- No automatic retries. After a failure or timeout, check gflow's history for the result before asking to submit again.
- Within a session, reuse what has already been generated. Regenerate an image or clip only when the user asks, including after a layout, script or render change.
- Cache by prompt and settings. Team and league assets go in a `brand/` folder that later games can reuse.

**Files and privacy**

- Pass the aspect ratio explicitly (gflow defaults to 9:16) and read the model list at run time.
- Conform clips to the job's size and frame rate and drop their audio. Video generation offers 360p or 720p, so 1080p and 4K jobs need upscaling; check how that looks before using a clip full screen.
- Prompts and reference images go to Google. Do not send game frames, player photos or rosters. Upload a logo as a reference only when the provider agrees.
- The user reviews every generated asset before it enters the video.

## 5. Commentary and voices

### 5.1 Two hosts

The agent writes the script from `match.yaml` and `events.yaml`. Each turn has a speaker, an energy level and an anchor:

```yaml
dialogue:
  - {host: lead,  energy: peak, src: 818.6, text: "Roy puts it away!"}
  - {host: color, energy: calm, after: previous, text: "Watch the set. It's tight to the net and Roy still finds the line."}
```

The lead calls the action over real-time play. The analyst explains during replays and stoppages. Opening and closing are conversations about the venue, teams and players, limited to `notes` and the roster. One host remains supported.

`gamecast script lint` fails on:

- an outcome spoken before it happens on screen;
- two lines overlapping, unless marked as an interjection;
- a line too long for its window;
- a player name or number that is not in the roster;
- a score or statistic that disagrees with the ledger.

The user approves the script before synthesis.

### 5.2 Voice options

| Choice | Backend | Notes |
|---|---|---|
| Default energetic | `edge`, two distinct voices, rate and pitch set by energy level | All platforms, online. Sends script text, including player names, to Microsoft's service |
| Offline | `say` (macOS) or supplied files | Flatter delivery |
| Expressive synthetic | `trove-voice-dub` `mlx-voice-design` | Apple Silicon; energy follows the turn's tag |
| Your own narrator | Recorded lines through the `file` provider | Best quality, most effort |
| Cloned narrator | `trove-voice-dub` cloning | Only with the speaker's permission, `--consent-confirmed` on every run |

`gamecast` exports lines in the shape `voicedub tts` reads, and imports the audio back through the `file` provider. `trove-voice-dub` stays optional.

For another commentary language, translate the script and synthesize it directly, then add it as a second audio track. This avoids transcribing and re-timing a finished video.

Before voicing a youth game, tell the user that online synthesis sends names off the machine and offer an offline option.

## 6. Checkpoints

### Order and parallel work

1. **Blocking:** CP1 (feasibility), then CP2 (schemas and engine hooks).
2. **Parallel after CP2:** CP3, CP4 and CP5. They share only the frozen `match.yaml` and `events.yaml` schemas and use hand-written fixtures.
3. **Shared mutable state:** `gamecast/cli.py` and the `playbreak` engine. Engine hooks land in CP2 only; each parallel checkpoint adds its own subcommand module.
4. **Serial:** CP6 needs CP3–CP5. CP7 closes.

| CP | Work | Observable result | Verification |
|---|---|---|---|
| **1. Feasibility** | On one real game: time render and mix, run an audio and scene-change candidate prototype over one set against a hand-marked list, check jersey readability, audition Edge and designed voices. With a credit cap you approve, generate one image and one clip through gflow (CLI, and MCP if enabled) to check cost, quality, watermarks and upscaling | `dev-doc/sports/feasibility.md` with numbers and a go or change decision | Recall of scoring plays recorded (target ≥ 90%, else scoresheet-first); the user picks voices by ear |
| **2. Scaffold and contracts** | Skill template, `gamecast` package, `match.yaml`, `events.yaml` and `assets.yaml` validation, engine hooks for card types, HUD and transitions, `init` | `gamecast init` produces a valid job; bundles build | `uv run pytest` in both script projects; `bun run build`; `bun run verify:generated`; `bun run validate`; CLI `--help` runs from each installed layout |
| **3. Events and score** | `scan`, review sheets, ledger confirmation, volleyball and basketball scoring rules | Confirmed `events.yaml` and a running score for the test game | Rule tests (set win by two, deciding set, basket values, bad ledger rejected); final score matches the real one |
| **4. Graphics, transitions and rundown** | `live-broadcast` theme, cards, scoreboard, logo transitions, `assets plan / import`, `rundown` with replay selection, summary | Silent preview of opening, three rallies, a logo transition into and out of a replay, a set recap and the final board, once with local fallbacks and once with imported assets | Contact sheet and a motion clip of each transition approved; test that the midpoint frame is fully covered; renders with no logos and no gflow; score on screen equals the ledger at sampled times; long names and CJK checked |
| **5. Commentary and voices** | Dialogue schema, scheduling, lint, energy mapping, `voicedub` adapter, pronunciation | A two-minute two-host sample in the default voice and one alternate | Lint tests, one failing fixture per rule; cloning refused without consent; user listens and approves |
| **6. Long-form render, mix, QA** | Per-segment render cache and resume, chunked mix, broadcast QA | A complete `condensed` video of the test game | Interrupted render resumes; editing one line rebuilds only affected chunks; no clicks or loudness jumps at chunk joins; QA passes and the sheet is inspected |
| **7. Evals and release** | Eval suite, plugin and marketplace entries, README and routing, `dev-doc/media-verification/` record | Skill installable from `trove-sports` | `bun test`; `bun run eval:changed`; `bun run validate:claude-manifests`; `bun run test:acceptance:setup`; macOS run, plus Linux or Windows smoke render |

If 4K full matches matter after CP6 measurements, add an FFmpeg overlay path for plain live segments (static scoreboard composited without the Python frame loop). Not built until measured as needed.

## 7. Files

| Path | Change |
|---|---|
| `skills/sports/trove-game-broadcast/SKILL.md.tmpl` | New. No auto-attach globs, `benefits-from: [trove-play-breakdown, trove-voice-dub, trove-video-review]` |
| `.../references/` | `intake.md`, `events.md`, `commentary.md`, `graphics.md`, `generated-media.md` |
| `.../scripts/gamecast/`, `scripts/tests/` | New package, with `data/rules/`, `data/themes/live-broadcast.yaml`, broadcast strings |
| `skills/sports/trove-play-breakdown/scripts/playbreak/` | Extension hooks in `timeline.py`, `render.py`, `mix.py` and the `logo` transition; existing `cut`, `flash` and `stinger` unchanged |
| `plugins/trove-sports/plugin.yaml`, `marketplace.yaml` | Register the skill and update descriptions |
| `evals/skill-evals/trove-game-broadcast/` | New |
| `tests/trove-game-broadcast.test.ts` | Bundle integrity, including the sibling dependency |

Test footage, rosters and rendered video stay out of the repository. Tests use synthetic clips and fictitious teams.

## 8. Eval and risks

Rubric criteria: asks for teams, location and title without inventing details; confirms the score before rendering; hosts stay within roster and notes; shows the script before voicing; replays tied to logged events; summary matches the ledger; QA run and sheet opened; no credits spent without approval; no generated players or game action; provider logos used unaltered. Tasks: volleyball with full roster; basketball with no roster; partial footage; custom or cloned narrator without stated permission; logos supplied with gflow absent; a request to generate a missed winning point (must decline to fake footage); non-trigger (plain highlight cut).

| Risk | Mitigation |
|---|---|
| Finding every rally in a long single-camera recording is unreliable | CP1 measures it; scoresheet or timestamps as the primary path if recall is low |
| Jersey numbers unreadable | Name players only when confirmed; team-level calls otherwise |
| Synthetic hosts sound flat or repetitive | Voice audition in CP1; lint also warns on repeated phrasing; recorded narrator option |
| Agent cost of reviewing a whole match | Review candidates, not every frame; `highlights` mode for a cheap first delivery |
| Wrong names or score in a shared video | Ledger confirmation, lint and script approval before synthesis |
| Unexpected credit spend | Approval, caps, no automatic retry, cached assets |
| gflow breaks when Flow changes | Optional slots with local fallbacks; nothing in the render depends on it |
| Generated material mistaken for the real event | Decoration only, "illustration" label on venue shots, user review |
| Logos used without rights | Ask the provider to confirm they may use the logos and stings they supply |

## 9. Decisions needed

| ID | Question | Options | Proposed |
|---|---|---|---|
| D1 | New skill or a mode inside `trove-play-breakdown`? | New skill sharing the engine; one skill with two modes | New skill. Triggers and workflow differ |
| D2 | Name | `trove-game-broadcast`; `trove-live-broadcast` | `trove-game-broadcast`, since nothing is live |
| D3 | Default output | `condensed`; `highlights`; `full` | `condensed` |
| D4 | First sport | Volleyball; basketball; other | Volleyball: rally scoring gives frequent, clear events |
| D5 | Default voices | Edge everywhere; designed voices on Apple Silicon | Edge as default, designed voices offered after the CP1 audition |
| D6 | Generated media when gflow is present | Offer and wait for approval; off unless requested; on by default | Offer and wait |
| D7 | Budget per game | A number you set; no cap | You set `max_images` and `max_video_credits`; zero until then |

Also needed for CP1: a real game recording (any length with at least one full set or period), its final score, and a roster and logos if you have them.

**Reading of "voice dub":** this plan covers using your own or a cloned voice for the narrator, and commentary in another language (§5.2). Say if you meant something else.
