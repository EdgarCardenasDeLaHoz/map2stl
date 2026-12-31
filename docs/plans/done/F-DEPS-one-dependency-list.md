# F-DEPS — One dependency list in pyproject.toml

_Proposed 2026-12-30 from the architecture review. Status: done 2026-12-31 (batch 0; batch order in [F-ARCH2](../active/F-ARCH2-execution-order.md)).

Scope: declare every third-party package map2stl imports in `pyproject.toml`
(`[project].dependencies` plus optional extras), and turn `requirements*.txt` into a pinned
constraints file only. Installed versions do not change; what changes is where they are named
and how `setup-venv.ps1` and CI install them.

## Evidence

- **Today:** `pyproject.toml` declares `dependencies = ["numpy2stl"]` only; its comment says
  pins live in `requirements.txt` (93 lines, 39 package lines with purpose comments) and
  `requirements-dev.txt` (13 packages: pytest stack, ruff, nbstripout, playwright, docs).
  `pip install -e .` alone gives an app that cannot start.
- **Installers:** `scripts/setup-venv.ps1` lines 35-37 (`-r requirements.txt -r
  requirements-dev.txt`, then `--no-deps -e ../numpy2stl -e .`), lines 43-46 (CUDA torch
  from the PyTorch index, then `transformers`); `.github/workflows/ci.yml` lines 28-34 (same
  pair, `cache-dependency-path: map2stl/requirements*.txt`). Also named in
  `.claude/hooks/session-start.sh`, `.githooks/pre-push` (comment), `readme.md`,
  `docs/issues.md`, `docs/reference/roof-shape-model.md`,
  `docs/plans/active/F-DESKTOP-standalone-app.md`, and `tests/test_skyline/test_segformer_load.py`,
  `tests/test_photo_label/test_photo_label_screen.py`, `tests/test_city2stl/test_height/test_infill.py` (skip messages).
  F-SKYLINEPKG leaves the editable reinstall to the user on each PC; once this plan lands, that reinstall is `pip install -c requirements.txt -e ../numpy2stl -e ".[dev,ee,lidar,docs]"` (step 4). F-UXREVIEW phase 0 gets axe-core from npm (`package.json` devDependency), so it needs no Python dependency here.
- **numpy2stl** (sibling repo, `src/` layout) has its own `pyproject.toml`: core `numpy`,
  `shapely`, `scipy`, `triangle`; extras `tools`, `boolean` (pymeshlab, manifold3d), `geo`
  (rasterio, h5py), `mesh` (trimesh, rtree), `registration` (matplotlib, ...). map2stl lists
  `triangle`, `pymeshlab`, `rtree`, `h5py` only because numpy2stl needs them.
- **Import scan** (AST, top-level names, 2026-12-30; groups: app, geo2stl, city2stl,
  skyline, photo_label, tools, tools/ml, tests):
  - Core, imported by app/geo2stl/city2stl: numpy, scipy, PIL, cv2, shapely, trimesh,
    requests, fastapi, starlette, pydantic, uvicorn, orjson, markdown, IPython (app 2,
    `app/session/terrain_session.py`), pandas, geopandas, osmnx, rasterio, skimage, pyarrow,
    psutil, manifold3d, joblib, matplotlib, h5py (geo2stl 1), tifffile, imagecodecs.
  - `ee` (earthengine-api): `app` 1, `geo2stl` 1, lazy.
  - Lidar: `laspy` (city2stl 2), `pdal`, `py3dep`, `rioxarray` (all in
    `city2stl/height/providers/lidar_3dep_ept.py`).
  - Neural: `torch` (skyline 9, city2stl 7, tools/ml 12, photo_label 1, app 1),
    `torchvision`, `timm` (city2stl 2), `transformers` (skyline 3), `huggingface_hub`,
    `safetensors` (skyline 1 each), `segmentation_models_pytorch` (city2stl 1),
    `mobile_sam` (skyline 2, git-only), `sklearn` (skyline 2, tools/ml 2).
  - Skyline only: `fitz` (PyMuPDF, `_region_render/_pages_pdf.py`).
  - tools/ml only: `playwright` (1).
- **Imported but not declared:** PyMuPDF (`fitz`), pdal, py3dep, rioxarray, pyproj (city2stl
  4; arrives via geopandas), affine (via rasterio), huggingface_hub and safetensors (via
  transformers), and the commented-out torch, torchvision, timm, transformers,
  segmentation-models-pytorch, mobile_sam.
