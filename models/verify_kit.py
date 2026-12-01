#!/usr/bin/env python3
"""Print-in-place checks for a kit, plus renders to look at.

On the print layout:
  - every part is one valid solid and starts and ends on a layer boundary (0.2 mm)
  - no two parts touch: zero interference, at least `min_clear` between them
  - every part that does not start on the bed has material gap_z below it, and how much of
    its first layer is over that material (coverage) and how far its worst unsupported
    point is from support (half-gap)
  - pieces stay inside the crate's piece area and below the rim
On the closed and clipped crate (as a student uses it):
  - lid, clips, walls and posts do not interfere and keep their clearances

Usage:
    python models/verify_kit.py [preset ...] [--gap-xy MM] [--gap-z MM] [--extremes] [--no-render]
Presets: test, light, dense. --extremes also runs gap_xy 0.25 and 0.45.
Exit code 1 if anything fails.
"""
from __future__ import annotations

import argparse
import math
import os
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from kit import *  # noqa: F401,F403  (also re-exports build123d)

SKILL = Path(os.environ.get("THREED_MODEL_SKILL", Path.home() / ".zcode/skills/3d-model")) / "scripts"
sys.path.insert(0, str(SKILL))
from render import render_views  # noqa: E402

LAYER = 0.2
CELL = 0.25
OUT_DIR = HERE / "out" / "verify"


# ---------------------------------------------------------------- raster helpers
def _faces_up(shape, z, tol=0.02):     # 0.02: a tenth of a layer; bounding boxes run ~0.001 large
    return [f for f in shape.faces() if f.normal_at().Z > 0.99 and abs(f.center().Z - z) < tol]


def _faces_down(shape, z, tol=0.02):
    return [f for f in shape.faces() if f.normal_at().Z < -0.99 and abs(f.center().Z - z) < tol]


def raster(faces, cell=CELL):
    """Boolean mask of faces on a grid of `cell` mm (cell centres). Returns (mask, x0, y0)."""
    pts, tris_all = [], []
    for f in faces:
        verts, tris = f.tessellate(0.05, 0.2)
        base = len(pts)
        pts += [(v.X, v.Y) for v in verts]
        tris_all += [(a + base, b + base, c + base) for a, b, c in tris]
    P = np.array(pts)
    lo, hi = P.min(0), P.max(0)
    nx, ny = int(math.ceil((hi[0] - lo[0]) / cell)) + 1, int(math.ceil((hi[1] - lo[1]) / cell)) + 1
    mask = np.zeros((ny, nx), bool)
    for a, b, c in tris_all:
        tri = P[[a, b, c]]
        tlo, thi = tri.min(0), tri.max(0)
        i0, i1 = int(math.floor((tlo[0] - lo[0]) / cell)), int(math.ceil((thi[0] - lo[0]) / cell))
        j0, j1 = int(math.floor((tlo[1] - lo[1]) / cell)), int(math.ceil((thi[1] - lo[1]) / cell))
        if i1 <= i0 or j1 <= j0:
            continue
        X, Y = np.meshgrid(lo[0] + (np.arange(i0, i1) + 0.5) * cell, lo[1] + (np.arange(j0, j1) + 0.5) * cell)
        (x0, y0), (x1, y1), (x2, y2) = tri
        den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(den) < 1e-12:
            continue
        w0 = ((y1 - y2) * (X - x2) + (x2 - x1) * (Y - y2)) / den
        w1 = ((y2 - y0) * (X - x2) + (x0 - x2) * (Y - y2)) / den
        mask[j0:j1, i0:i1] |= (w0 >= -1e-9) & (w1 >= -1e-9) & (w0 + w1 <= 1 + 1e-9)
    return mask, float(lo[0]), float(lo[1])


def _dilate(m):
    """Grow a mask by one cell in all 8 directions (so distances are measured straight, not
    around corners: a 3 x 3 hole should read as 1.5, not 3)."""
    out = m.copy()
    for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
        r0, r1 = max(0, dr), m.shape[0] + min(0, dr)
        c0, c1 = max(0, dc), m.shape[1] + min(0, dc)
        out[r0:r1, c0:c1] |= m[r0 - dr:r1 - dr, c0 - dc:c1 - dc]
    return out


