# Bundled cruise ship model

`oasis-class-cruise-ship.glb` is Trove's original generic model for cruise map videos. Its Oasis-class-inspired features include a wide lofted hull, stacked balcony decks, an open central park, twin exhaust stacks, lifeboats, pools and a stern theatre.

The model contains no Royal Caribbean name, logo, livery, proprietary geometry or downloaded third-party mesh. Trove's repository licence covers the asset.

- Format: binary glTF 2.0, Y-up, bow towards -Z in glTF space.
- Scale: normalized by `vehicle-3d.js`, so the longest side fits the ship vehicle size.
- Materials: self-contained PBR colours, with no external textures or network requests.
- Size: 384 KiB, 145 meshes and 11 materials.
- Generator: `scripts/tools/build-cruise-ship.py`, run with Blender in background mode.

Rebuild from the skill directory:

```sh
blender -b --python scripts/tools/build-cruise-ship.py -- assets/models/oasis-class-cruise-ship.glb
```