- **Declared but never imported directly:** `aiofiles`, `anyio` (FastAPI/Starlette
  transitive); `python-multipart`, `jinja2` (FastAPI needs them at runtime for forms and
  `Jinja2Templates`: keep); `fsspec`, `s3fs` (pyarrow S3 reads: keep, verify in step 1);
  `lazrs` (laspy backend: keep); `triangle`, `pymeshlab`, `rtree` (numpy2stl's).

## Decisions

- **pyproject is the list, with ranges** (`>=` on the major/minor in use, upper bounds only
  where known to break: `numpy<2`, `pyarrow<26`, `manifold3d<4`). Each line keeps its purpose
  comment, moved from `requirements.txt`.
- **numpy2stl's own deps come through its extras:**
  `numpy2stl[boolean,geo,mesh,registration,tools]`; drop the duplicated lines here.
- **Extras:** `ee` (earthengine-api); `lidar` = `laspy[lazrs]` only; `lidar-full` (pdal,
  py3dep, rioxarray), opt-in and **not installed by setup or CI**, because installing those
  enables a provider and un-skips its tests; `ml` (torch, torchvision, timm, transformers,
  segmentation-models-pytorch); `skyline` (map2stl[ml], PyMuPDF; no scikit-learn here, it is
  core); `dev` (pytest, pytest-asyncio, pytest-benchmark, pytest-xdist, pytest-playwright,
  httpx, ruff, nbstripout, playwright, each listed explicitly); `docs` (mkdocs-material,
  sphinx, myst-parser, sphinx-rtd-theme); `all`. scikit-learn (listed once, in core) and
  joblib stay core (the roof classifier loads `models/roof_shape_gbm.joblib`).
  mobile_sam stays a documented manual step (git URL, needs a checkpoint).
- **`requirements.txt` becomes a constraints file**: `==` pins for everything installed, no
  purpose comments, generated (`pip freeze --exclude-editable` filtered to declared names,
  **excluding torch and torchvision**, which come from the CUDA index) and used with `-c`. `requirements-dev.txt` is deleted; its pins merge into the one file.
  Rationale: one place declares, one place pins; CI and the venv stay reproducible.

## Steps

1. **Verify the scan.** Re-run the AST import scan over app, geo2stl, city2stl, skyline,
   photo_label, tools, tests; confirm `fsspec`/`s3fs` are needed by a pyarrow S3 read and
   whether pdal installs from pip on Windows (else `lidar` documents conda). Record the final
   table in the step 2 commit message. Files: none.
2. **pyproject.** Fill `[project].dependencies` and `[project.optional-dependencies]` per
   Decisions; update the header comment. Files: `pyproject.toml`.
3. **Constraints.** Regenerate `requirements.txt` as pins only; delete
   `requirements-dev.txt`. Files: `requirements.txt`, `requirements-dev.txt`.
4. **Installers.** `setup-venv.ps1`: `pip install -c requirements.txt -e ../numpy2stl -e
   ".[dev,ee,lidar,docs]"` (drop `--no-deps`). Keep the CUDA torch block, and install `.[ml]`
   under the same constraints only inside the `nvidia-smi` branch, after the CUDA wheels.
   `lidar-full` is not installed. CI: same command; `cache-dependency-path` to `requirements.txt` and
   `pyproject.toml`. Files: `scripts/setup-venv.ps1`, `.github/workflows/ci.yml`,
   `.claude/hooks/session-start.sh`, `.githooks/pre-push` (comment).
5. **Docs and messages.** `readme.md`, `docs/reference/roof-shape-model.md`, `docs/issues.md`,
   `F-DESKTOP`, the three test skip messages, `docs/index/entry-points.md` (install line).
   Files: those.

## Tests

- Fresh venv in a temp folder outside OneDrive: the step 4 command (with `-e ../numpy2stl`, never a registry `numpy2stl`), then `python -c "import
  app.server.server"` and the full suite equal the current pass count.
- `pip check` clean; `pip install -e .` without extras imports `app.server.server`.

## Risks

- **Resolver changes versions** once `--no-deps` goes: the `-c` pins prevent it; `pip
  install` fails loudly on a pin conflict instead.
- **CUDA torch** from the PyTorch index must be installed before `.[ml]`, or pip pulls the
  CPU wheel. Keep the order in `setup-venv.ps1`.
- **pdal on Windows** may only come from conda; `lidar-full` documents that, and the
  provider keeps its skip-if-missing path.
- **Reinstall per PC** after merge (user step): the CI and setup commands change, so each PC
  reruns `scripts/setup-venv.ps1` once. Run tests as `~/.venvs/map2stl/Scripts/python -m pytest`
  from the repo root; do not `pip install -e .` into the shared venv from a worktree.

## Acceptance

- Every third-party top-level import maps to a line in `pyproject.toml` (directly or through
  numpy2stl's extras or a named transitive); `requirements.txt` holds pins only; no doc or
  script says `pip install -r requirements-dev.txt`.
