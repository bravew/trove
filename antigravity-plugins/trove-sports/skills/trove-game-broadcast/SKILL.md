---
name: trove-game-broadcast
description: "Produce a TV-style broadcast of a recorded ball game: a scoreboard, team and player labels, one or two live-show hosts, real-footage slow-motion replays, game/team-logo transitions, match intro and closing score summary. Uses a confirmed event ledger. Optional gflow images and video for decorative plates. Use when: make a recorded volleyball or basketball game look like a TV broadcast; add two sports hosts, score graphics, replays and a game summary; build a condensed ball-game broadcast with team-logo scene transitions."
compatibility: "Requires Python 3.11–3.13, uv, FFmpeg and ffprobe. Mac, Linux or Windows. Optional gflow MCP or CLI for generated decoration."
metadata:
  trove-category: sports
  trove-category-label: Sports
---
<!-- AUTO-GENERATED from SKILL.md.tmpl — do not edit directly -->
<!-- Regenerate: bun run build:skills -->
> **Paths:** `[skill-dir]` is the directory that contains this SKILL.md. It is not an environment variable. Replace it with that directory's absolute path (quoted, since it may contain spaces) before you run a command or open a file.


## Session Init

This skill ships Trove conventions. Prefer existing project patterns over generic best practices when they conflict.

# Game broadcast

Make a recording feel like a live show without inventing anything that happened. The
`gamecast` CLI is in the skill's `scripts/` uv project and uses the adjacent
`trove-play-breakdown` engine. Keep job files outside the installed skill directory.

## Intake

Ask for the source, sport, **host and guest teams**, game title and location. Ask for
optional competition/date, team/game logos (PNG), a scoresheet or timestamp list,
final score, rosters with jersey numbers, player pronunciations, and host voices. One
question batch is enough. If something is missing, leave it out instead of guessing.
Volleyball and basketball have scoring rules; other games use `generic`, with manual
points per event. Use a timestamped scoresheet as the primary source; `scan` finds
*possible* moments, not scoring plays. See [intake](references/intake.md) and
[events](references/events.md).

```bash
uv run --frozen --project "[skill-dir]/scripts" gamecast doctor
uv run --frozen --project "[skill-dir]/scripts" gamecast init JOB --source VIDEO --sport volleyball --host HOME --guest AWAY
uv run --frozen --project "[skill-dir]/scripts" gamecast events JOB import scores.csv
uv run --frozen --project "[skill-dir]/scripts" gamecast score JOB
```

Edit `JOB/match.yaml` and `JOB/events.yaml`; review the video around every proposed
score. Set `confirmed: true` on each observed or provider-confirmed event, and compare
the computed score with the provider's final score before proceeding. When the footage
starts partway into a game, set `opening:` or mark a `gap` in events; label partial
statistics. Name a player only when their jersey number is readable or the provider
identified the play.

## Rundown and script

```bash
uv run --frozen --project "[skill-dir]/scripts" gamecast rundown JOB --mode condensed
uv run --frozen --project "[skill-dir]/scripts" gamecast script JOB draft
uv run --frozen --project "[skill-dir]/scripts" gamecast script JOB lint
uv run --frozen --project "[skill-dir]/scripts" gamecast script JOB export
```

`rundown` writes `JOB/build/rundown.yaml`: intro, matchup, optional lineup, logged
plays, slow-motion replays, period recaps and a closing score card. Inspect it and
edit `script.yaml` with brief two-host conversation about the venue, teams and players
using only verified details. Place outcome calls at the scoring moment (`src:`);
analyst lines fit in replays. `script lint` checks names, score, early outcomes,
overlaps and duration. Show the user the exact script and voice samples before
synthesis. Once they approve, run:

```bash
uv run --frozen --project "[skill-dir]/scripts" gamecast script JOB approve --approved-by-user
```

Approval binds to the script's bytes; an edit requires approval again. See
[commentary](references/commentary.md) for voices and optional dubbing.

## Visual package and optional gflow

The `live-broadcast` theme draws a scoreboard and logo wipes. Put provided logos
under `JOB/brand/` and name them in `match.yaml`; when none exists, use a short team
name in its colour. The replay transition shows the team that made the play.
Scoreboard and result cards come from the confirmed ledger, never generated art.
Preview moving transitions as well as stills; they must not hide the scoring moment.
See [graphics](references/graphics.md).

Optional generated backgrounds and establishing shots use **gflow MCP tools if
connected**, else the gflow CLI when installed and authenticated. `gamecast` only
plans, imports and validates local files; the agent calls gflow. Ask before spending
credits or uploading a logo. The per-game budget starts at eight images and 200 video
credits, with a 200-credit cap on each video call. These are ceilings, not an instruction
to generate. Show the slot list and balance first. Reuse assets already generated in
this session; regenerate only if the user asks. Never generate game action, real
players or a crowd represented as this match. The video works without gflow.
See [generated media](references/generated-media.md).

## Render and check

```bash
uv run --frozen --project "[skill-dir]/scripts" gamecast preview JOB
uv run --frozen --project "[skill-dir]/scripts" gamecast voice JOB
uv run --frozen --project "[skill-dir]/scripts" gamecast render JOB --fps 30
uv run --frozen --project "[skill-dir]/scripts" gamecast mix JOB
uv run --frozen --project "[skill-dir]/scripts" gamecast qa JOB
```

`render` defaults to the recording's own resolution (4K in, 4K out); pass
`--size 1080p` only when a smaller file is wanted. It caches segments and resumes
after interruption; `mix` caches sound per
segment. The default is HEVC at a balanced delivery bitrate (22 Mb/s for 4K30),
with H.264 (36 Mb/s) where HEVC cannot encode; pass `--codec h264` for players
that need it. For the final render, look at `JOB/qa/contact-sheet.jpg`, watch representative
plays, slow motion and logo transitions at full size, and listen at joins. Numeric QA
alone cannot prove the score, identities or timing. Report resolution, duration,
encoder, QA results, output path and any footage or roster gaps. For an independent
visual check use `trove-video-review`.

**Scope:** A tactical why-this-play-failed analysis routes to `trove-play-breakdown`.
Plain trimming and highlight cutting without commentary, score graphics or match
story route to `trove-video-edit` or `trove-ffmpeg`.
