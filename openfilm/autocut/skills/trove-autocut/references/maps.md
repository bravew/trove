# Travel maps

A map is rendered to a video in `maps/<name>/` and placed as an ordinary clip with its sound. Agree on the stops, how the person travels between them, the look and the length before rendering. Trove's map guide is `../../python-runtime/trove-video-mapview/SKILL.md` from this skill's folder.

Write the stops and legs in a trip file in the project, then:

    openfilm trove-autocut map status
    openfilm trove-autocut map plan --args '["--trip","trip.json","--style","cartoon"]'
    openfilm trove-autocut map render --dir <name> --args '["--res","1080p","--qa"]'

Look at frames of the result before placing it. Use `"--res","4k"` for the final render.

    openfilm trove-autocut map place --clip maps/<name>/out.mp4

- Without a position it goes at the end of the film. `--at 12.5` puts it at that second on a track above. `--before-scene sc002` makes room for it and moves what follows.
- `--volume 0.4` lowers its sound.
- A map already in the rough cut comes with its export. Do not place it again.
- A changed route needs a new render, which gets a new file name. Place the new one and ask before removing the old clip.
- Pass on the credits in `maps/<name>/CREDITS.txt`.

## Online map services

The default engine draws on this computer. `--engine maplibre` and `--engine google` send stop names and positions to an online service, so ask first and name the service. Leave out homes and hotels unless the person wants them shown.

Google needs an API key. Never ask for it in chat, never put it in a command or a file, and do not repeat it if the person pastes it. Ask them to run this in their own terminal, where the input is hidden:

    node <folder of the plugin>/runtime/scripts/key.mjs set
