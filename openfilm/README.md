# Trove auto-cut for OpenFilm

This OpenFilm plugin builds a Trove rough cut inside an OpenFilm project and
opens it in the Cut panel as separate clips, titles, music and travel maps.

It is separate from the Trove plugins for Claude Code, Codex and other hosts.
Installing it does not change them.

## Install

From GitHub:

```sh
openfilm skill add https://github.com/bravew/trove/tree/main/openfilm/autocut
```

From a Trove checkout:

```sh
./setup --host openfilm
```

`./setup` without `--host openfilm` never installs this plugin.

Then, in OpenFilm:

1. Open **Mine in Community** and switch on **Trove auto-cut**.
2. Allow it to run and to write the files it lists.
3. In the project, check the tools and prepare the runtime:

   ```sh
   openfilm trove-autocut doctor
   openfilm trove-autocut install-runtime
   ```

`install-runtime` needs [uv](https://docs.astral.sh/uv/), npm and a network
connection. It downloads Python 3.12 and the locked Python and map packages. An
install from GitHub also downloads Trove's rough-cut and map code, pinned to one
commit. Only macOS has been tested.

## Use

Ask the OpenFilm agent for a rough cut of a folder, or run the steps yourself.
Keep the job in a visible folder such as `autocut/trip`. OpenFilm hides
`.openfilm/`, so a job placed there cannot be seen in the project.

```sh
openfilm trove-autocut roughcut --job autocut/trip --args '["ingest","footage"]'
openfilm trove-autocut export --job autocut/trip
```

The first command is one step of several. The agent runs the rest and shows you
the storyboard before it exports.

### After the export

`film.html` is the edit from then on. Exporting the job again keeps your changes
in Cut and adds what changed in Trove. If you and Trove changed the same thing,
yours stays and the export reports it.

Cut edits do not go back to the storyboard, so Trove's own MP4, Resolve and
Premiere exports will not have them. Finish the film in OpenFilm.

Collages and galleries arrive as finished video. You can move and trim them, but
not edit the photos inside.

The music and camera levels follow Trove's own mix, as volume points you can drag.
Final loudness is not normalised.

## Travel maps

Write the stops and legs in a `trip.json`, then run these inside the project:

```sh
openfilm trove-autocut map status
openfilm trove-autocut map plan --dir beijing-to-xian --args '["--trip","trip.json","--style","cartoon"]'
openfilm trove-autocut map render --dir beijing-to-xian --args '["--res","1080p","--qa"]'
openfilm trove-autocut map place --clip maps/beijing-to-xian/out.mp4
```

The map arrives as a video clip with its sound, at the end of the film unless you
pass `--at 12.5` or `--before-scene sc002`. To change the route, render it again:
the new video gets a new name and the old one stays.

Maps already placed in a rough cut come with its export, so do not place those
again. Each map folder has a `CREDITS.txt` with the credits its data and sounds
need.

Maps are drawn on your computer unless you name an online engine with `--engine
maplibre` or `--engine google`. Those send stop names and positions to online
services.

## Google Maps key

Offline map styles need no key. Google 3D maps do. Store it yourself, in your own
terminal, where the input is hidden. Replace `<plugin-folder>` with the full
path to the installed `trove-autocut` folder, keeping the quotes:

```sh
node "<plugin-folder>/runtime/scripts/key.mjs" set
```

Do not paste the key into a chat. The plugin reads it when it renders and does
not write it into the project.

## Uninstall

For an install made with `./setup`:

```sh
./setup --host openfilm --uninstall
```

For an install made with `openfilm skill add`, run `openfilm skills` to see its
full name, then `openfilm skill remove <owner/name>`.

Either way only the plugin is removed. Your projects, jobs and films stay.
