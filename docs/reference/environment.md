# Environment variables

Scope: every `MAP2STL_*` / `STRM2STL_*` variable the code reads, with parse rule, default and owner. The tables are generated from the two registries (`geo2stl/settings.py`, `app/server/settings.py`) by `scripts/gen_settings_doc.py --write`; do not edit between the markers.

Tests force a value with the `settings_override` fixture (`tests/conftest.py`); readers go through `settings.current()`, never `os.environ`.

<!-- settings-table:begin -->
### Library (`geo2stl/settings.py`)

| Variable (aliases) | Parse | Default | Owner | Meaning |
|---|---|---|---|---|
| `MAP2STL_CACHE`, `STRM2STL_CACHE` | path | - | geo2stl | Cache root (import time). |
| `MAP2STL_IMAGES` | str | - | geo2stl | Image cache directory. |
| `MAP2STL_OFFLINE` | flag_on_words | `False` | geo2stl | Refuse every network call (1/true/yes/on). |
| `MAP2STL_NET_USAGE_FILE` | str | - | geo2stl | Network usage ledger file. |
| `MAP2STL_GOOGLE_USAGE_FILE` | str | - | geo2stl | Google usage ledger file. |
| `MAP2STL_TEST_MODE` | flag_eq1 | `False` | geo2stl | Deterministic fast responses, no network (exactly 1). |
| `MAP2STL_CITY_CACHE` | flag_not_off | `True` | city2stl | City model cache; 0/false/off/no disables. |
| `MAP2STL_GPU_LOCK` | flag_is_off | `False` | city2stl | The word off disables the GPU lock. |
| `MAP2STL_SKIP_RESOURCE_WAIT` | flag_eq1 | `False` | city2stl | Skip the RAM/GPU waits (exactly 1). |
| `MAP2STL_SKYLINE_REPORTS` | path | - | city2stl | Region report folder (first choice). |
| `MAP2STL_REGION_REPORTS_DIR` | path | - | city2stl | Region report folder (second choice). |
| `STRM_H5_ROOT` | str | - | geo2stl | Folder holding strm_data.h5 (import time). |
| `MAP2STL_PHOTO_ANNOTATIONS_DIR` | path | - | city2stl | Photo annotation folder. |

### App (`app/server/settings.py`)

| Variable (aliases) | Parse | Default | Owner | Meaning |
|---|---|---|---|---|
| `MAP2STL_MICROPOLITAN_DIR`, `STRM2STL_MICROPOLITAN_DIR` | str | - | app | Micropolitan STL folder, relative to the project root (import time). |
| `MAP2STL_DB_PATH` | path | - | app | SQLite database (import time). |
| `MAP2STL_BENCHMARK_SCORES_DIR` | str | - | app | Benchmark score folder. |
| `MAP2STL_CURA_DIR` | str | - | app | Cura install folder. |
| `MAP2STL_GCODE_DIRS` | path_list | - | app | Tile folders, os.pathsep-separated. |
| `MAP2STL_PRINTED_DIRS` | path_list | - | app | Printed-model folders, os.pathsep-separated. |
| `MAP2STL_REGISTRATION_REPORT_ROOTS`, `STRM2STL_REGISTRATION_REPORT_ROOTS` | str | - | app | name=path;name=path report roots. |
| `MAP2STL_PHOTO_REGIONS_FILE` | path | - | app | Photo regions file. |
| `MAP2STL_USAGE_DIR` | str | - | app | Usage ledger folder. |
| `MAP2STL_USAGE_LOG` | flag_not_off | `True` | app | Usage logging; 0/false/off/no disables. |
| `MAP2STL_CACHE_PRUNE` | str | - | app | Startup cache prune switch (raw text; the startup function parses it). |
| `MAP2STL_NO_CACHE_MAINTENANCE` | str | - | app | Skip startup cache maintenance (raw text; the startup function parses it). |

### Read outside the registries

| Name | Reader |
|---|---|
| OPENTOPO_API_KEY | geo2stl/opentopo.py |
| GOOGLE_MAPS_API_KEY, GOOGLE_MAPS_SIGN_SECRET, GOOGLE_STREETVIEW_API_KEY | Google providers |
| FLICKR_API_KEY | skyline |
| EARTHENGINE_TOKEN, GOOGLE_APPLICATION_CREDENTIALS | geo2stl/sat2stl.py |
| MAPS_ROOT, ALIGN_DATA_DIR, ALIGN_GROUND_TRUTH_DIR | city2stl/registration/align_paths.py |
| MAP2STL_TRUTH_WORKERS | skyline/config.py (own env table) |
<!-- settings-table:end -->
