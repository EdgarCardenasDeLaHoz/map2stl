"""Photo labelling service: the logic behind `tools/photo_label/server.py` and the app's photo
routes (`app/server/core/registration/photo_solve.py`).

- `paths`: photo/label/cache paths and the tool's `regions.json`.
- `regions`: per-region `Config` and the `Regions` registry.
- `photos`: photo listing, bad-photo flags, label files.
- `footprints`, `latlon`: OSM footprints and lat/lon helpers.
- `seeds`: start poses for an unsolved photo (pano seeds, title/GPS hints, `auto_pose`).
- `solve`: camera solve of a labelled photo (`camera_solver.solve_pose` / `solve_terrain`), the
  buildings a camera sees (`photo_view.project_buildings`) and the register candidates/steps.
- `screen`, `screening`: photo screening.
- `depth`, `orient`, `roofwall`, `mask_heights`: depth maps, orientation and height measures.
- `modelapi`, `model_glb`, `register`, `register_model`: 3D model registration.
- `auto_pose`: skyline-vs-DEM pose search.

Moved out of the tool in F-UNIFY Phase 3; the tool server binds them as its `api_*` routes.
"""