def _paste(dst, m, ox, oy):
    """dst |= m, with m's origin at cell (ox, oy) of dst. Cells outside dst are dropped."""
    j0, i0 = max(0, oy), max(0, ox)
    j1 = min(dst.shape[0], oy + m.shape[0]) if oy < dst.shape[0] else dst.shape[0]
    i1 = min(dst.shape[1], ox + m.shape[1]) if ox < dst.shape[1] else dst.shape[1]
    if j1 > j0 and i1 > i0:
        dst[j0:j1, i0:i1] |= m[j0 - oy:j1 - oy, i0 - ox:i1 - ox]


def support_of(shape, below, zb, cell=CELL, max_radius=40.0):
    """(coverage, half_gap) for the first layer of `shape` at height zb.

    coverage: share of the layer with material directly under it: upward faces from the
    parts in `below` that sit at zb - gap. half_gap: how far the worst unsupported point is
    from the nearest supported point, i.e. half the width of the widest gap it bridges.
    """
    bottoms = _faces_down(shape, zb)
    if not bottoms:
        return 1.0, 0.0
    bottom, x0, y0 = raster(bottoms, cell)
    sup = np.zeros_like(bottom)
    for f in below:
        m, fx, fy = raster([f], cell)
        _paste(sup, m, int(round((fx - x0) / cell)), int(round((fy - y0) / cell)))
    # Slivers narrower than an extrusion width do not count against a part: material within
    # half a millimetre of support prints as part of the supported edge.
    sup = _dilate(_dilate(sup))
    under = bottom & sup
    coverage = under.sum() / max(bottom.sum(), 1)
    covered, radius = under.copy(), 0.0
    while (bottom & ~covered).any() and radius < max_radius:
        covered = _dilate(covered) & bottom
        radius += cell
    return float(coverage), radius


# ---------------------------------------------------------------- checks
def _pairwise(named, min_clear, problems, touching_ok=False, relaxed=()):
    """Every pair: no interference and at least min_clear apart (0.15 between `relaxed` parts,
    which deliberately test tighter gaps). Returns the closest pairs."""
    items = list(named.items())
    box = {n: s.bounding_box() for n, s in items}
    closest = []
    for i, (na, a) in enumerate(items):
        for nb, b in items[i + 1:]:
            clear = min(min_clear, 0.15) if na in relaxed and nb in relaxed else min_clear
            ba, bb = box[na], box[nb]
            if (ba.min.X > bb.max.X + clear or bb.min.X > ba.max.X + clear
                    or ba.min.Y > bb.max.Y + clear or bb.min.Y > ba.max.Y + clear
                    or ba.min.Z > bb.max.Z + clear or bb.min.Z > ba.max.Z + clear):
                continue
            d = a.distance_to(b)
            closest.append((d, na, nb))
            if d < 1e-3:
                vol = (a & b).volume
                if vol > 1e-3:
                    problems.append(f"{na} x {nb}: overlap {vol:.2f} mm^3")
                elif not touching_ok:
                    problems.append(f"{na} x {nb}: touching (0.00 mm)")
            elif d < clear - 1e-3:
                problems.append(f"{na} x {nb}: only {d:.2f} mm apart")
    return sorted(closest)


