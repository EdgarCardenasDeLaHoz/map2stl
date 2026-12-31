"""The export path reads skyline's published outputs without loading skyline code (F-PHOTOLABEL 4)."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

_CODE = (
    "import sys, city2stl.panorama_heights, city2stl.cadastre_towers, city2stl.height.satellite.readings\n"
    "from city2stl import cadastre_towers as c, panorama_heights as p\n"
    "from city2stl.height.satellite import readings as r\n"
    "c._stereo_ok('stereo', 50.0); r._agree(10.0, 11.0); p._sidecar(sys.argv[1])\n"
    "bad = sorted(m for m in sys.modules if m.split('.')[0] in ('skyline', 'photo_label'))\n"
    "print(bad)\n"
    "sys.exit(1 if bad else 0)\n"
)


def test_export_path_does_not_import_skyline(tmp_path):
    proc = subprocess.run([sys.executable, "-c", _CODE, str(tmp_path)], cwd=ROOT,
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr
