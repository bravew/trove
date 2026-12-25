# Third-party provenance

Trove records machine-readable provenance and lock state in `upstream.yaml`.
This file provides the corresponding human-readable attribution.

## Vercel Agent Skills

The React performance, React Native, and React view-transition skills are
adapted from [vercel-labs/agent-skills](https://github.com/vercel-labs/agent-skills).
Each selected upstream skill declares the MIT license in its `SKILL.md`
frontmatter. The upstream repository did not contain a top-level license file
when the evidence revision in `upstream.yaml` was reviewed.

Trove renames the skills, injects marketplace guidance, maps upstream `rules/`
files to `references/`, and maintains local changes as patch sets. See each
artifact entry in `upstream.yaml` for the selected files and exact revision.

## ffmpeg-skill

`trove-ffmpeg` in `trove-media` is vendored from
[kajisho5/ffmpeg-skill](https://github.com/kajisho5/ffmpeg-skill) at
`041d3f3a8ef97c76a248ea68db72eff2271f3cf9` (4.40.16), under the MIT license.
The 3.0 release requires FFmpeg 6.1 or newer and Python 3.10 or newer, and it
changed the cut defaults; the Trove front states both requirements.

**Trove redistributes upstream code, not only adapted prose.** The selection
carries upstream's `scripts/` Python engine (42 tools plus shared modules),
`references/`, and `templates/`, byte-for-byte apart from four recorded
`replace-literal` transforms and `upstream-patches/trove-ffmpeg/local.patch`.
The patch adds opt-in 10-bit HEVC and ProRes output to `color.py` for LUTs,
HDR-to-SDR conversion, and primary correction. `references/LICENSE.md`
carries the upstream MIT notice, and `THIRD_PARTY.md` and `upstream.yaml`
record the pinned revision, so the notice obligation travels with every host
bundle.

Upstream's own `SKILL.md` exceeds the Trove body budget, so it is byte-synced to
`references/runtime-spec.md` and a Trove-authored `SKILL.md.tmpl` front (kept
outside the sync lock) points at it. The transforms exist because the vendored
tree relocates `templates/` into `scripts/` and moves the spec under
`references/`; each fails closed if upstream renames the line it matches.
`scripts/_contract.py` (the CLI contract, about 288 KB) is over the manifest's
256 KiB per-file limit, so this artifact alone raises `maximum_file_bytes` to
384 KiB.

The engine has an opt-in local usage log (`FFMPEG_SKILL_USAGE_LOG`), off by
default, that records tool names, option names, and exit status, never paths or
values, under `~/.local/state/ffmpeg-skill/`. `references/architecture.md`
mentions upstream's `mcp/server.py`, which is not vendored.

The following upstream directories are deliberately not vendored: `mcp` (a
contract-derived MCP server, deferred with a path rewrite in plan §5.5), `docs`,
`assets`, `evals`, `tests`, `demos`, `examples`, `bin`, `.claude`, and `.github`.
They are omissions by decision, and `upstream.yaml`'s `not_vendored` list records
them.

## diagram-design

`trove-diagram-design` in `trove-design` is vendored from
[cathrynlavery/diagram-design](https://github.com/cathrynlavery/diagram-design)
at `f2013f5efdaedc65706aaf4fecedce7687c1223e` (2.6), under the MIT license.

**Trove redistributes upstream code, not only adapted prose.** The selection
carries upstream's `references/`, ten of its Python `scripts/`
(self-check, geometry and problem-investigation verifiers, SVG, PNG, and PDF
export, and the draw.io, Mermaid, Excalidraw, and PlantUML extractors), and from
`assets/` the five HTML templates and `icons.html`, byte-for-byte except for
one local patch to `references/runtime-spec.md`.
`references/LICENSE.md` carries the upstream MIT notice, so the notice
obligation travels with every host bundle.

Upstream's own `SKILL.md` exceeds the Trove body budget, so it is byte-synced to
`references/runtime-spec.md` and a Trove-authored `SKILL.md.tmpl` front (kept
outside the sync lock) points at it.

Deliberately not vendored: the example gallery (`assets/example-*.html` and
`assets/index.html`, about 4.4 MB), which exceeds the manifest's artifact size
limit. `upstream.yaml`'s `not_vendored` list records the omission. PNG export
uses Playwright, an optional external tool that Trove neither ships nor
installs.

Also excluded: `scripts/mcp_server.py`, an MCP server that writes exports
beside any HTML path it is given, and `scripts/report_issue.py`, which files
GitHub issues under the user's `gh` login. The local patch drops both from the
helper list and replaces the issue-filing procedure, including an environment
switch that let the agent submit without asking, with an instruction to describe
the failure and give the user the upstream issues link.

## cinetic

`trove-cinetic-studio` in `trove-media` is vendored from
[Leonxlnx/cinetic](https://github.com/Leonxlnx/cinetic) at
`3f7836b6b7b49f09c4b9768d8930b1ca8004164b` (3.0.0), under the MIT license. The
selection is upstream's `skills/cinetic-studio` folder.

**Trove redistributes upstream code, not only adapted prose.** The selection
carries upstream's twelve Python `scripts/`, the four HTML pages in `assets/`,
and `references/`, byte-for-byte except for one local patch to two scripts. In
`scripts/stage.py` it lets `stage.render` use a hardware H.264 encoder, and it
makes `stage.finish` set the sound level with one constant change. In
`scripts/lettering.py` it keeps letters in place after a space on macOS.
`references/LICENSE.md` carries the upstream MIT notice, so the notice
obligation travels with every host bundle.

Upstream's own `SKILL.md` is byte-synced to `references/runtime-spec.md`, and a
Trove-authored `SKILL.md.tmpl` front points at it. Trove also wrote
`scripts/picture_encoder.py`, which chooses the encoder for `stage.py`.
Both files are kept outside the sync lock.

No audio, fonts, or Python packages ship with the skill.
`references/catalog.json` links to 70 music selections and 57 sound sources on
public pages. Each keeps its own terms, and no bundled script downloads them.
The scripts call `ffmpeg` and `ffprobe`, and some import NumPy, OpenCV,
skia-python, uharfbuzz, or SciPy. The user provides all of these.

Deliberately not vendored: `agents`, which holds a Codex display-name file; the
older Cinetic 2 Remotion kit in `skills/cinetic`; and the repository's `docs`,
`evals`, and `examples`. `upstream.yaml`'s `not_vendored` list records them. The
skill's own `LICENSE.txt` is left out because it repeats the root license.

## pstack principles

`trove-why` is original Trove work and is not byte-pinned. It was inspired by Lauren Tan's pstack why skill, and Trove deliberately narrowed its scope.

Six Trove principle skills are adapted from Lauren Tan's pstack principle set,
distributed in the [Cursor plugins repository](https://github.com/cursor/plugins/tree/main/pstack)
under the MIT license. Exact source paths and the reviewed revision are recorded
in `upstream.yaml`.

## last30days research engines

Two skills in `trove-research` are adapted from MIT-licensed last-30-days
research engines. Exact selection, transforms, patches, and lock digests live
in `upstream.yaml`.

### trove-pulse

Adapted from [mvanhorn/last30days-skill](https://github.com/mvanhorn/last30days-skill)
at `736e2ea715d52645f14542f448980166d49d5a05` (v4.10.0).
Trove vendors `references/` and `scripts/` and authors a wrapper
`SKILL.md.tmpl` that is local-only (outside the sync lock).

The browser-cookie and Chrome DevTools lanes are excluded:
`scripts/lib/agentcookie.py`, `scripts/lib/chrome_cdp.py`, and
`scripts/box_chrome_login.py`. A local patch removes every description of
them, drops `BROWSER_CDP_URL` from the research keys, and strips the references
upstream added in `permission_preflight.py`, `doctor.py`, and the runtime spec.
The cookie modules Trove already shipped are kept.

`scripts/lib/rust_accel.py` can download a prebuilt `last30days-core` binary
from upstream's GitHub Releases, install it under `~/.local/share/last30days`,
and run it as a worker. Its only integrity check is a checksum file from the same
release. The local patch makes the pure-Python engine the default, so nothing is
downloaded or run unless the user sets `LAST30DAYS_ENGINE=auto` or `rust`.

The vendored tree includes `scripts/lib/vendor/bird-search`, an MIT-licensed
Node client (`engines.node >= 22`, ~116 KB) used for X/Twitter search. A sync
whose `changed_paths` touch `scripts/lib/vendor/**` is a named review trigger.

Not vendored: `mcp/`, `tests/`, `assets/`, `agents/`, `.grok-plugin/`, and
translated READMEs.

### trove-pulse-cn

Adapted from [Jesseovo/last30days-skill-cn](https://github.com/Jesseovo/last30days-skill-cn)
at `f560345767af3ff89733d2c2b15714eac6a8f436` (after `v4.0.0`). That repository is
itself an MIT fork of `mvanhorn/last30days-skill`. The upstream `LICENSE`
naming both copyright holders is preserved in the vendored tree.

Not vendored: `assets/`, `tests/`, `fixtures/`, `hooks/`, `agents/`, and the
root development copies (the installable payload under `skills/last30days/` is
what Trove vendors). The hot-board image `scripts/lib/hot_board_cat.png` is
excluded.

## Obsidian skills

The five skills in `trove-doc` are adapted from
[kepano/obsidian-skills](https://github.com/kepano/obsidian-skills/tree/3ccff5338ea700537839b21900aa5358a0402c98)
at `3ccff5338ea700537839b21900aa5358a0402c98`, under the MIT license.
Copyright (c) 2026 Steph Ango (@kepano). Every adapted skill carries the full
upstream notice in `references/LICENSE.md`, which is copied into host bundles.

Trove retains the Markdown, Bases, JSON Canvas, and CLI scopes and exposes
the upstream `defuddle` workflow as `trove-web-clip`. The workflows and focused
references are maintained as local adaptations with pinned provenance in
`upstream.yaml`; they are not enrolled in automatic byte synchronization.
The [extraction review](dev-doc/2026-09-obsidian-skills-extraction.md) records
the selection, behavioral changes, and official references used for corrections.

Defuddle and Obsidian are optional external tools and are not vendored.
The upstream marketplace manifests and installation instructions are not shipped.

## video-shotcraft

Four skills in `trove-media` are adapted from
[Vincentwei1021/video-shotcraft](https://github.com/Vincentwei1021/video-shotcraft)
at `3ac67b75dd0b3bc2fd807c17f6b7ce35373eef3d`, under the Apache-2.0 license,
Copyright 2026 Wei Yihao. Each adapted skill carries the full Apache-2.0 notice
plus a "changes made" statement in `references/LICENSE.md`, which is copied into
host bundles. Nothing is relicensed: Trove's MIT license covers Trove's own
authored text, and the Apache-2.0 notice governs the adapted material.

Trove ships the methodology and the protocol for using the upstream library, not
a copy of it. `trove-product-video`, `trove-shot-recipes`, `trove-beat-sync`, and
`trove-video-review` are written in English from the Chinese source and call
`trove-ffmpeg` scripts instead of running raw `ffmpeg`. The source entry in
`upstream.yaml` is a curated adaptation with `artifacts: []`; each skill row pins
the reviewed revision in `evidence_sha`.

Deliberately excluded: the `assets/` audio and texture library, the `template/`
project, the `demos/` tree, the `workbench/` app, gallery media, the CapCut and
剪映 export path, and the upstream author-promotion step. Cards and their
reference implementations are read from the user's own checkout when one is
present, never vendored.

The upstream `references/shots/ATTRIBUTION.md` records that card techniques were
studied from published promos and reimplemented from scratch. Trove does not
restate that table and implies no endorsement by any rightsholder. The
[mapping plan](dev-doc/2026-09-video-shotcraft-media-plan.md) records the
selection, the per-document adaptation, and the corrections.

## BuildLoop video skills

`trove-take-cut`, `trove-broll-ingest`, and `trove-video-edit` are original skills. The BuildLoop video skills were the reference for the techniques, and
each skill records that with `metadata.inspired-by`. No prose is taken from the
source.

The four LUTs under `skills/media/trove-broll-ingest/assets/luts/` are the
exception. They are BuildLoop's cinematic grade, shipped byte for byte under
neutral filenames by maintainer decision on 2026-11-09. The filenames are the
only change.

## trove-video-mapview sound effects

`trove-video-mapview` is original Trove code, but its `assets/sfx/` folder
bundles five short Ogg Opus sound effects (about 420 KB) that `scripts/sfx.mjs`
uses by default. `assets/sfx/ATTRIBUTION.md` travels with every bundle.

- `plane-flyby.ogg`: "Airplane, Boeing, Flyby, Right to Left, A" by InspectorJ
  (Jonathan Shaw), Wikimedia Commons, CC BY 4.0. Trimmed and filtered.
- `car-driving.ogg`: "SB-I-55-Stevenson@68MPH (August 2025)" by
  Illinois_Roadbuff, Wikimedia Commons, CC BY 4.0. Trimmed, filtered, and
  loudness-normalized.
- `train-cruise.ogg`: "Northern Trains 323239 DMSO A" by TheFrog001, Wikimedia
  Commons, CC0 1.0.
- `board-show.ogg` and `board-hide.ogg`: synthesized for the skill, CC0 1.0.

The two CC BY recordings oblige anyone who publishes a video containing them to
credit the authors. `references/credits.md` gives the lines, and the skill
writes them to the project's `CREDITS.txt`. `sfx.mjs --synth-only` avoids the
recordings entirely.

## trove-voice-dub runtime packages and models

`trove-voice-dub` is original Trove code and bundles no third-party files. Its
`scripts/pyproject.toml` depends on Pillow (MIT-CMU) and edge-tts
(LGPL-3.0-only AND MIT),
which `uv` installs from PyPI. Other backends are fetched only when the user
selects them, each into its own isolated `uv` environment, with model weights
downloaded to the user's Hugging Face cache: Demucs (MIT), mlx-whisper and
faster-whisper (MIT; Whisper weights MIT), mlx-audio (MIT), qwen-tts and the
Qwen3-TTS weights (Apache-2.0), F5-TTS (MIT code; check the weight license
before commercial use), and pyannote.audio (MIT code; its diarization models
are gated behind Hugging Face terms the user accepts). edge-tts calls
Microsoft's online speech service under Microsoft's terms. Trove redistributes
none of these.

## trove-layer-behind-subject runtime packages and models

`trove-layer-behind-subject` is original Trove code. It bundles no third-party
files, fonts, footage or weights; its npm lock and the GSAP and Three examples
are written for the skill. `--setup` installs everything below into the user's
job directory only, after the user accepts the downloads. Trove redistributes
none of it. Versions are the pinned ones in `scripts/requirements.txt`,
`scripts/tracking/requirements.txt`, `scripts/vad/uv.lock`,
`scripts/mask_models.py` and `assets/remotion-template/package-lock.json`.

- **Remotion** 4.0.542 (`remotion`, `@remotion/cli`, `@remotion/lottie`) is
  under the Remotion License, not an open-source license. It is free for
  individuals, non-profits and companies of up to three people; larger
  companies need a company license (https://www.remotion.dev/license). The
  launcher prints this notice before setup and before every render.
  `@remotion/gsap` and `@remotion/three` are MIT.
- **GSAP** 3.14.2 is under GSAP's Standard "no charge" license
  (https://gsap.com/standard-license), not MIT. It is used only by the
  optional GSAP example.
- React and React DOM 19.2.3, three 0.182.0, @react-three/fiber 9.5.0 and
  lottie-web 5.13.0 are MIT. TypeScript 5.9.3 is Apache-2.0. Remotion's
  pinned headless Chromium is BSD-3-Clause with bundled third-party notices.
- CPU environment: NumPy (BSD-3-Clause and others), Pillow (MIT-CMU),
  opencv-python-headless 5.1 (Apache-2.0; the wheel carries its own
  third-party notices), jsonschema (MIT), rembg 2.0.93 (MIT), ONNX Runtime
  (MIT), and their dependencies SciPy, scikit-image, Numba, pooch (BSD),
  PyMatting (MIT) and tqdm (MPL-2.0 AND MIT).
- BiRefNet-general ONNX weights, fetched from the rembg release named in
  `mask_models.py` and checked by SHA-256. BiRefNet is MIT-licensed by its
  authors.
- Optional `--backend sam2`: the SAM 2 source archive from GitHub and the
  SAM 2.1 hiera-tiny checkpoint from Meta's Hugging Face repository, each at a
  pinned revision and SHA-256 (Apache-2.0), with PyTorch and
  torchvision (BSD-3-Clause), Hydra (MIT) and iopath (MIT).
- Optional `--duck-speech`: Silero VAD 6.3 package and bundled model (MIT)
  with PyTorch (BSD-3-Clause).

Package licenses do not grant rights to the user's footage, fonts or media.

## Rough cut packages

`trove-rough-cut` bundles no third-party code, model or data. On first use
`uv` installs the packages in its lock file on the user's machine:

- OpenTimelineIO 0.18.1 and `otio-fcp-adapter` 1.0.0 (Apache-2.0). They write
  the `.otio` and Premiere XML exports.
- `pillow-heif` (BSD-3-Clause in source). Its ready-made packages also contain
  libheif and libde265 (LGPL-3.0) and x265 (GPL-2.0), so those packages are
  under GPL-2.0 as a whole. Trove does not redistribute them.
- `pysilero-vad` 3.4.1 with its Silero voice detection model (MIT). It is not
  installed on Intel Macs or on Windows for ARM.
- NumPy (BSD-3-Clause and others) and Pillow (MIT-CMU).

Place names come from the [GeoNames](https://www.geonames.org) `cities500`
file (CC BY 4.0). It is downloaded once to a cache folder, and GeoNames is
credited in `credits.md` when a name from it is used.

FFmpeg and the optional yt-dlp (Unlicense) are the user's own installations.

Package licenses do not grant rights to the user's footage, music, stock clips
or map imagery.

The optional Remotion project installs its own dependencies. See the
[Remotion License](https://github.com/remotion-dev/remotion/blob/main/LICENSE.md)
before rendering. Individuals, nonprofits and for-profit teams of up to three
people can use the free terms. Larger companies need a Company License beyond
evaluation. The template uses React and React DOM 19.2.3 under MIT and
TypeScript 5.9.3 under Apache-2.0. Dependencies include Mediabunny under
MPL-2.0 and caniuse-lite under CC BY 4.0. Remotion can download a headless
Chromium browser. None of these packages are vendored in Trove.

## Gemini DemoLab

Two skills are vendored from
[google-gemini/demolab](https://github.com/google-gemini/demolab) at
`5fea8df7114d443f147665f2c9917889361c1444` (plugin version 1.3.0), under the
Apache-2.0 license. `trove-deep-research` is in `trove-research` and
`trove-gemini-frontend-design` is in `trove-design`. Each artifact selects one
`skills/<name>` subtree.

Each upstream `SKILL.md` is byte-synced to `references/runtime-spec.md`, and a
Trove-authored `SKILL.md.tmpl` front points at it. The fronts are kept outside
the sync lock. They carry Trove's own rules, which take precedence where they
differ from the manual. `references/LICENSE.md` in each skill carries the
upstream Apache-2.0 notice, so the notice obligation travels with every host
bundle.

The selection omits the repository root: its host plugin manifests
(`.claude-plugin/`, `.codex-plugin/`, `.cursor-plugin/`, `.agents/`),
`plugin.json`, `README.md`, `CONTRIBUTING.md`, and `.github/`. It also omits
upstream's `research-visuals` and `nano-banana-parallax` skills. Neither
imported skill contains scripts, needs an API key, or installs a package.

## Curated plugin records

The Sentry and Figma curated records point to external repositories at the full
commit revisions recorded in `upstream.yaml`. The Linear record points to a
hosted MCP endpoint and has no repository revision.
