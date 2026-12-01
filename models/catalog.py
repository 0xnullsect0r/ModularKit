#!/usr/bin/env python3
"""One of each unique part, centred on the origin, for the 3d-model skill's build.py.

Gives per-part STEP / STL / 3MF, a printability report and a 4-view sheet to look at.
Run (from the repo root):
    python ~/.zcode/skills/3d-model/scripts/build.py models/catalog.py -o models/out/catalog --bed 256x256x256
Pass a preset with the PRESET environment variable (dense, light or test).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kit import catalog

results = catalog(os.environ.get("PRESET", "dense"))