def check_kit(kit, label, min_clear=None, render=True, out_dir=OUT_DIR, quiet=False):
    """Run every check on one kit. Returns the list of problems (empty = good).

    min_clear defaults to the kit's own side gap: parts are designed to sit exactly gap_xy
    apart, so after tuning that gap down from a test print the checker must still agree.
    """
    t0 = time.time()
    p, parts = kit.p, kit.parts
    min_clear = min(0.3, p.gap_xy) if min_clear is None else min_clear
    problems = []
    box = {n: o.shape.bounding_box() for n, o in parts.items()}
    crate = ("panel", "post", "base", "lid", "clip", "ladder")

    for n, o in parts.items():
        if not o.shape.is_valid or len(o.shape.solids()) != 1:
            problems.append(f"{n}: invalid or {len(o.shape.solids())} solids")
        if o.kind != "ladder":       # the ladder's whole point is odd vertical gaps
            for z in (box[n].min.Z, box[n].max.Z):   # bounding boxes of filleted shapes run ~0.001 large
                if abs(z - round(z / LAYER) * LAYER) > 0.02:
                    problems.append(f"{n}: z {z:.3f} is not on a layer boundary")
        if o.kind not in crate:
            if not piece_area_ok(p, box[n]):
                problems.append(f"{n}: outside the piece area")
            if box[n].max.Z > p.rim_h + 1e-3:
                problems.append(f"{n}: pokes above the rim")

    # Bambu Studio refuses to slice an object with a whole empty layer inside it ("Object can't be
    # printed for empty layer"), and there is no setting to allow one. Every layer between the
    # bed and the top of the kit needs material somewhere: that is what the post horns are for.
    z_top = max(box[n].max.Z for n in parts)
    empty = []
    for k in range(int(z_top / LAYER) + 1):
        z = k * LAYER + LAYER / 2           # where the slicer cuts layer k
        if z > z_top:
            break
        if not any(box[n].min.Z <= z <= box[n].max.Z for n in parts):
            empty.append(z)
    if empty:
        problems.append(f"every part is absent at z {empty[0] - LAYER / 2:.1f}..{empty[-1] + LAYER / 2:.1f} mm: "
                        "an empty layer, which Bambu Studio will not slice")

    closest = _pairwise({n: o.shape for n, o in parts.items()}, min_clear, problems,
                        relaxed={n for n, o in parts.items() if o.kind == 'ladder'})

    upward = {m: [f for f in om.shape.faces() if f.normal_at().Z > 0.99] for m, om in parts.items()}
    rows = []
    for n, o in parts.items():
        zb = box[n].min.Z
        if zb < 1e-3:
            continue        # starts on the bed
        # top faces of other parts that sit just under this part (any height within the gap
        # band: the test ladder deliberately uses gaps other than gap_z)
        below = []
        for m, om in parts.items():
            if m == n or not (box[m].min.X < box[n].max.X and box[m].max.X > box[n].min.X
                              and box[m].min.Y < box[n].max.Y and box[m].max.Y > box[n].min.Y):
                continue
            below += [f for f in upward[m] if zb - 0.75 < f.center().Z < zb - 0.05]
        if not below:
            problems.append(f"{n}: floats with nothing below it")
            continue
        gap = zb - max(f.center().Z for f in below)
        cov, half = support_of(o.shape, below, zb)
        rows.append((cov, half, n, gap))
        if o.kind != "ladder" and abs(gap - p.gap_z) > 0.05:
            problems.append(f"{n}: sits {gap:.2f} above what is below it (gap_z is {p.gap_z})")
        if cov < o.min_support:
            problems.append(f"{n}: only {cov:.0%} of its first layer has material under it")
        if half > o.max_half_gap:
            problems.append(f"{n}: first layer bridges a gap about {2 * half:.1f} mm wide")
    rows.sort()

    asm = kit.use_assembly()
    use_clear = _pairwise(asm, 0.15, problems, touching_ok=True)
    for n, s in asm.items():       # a clip that is turned the wrong way floats free and never collides
        if n.endswith("_on"):
            bb = s.bounding_box()
            if not (bb.max.Z < p.rim_h + 0.01 and bb.min.Z > p.rim_h - p.pocket_below_rim - 1.0
                    and bb.min.X > -p.clip_a0 - 6 and bb.max.X < p.out + p.clip_a0 + 6
                    and bb.min.Y > -p.clip_a0 - 6 and bb.max.Y < p.out + p.clip_a0 + 6):
                problems.append(f"{n}: clip is not seated on its wall (z {bb.min.Z:.1f}..{bb.max.Z:.1f})")
    if abs(asm["lid_closed"].bounding_box().min.Z - (p.rim_h - p.lip_h)) > 0.02:
        problems.append("closed lid does not sit on the rim")

    rows_k = summary(kit)
    if not quiet:
        mass = sum(m for _, m in rows_k.values())
        bb = kit.bbox()
        print(f"\n=== {label}: {len(parts)} parts, est. {mass:.0f} g, crate {p.out:.1f} x {p.out:.1f} x "
              f"{p.rim_h + p.gap_z + p.lid_t + p.lip_h:.1f} mm, plate footprint {bb.size.X:.1f} x {bb.size.Y:.1f}, "
              f"gaps xy {p.gap_xy} z {p.gap_z} ===")
        print("  " + ", ".join(f"{k} x{c}" for k, (c, _) in sorted(rows_k.items())))
        print("  closest pairs on the plate: " + ", ".join(f"{a}~{b} {d:.2f}" for d, a, b in closest[:4]))
        print("  weakest first layers: " + ", ".join(f"{n} {cov:.0%} bridge {2 * h:.1f}" for cov, h, n, _ in rows[:5]))
        print("  closed crate, closest pairs: " + ", ".join(f"{a}~{b} {d:.2f}" for d, a, b in use_clear[:4]))
        for pr in problems:
            print(f"  !! {pr}")
        print(f"  {'FAIL' if problems else 'OK'}  ({time.time() - t0:.0f} s)")

    if render:
        out_dir.mkdir(parents=True, exist_ok=True)
        shapes = list(kit.shapes().values())
        c = p.out / 2
        render_views(shapes, out_dir / f"{label}_kit.png", ["iso", "top"], title=f"{label}: as printed")
        # sections go in as one compound: the renderer sizes its cutting box per shape, so as a
        # list, small parts far from the plane would survive the cut
        render_views(Compound(children=shapes), out_dir / f"{label}_section_mid.png", None,
                     section=f"X={c:.2f}", title=f"{label}: section X={c:.1f}")
        render_views(Compound(children=shapes), out_dir / f"{label}_section_wall.png", None,
                     section="X=0.8", title=f"{label}: section through the left wall")
        render_views(_exploded(kit), out_dir / f"{label}_exploded.png", ["iso"], title=f"{label}: take-apart")
        render_views(list(asm.values()), out_dir / f"{label}_closed.png", ["iso", "front"],
                     title=f"{label}: closed and clipped")
        render_views(Compound(children=list(asm.values())), out_dir / f"{label}_closed_section.png", None,
                     section=f"Y={c:.2f}", title=f"{label}: closed, section through a clip")
    return problems


