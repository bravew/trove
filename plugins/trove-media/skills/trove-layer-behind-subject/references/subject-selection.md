# Choose an occluder

`rembg` uses one BiRefNet-general session on ONNX Runtime CPU. It predicts salient pixels, not a particular identity, hair alpha or depth. Check both sides of moving hands and gaps in the contour. Switch to a confirmed point or box when several subjects compete. Never substitute a guessed person for a lost subject.

For `--backend sam2`, get a point `--point X,Y` inside the subject or a tight `--box X1,Y1,X2,Y2` in upright **first active frame** pixels, not a description. Use one prompt and one ID. Include that frame in a sparse preview. Only selected distinct eligible frames enter the temporary numbered JPEG directory. The predictor seeds frame zero and propagates in display order. A score strictly above zero means foreground; zero or lower means transparent. Inspect the returned 16-bit grayscale masks before committing a long render. A gap stays empty. Stop on a cut, suspected identity drift or reappearance, split at the last verified frame and get a fresh confirmed prompt. The heuristics cannot guarantee identity. Previewing sparse frames can change tracking compared with dense propagation.

The isolated backend targets CPU only. It estimates memory for model/state, all 1024×1024 RGB float inputs and per-frame buffers **before** staging. Shorten the window if it exceeds the conservative cap. Async loading is not a memory limit. CUDA extensions and CUDA hole filling are off. Device performance, tracking quality, MPS, CUDA and Windows compatibility require separate evidence.

## Runtime layout

`--setup` alone may prepare packages, after approval. The main CPython 3.12 environment installs `scripts/requirements.txt` with `--require-hashes`. Model URLs and SHA-256 digests are in `scripts/mask_models.py`: verify the selected `WEIGHTS[backend]` file under `PROJECT/weights/`. No weights for `track`. Do not put a second model under `weights/models/`.

For SAM use a separate CPython 3.12 `PROJECT/.sam2` environment. Install `scripts/tracking/requirements.txt` with `--require-hashes` (add `--extra-index-url https://download.pytorch.org/whl/cpu` outside macOS). Download `SAM_ARCHIVE` from that pins module, verify `SAM_SHA256` before use, then install the verified archive with `SAM2_BUILD_CUDA=0`, `--no-deps --no-build-isolation --no-index`. The predictor uses the matching `configs/sam2.1/sam2.1_hiera_t.yaml` with the official SAM 2.1 tiny checkpoint. The SAM source is not the PyPI package named sam2. Model terms are separate from package licenses.

For a standalone pass use the prepared CPU interpreter with `scripts/extract_foreground.py --project JOB --input CLIP --start-time 2 --end-time 4 --backend rembg --feather 1 --erode 0`. Run under a private project without concurrent setup or renders. For an offline model check repeat in the same job and compare `calls` in the two `matte.json` files: the second should be empty. Inspect the on-disk PNGs and warnings before trusting either result.
