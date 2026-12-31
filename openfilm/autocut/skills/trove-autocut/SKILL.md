---
name: trove-autocut
description: Build a Trove rough cut from travel footage and photos and continue editing in OpenFilm Cut.
---

Run `openfilm trove-autocut doctor`. Before downloading dependencies, ask for permission to run `openfilm trove-autocut install-runtime`.

Use a visible job folder inside the project. Run one step at a time, for example `openfilm trove-autocut roughcut --job autocut/trip --args '["ingest","footage"]'`. Review the storyboard before `openfilm trove-autocut export --job autocut/trip`. Open the reported film in Cut and keep editing there. Cut edits do not flow back to Trove.
