# Preview and MP4 progress

Use the skill's usual uv launcher. Give the user a copyable command with absolute paths quoted for their shell.

```sh
uv run --frozen --project "/path/to/trove-auto-cut/scripts" autocut progress --job "/path/to/trip-autocut" --follow
```

Run this in a separate terminal, including the Codex desktop terminal. Ctrl+C stops only the viewer. Omit `--follow` for one line. Use `--json` for a local status line or `--run ID` to inspect a previous run. The viewer follows the selected run until completion or loss of contact. Only one render can own the job's shared caches at once.

Claude Code can use background Bash and /tasks. Avoid Monitor and repeated shell prompts. In Codex CLI use /ps for background terminals and long empty waits (300000 ms where supported). For either host keep verbose results local and inspect findings and warnings at completion.

Picture percentage counts timeline frames in completed segments, including cache hits. Later stages show elapsed time. A stale heartbeat means status is uncertain. Check the original process before retrying. Only done indicates a successful render. Continue the normal preview review or final job check.

New jobs use -autocut. Existing -roughcut jobs and the roughcut launcher still work. The final movie is autocut.mp4.

## Files in JOB

| File | Holds |
|---|---|
| `analysis.json`, `analysis.md` | Measurements, visual notes, story and missing shots |
| `storyboard.md` | What the user reads and edits |
| `timeline.json` | The source of truth. Change it through the storyboard |
| `media.json`, `places.json`, `job.json` | Inventory, places, answers and clock corrections |
| `music.json`, `color.json`, `sync.json`, `ledger.json` | Beats, colour choices, camera sync, and b-roll rights |
| `revisions/` | Every earlier storyboard and timeline |
| `sheets/`, `signals/`, `audio/`, `cache/` | Can be made again |

The format is in `references/timeline-schema.md`.
