#!/usr/bin/env python3
"""Lay whole kits on an X1C bed and write one plain 3MF per plate count, plus a manifest.

Every part keeps its real X/Y/Z: build123d's Mesher writes world coordinates and nothing
here re-arranges them. (The skill's build.py cannot be used for this: its all_parts.3mf drops
every part to the bed and lines them up.)

The X1C's bed excludes an 18 x 28 mm strip at the origin (nozzle wipe area), so a 4-up plate
of these kits cannot be centred: it starts at x = 21 and runs to x = 245.8.

Printing in several colours needs the prime tower, 35 mm square at the stock preset. Three kits
leave the back-right quadrant for it. Four full kits leave a 21 mm square: that plate is for a
one-colour print (the mini test kit is small enough for four and a tower).

Usage:
    python models/build_plates.py [preset ...] [--counts 1,2,3,4] [--gap-xy MM] [--gap-z MM] [--out DIR]
Presets: test, light, dense (all three if none given).
Writes into out DIR (models/out/plates by default), one set per preset and count:
    <preset>_x<N>.3mf          plain 3MF: one object per part, named K<kit>_<part>
    <preset>_x<N>.png          preview
    <preset>_manifest.json     every part with its extruder and kind, plus the kit's numbers
Exit code 1 if anything does not fit the bed.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from kit import *  # noqa: F401,F403  (also re-exports build123d, including Mesher)

SKILL = Path(os.environ.get("THREED_MODEL_SKILL", Path.home() / ".zcode/skills/3d-model")) / "scripts"
sys.path.insert(0, str(SKILL))
from render import render_views  # noqa: E402

BED = 256.0                   # X1C build plate
EXCLUDE = (18.0, 28.0, 3.0)   # x, y of the bed's excluded corner, and the margin kept from it
KIT_GAP = 12.0                # between kits: room to get a scraper under a lid
TOWER = 35.0                  # prime tower at the stock preset: what a multi-colour print needs
TOL = 0.05                    # mesh chord tolerance. Triangle counts here are set by the angular
ANGULAR = 0.2                 # tolerance (0.1 rad triples them for no visible gain); 0.2 rad is
                              # 0.06 mm of chord error on the kit's largest arc


def plate_origins(lid, n):
    """Where each kit's bounding box goes on the bed (its lower-left corner), reading order.

    Three kits take three of the four quadrants and leave the back-right one to the prime tower.
    """
    pitch = lid + KIT_GAP
    if n in (1, 2):        # one row, centred
        x0 = max((BED - (n * lid + (n - 1) * KIT_GAP)) / 2, EXCLUDE[0] + EXCLUDE[2])
        return [(x0 + c * pitch, (BED - lid) / 2) for c in range(n)]
    x0 = max((BED - (2 * lid + KIT_GAP)) / 2, EXCLUDE[0] + EXCLUDE[2])   # centred, but clear of the excluded corner
    y0 = (BED - (2 * lid + KIT_GAP)) / 2
    cells = [(c, r) for r in range(2) for c in range(2)]
    return [(x0 + c * pitch, y0 + r * pitch) for c, r in (cells if n == 4 else cells[:3])]


def free_square(lid, corners):
    """Side of the largest empty square left on the bed, clear of the kits and the excluded corner."""
    taken = [[False] * int(BED) for _ in range(int(BED))]
    for (x, y) in corners:
        for r in range(int(math.ceil(y)), min(int(BED), int(y + lid) + 1)):
            for c in range(int(math.ceil(x)), min(int(BED), int(x + lid) + 1)):
                taken[r][c] = True
    for r in range(int(EXCLUDE[1])):
        for c in range(int(EXCLUDE[0] + EXCLUDE[2])):
            taken[r][c] = True
    best, heights, stack = 0, [0] * (int(BED) + 1), []
    for row in taken:                               # largest square in a binary matrix, row by row
        for c in range(int(BED)):
            heights[c] = 0 if row[c] else heights[c] + 1
        stack = []
        for c in range(int(BED) + 1):
            while stack and heights[stack[-1]] >= heights[c]:
                best = max(best, min(heights[stack.pop()], c - (stack[-1] if stack else -1) - 1))
            stack.append(c)
    return best


def check_plate(p, corners):
    """Kits inside the bed, clear of the excluded corner, KIT_GAP apart. Returns problems."""
    lid, problems = p.lid_size, []
    for i, (x, y) in enumerate(corners, 1):
        if x < -1e-6 or y < -1e-6 or x + lid > BED + 1e-6 or y + lid > BED + 1e-6:
            problems.append(f"kit {i}: does not fit the {BED:g} mm bed (x {x:.1f}..{x + lid:.1f}, y {y:.1f}..{y + lid:.1f})")
        if x < EXCLUDE[0] + EXCLUDE[2] - 1e-6 and y < EXCLUDE[1]:
            problems.append(f"kit {i}: over the bed's excluded corner (needs x >= {EXCLUDE[0] + EXCLUDE[2]:g} below y = {EXCLUDE[1]:g})")
    for i, a in enumerate(corners):
        for j, b in enumerate(corners[i + 1:], i + 2):
            gap = max(a[0] - (b[0] + lid), b[0] - (a[0] + lid), a[1] - (b[1] + lid), b[1] - (a[1] + lid))
            if gap < KIT_GAP - 1e-6:
                problems.append(f"kits {i + 1} and {j}: only {gap:.1f} mm apart")
    return problems


def write_plate(kit, corners, path):
    """Plain 3MF with every part of every kit at its real position. Returns the placed shapes."""
    e = kit.p.gap_xy + kit.p.skirt_t          # the lid sticks out this far past the kit's own origin
    mesher, shapes = Mesher(), []
    for i, (x, y) in enumerate(corners, 1):
        for name, o in kit.parts.items():
            s = Pos(x + e, y + e, 0) * o.shape
            mesher.add_shape(s, linear_deflection=TOL, angular_deflection=ANGULAR, part_number=f"K{i}_{name}")
            shapes.append(s)
    mesher.write(str(path))
    return shapes


def manifest(kit, corners):
    p = kit.p
    parts = {n: {"extruder": o.extruder, "kind": o.kind, "mass_est_g": round(printed_mass_g(o.shape), 2)}
             for n, o in kit.parts.items()}
    return {
        "preset_args": {"gap_xy": p.gap_xy, "gap_z": p.gap_z, "rim_h": p.rim_h},
        "crate_mm": [p.out, p.out, p.rim_h + p.gap_z + p.lid_t + p.lip_h],
        "lid_mm": p.lid_size,
        "piece_area_mm": [p.span, p.span],
        "kits": len(corners),
        "origins_mm": [[round(x + p.gap_xy + p.skirt_t, 3), round(y + p.gap_xy + p.skirt_t, 3)] for x, y in corners],
        "parts": parts,
        "mass_est_g_per_kit": round(sum(v["mass_est_g"] for v in parts.values()), 1),
        "pieces_per_kit": sum(1 for v in parts.values() if v["kind"] not in ("panel", "post", "base", "lid", "clip", "ladder")),
    }


def build(preset, counts, out_dir, gap_xy=None, gap_z=None):
    t0 = time.time()
    kit = build_kit(preset, gap_xy=gap_xy, gap_z=gap_z)
    out_dir.mkdir(parents=True, exist_ok=True)
    failed = False
    for n in counts:
        if n not in (1, 2, 3, 4):
            raise SystemExit(f"unsupported plate count {n}: 1, 2, 3 or 4")
        corners = plate_origins(kit.p.lid_size, n)
        problems = check_plate(kit.p, corners)
        base = out_dir / f"{preset}_x{n}"
        print(f"\n=== {preset} x{n}: {len(kit.parts) * n} parts on the plate ===")
        for pr in problems:
            print(f"  !! {pr}")
        if problems:
            failed = True
            continue
        shapes = write_plate(kit, corners, base.with_suffix(".3mf"))
        render_views(shapes, base.with_suffix(".png"), ["iso", "top"], title=f"{preset}: {n} per plate")
        bb = Compound(children=shapes).bounding_box()
        print(f"  plate x {bb.min.X:.1f}..{bb.max.X:.1f}  y {bb.min.Y:.1f}..{bb.max.Y:.1f}  z {bb.min.Z:.1f}..{bb.max.Z:.1f} mm")
        free = free_square(kit.p.lid_size, corners)
        print(f"  largest free square {free} mm: {'room for the' if free >= TOWER else 'NOT room for a'} {TOWER:g} mm prime tower "
              f"({'multi-colour ok' if free >= TOWER else 'one colour only'})")
        print(f"  wrote {base.name}.3mf ({base.with_suffix('.3mf').stat().st_size / 1e6:.1f} MB) and .png")
    if not failed:
        man_path = out_dir / f"{preset}_manifest.json"
        man_path.write_text(json.dumps(manifest(kit, plate_origins(kit.p.lid_size, 1)), indent=1))
        print(f"  wrote {man_path.name}")
    print(f"  ({time.time() - t0:.0f} s)")
    return failed


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("presets", nargs="*", default=["test", "light", "dense"])
    ap.add_argument("--counts", default="1,2,3,4", help="kits per plate, comma separated (default 1,2,3,4)")
    ap.add_argument("--gap-xy", type=float)
    ap.add_argument("--gap-z", type=float)
    ap.add_argument("--out", default=str(HERE / "out" / "plates"))
    a = ap.parse_args()
    counts = [int(c) for c in a.counts.split(",") if c.strip()]
    failed = False
    for preset in a.presets:
        failed |= build(preset, counts, Path(a.out), gap_xy=a.gap_xy, gap_z=a.gap_z)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