def _exploded(kit, lift=45.0, out=14.0):
    """Lid (with what sits on it) lifted, posts and walls pushed outward, pieces left in place."""
    p, c, shapes = kit.p, kit.p.out / 2, []
    for n, o in kit.parts.items():
        s, k = o.shape, o.kind
        if k in ("lid", "clip", "ladder"):
            s = Pos(0, 0, lift) * s
        elif k in ("post", "panel"):
            bc = s.bounding_box().center()
            v = Vector(bc.X - c, bc.Y - c, 0).normalized()
            s = Pos(v.X * out, v.Y * out, 0) * s
        shapes.append(s)
    return shapes


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("presets", nargs="*", default=["test", "light", "dense"])
    ap.add_argument("--gap-xy", type=float)
    ap.add_argument("--gap-z", type=float)
    ap.add_argument("--extremes", action="store_true", help="also check gap_xy 0.25 and 0.45 (no renders)")
    ap.add_argument("--no-render", action="store_true")
    a = ap.parse_args()

    failed = False
    for preset in a.presets:
        variants = [(a.gap_xy, a.gap_z, "")]
        if a.extremes:
            variants += [(g, a.gap_z, f" @xy{g}") for g in (0.25, 0.45)]
        for gxy, gz, tag in variants:
            problems = check_kit(build_kit(preset, gap_xy=gxy, gap_z=gz), preset + tag,
                                 render=not a.no_render and not tag)
            failed |= bool(problems)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
