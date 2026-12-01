#!/usr/bin/env python3
"""ModularKit: a demo kit that prints already packed in a slot-together crate.

Students use the pieces as stand-ins for people, cars and terrain. One print gives a
crate: 4 wall panels + 4 corner posts standing on the bed, a base plate between them,
the pieces stacked inside with print-in-place gaps, and the lid printed on top as an
open tray. Flip the lid onto the box, push on 4 C-clips, done. Lift the posts and
panels out and they are kit pieces too.

Every piece is an extruded 2D profile, so nothing has an overhang and everything stacks.

Print-in-place rules (verify_kit.py checks them):
  - box parts start on the bed; only side gaps (gap_xy) between them
  - pieces start gap_z above the base plate or the piece below, and sit on what is below
  - every stack tops out flush with the rim (cap tiles fill the remainder), so the lid's
    first layer is always printed over a surface gap_z below it

Helpers next to this file:
    python models/verify_kit.py [preset]     print-in-place checks + renders
    python models/build_plates.py            x1 / x2 / x4 plate 3MFs
    python models/make_bambu_3mf.py          Bambu Studio project 3MFs

Presets: dense (tall, most pieces), light (shorter, lighter), test (mini kit with a
gap ladder, print this first to tune gap_xy / gap_z on your printer).
"""
from __future__ import annotations

import math
import os
import sys
import warnings
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

HERE = Path(__file__).parent
_SKILL = Path(os.environ.get("THREED_MODEL_SKILL", Path.home() / ".zcode/skills/3d-model")) / "scripts"

from build123d import *

try:
    from printlib import elephant_foot, cut
except ImportError:  # not running through the skill's build.py
    sys.path.insert(0, str(_SKILL))
    from printlib import elephant_foot, cut


# ---------------------------------------------------------------- parameters
@dataclass(frozen=True)
class Params:
    # the kit's standard rectangle, and how many of them fit across the box
    block_l: float = 60.0
    block_w: float = 30.0
    block_h: float = 30.0
    n_across: int = 3
    # crate
    panel_t: float = 1.6
    post_wall: float = 3.2        # fin thickness; a 2 mm fin this tall snaps too easily
    slot_depth: float = 5.0       # how far a panel end sits in a post
    base_t: float = 1.6
    lid_t: float = 2.0
    lip_h: float = 10.0           # also the depth of the lid's tray
    lip_t: float = 1.6
    skirt_t: float = 2.0
    skirt_corner_r: float = 3.0    # the skirt's inner corner radius
    post_corner_r: float = 4.0     # the skirt wraps around this: a square corner would hit it
    horn_proud: float = 0.4        # post tops stand this far above the lid plate while printing
    gap_xy: float = 0.35          # side gap between two parts that print together
    gap_z: float = 0.4            # vertical gap (2 layers at 0.2)
    rim_h: float = 0.0            # 0 = derive from the content
    # pieces
    token_t: float = 10.0
    gem_t: float = 4.4
    arch_r: float = 13.0
    pole_af: float = 13.2         # pole, across flats
    pole_l: float = 60.0
    person_w: float = 22.0
    person_h: float = 45.0
    person_base_w: float = 16.0
    car_l: float = 34.0
    car_h: float = 14.0
    tree_w: float = 18.0
    tree_h: float = 34.0
    house_w: float = 24.0
    house_h: float = 30.0
    house_body_h: float = 20.0
    gem_a: float = 10.0
    gem_b: float = 8.0
    # C-clip and the pocket / groove it engages
    clip_w: float = 10.0
    pocket_d: float = 0.8
    pocket_h: float = 2.0
    pocket_below_rim: float = 17.0   # pocket bottom, measured down from the rim
    hook_d: float = 0.6
    hook_clear: float = 0.15         # each side of a hook inside its pocket or groove
    skirt_groove_d: float = 0.8
    clip_fit: float = 0.2             # clearance between a clip and what it grips
    min_cap_t: float = 0.8            # thinnest cap tile (4 layers)

    # ------------------------------------------------------------ derived
    @property
    def in0(self):
        """Wall face to the piece area: panel + gap + post fin + gap."""
        return self.panel_t + self.gap_xy + self.post_wall + self.gap_xy

    @property
    def span(self):
        return self.n_across * self.block_w + (self.n_across - 1) * self.gap_xy

    @property
    def out(self):
        return self.span + 2 * self.in0

    @property
    def panel_l(self):
        return self.span

    @property
    def wall_leg(self):
        """Panel + gap + fin: where a slot's end wall sits, measured from the corner."""
        return self.panel_t + self.gap_xy + self.post_wall

    @property
    def fin_len(self):
        return self.in0 + self.slot_depth

    @property
    def ledge_d(self):
        return 3.0

    @property
    def ledge_h(self):
        return 2.0

    @property
    def z0(self):
        """Top of the base plate plus the vertical gap: where the first piece starts."""
        return self.base_t + self.gap_z

    @property
    def lid_size(self):
        return self.out + 2 * (self.gap_xy + self.skirt_t)

    @property
    def pocket_z(self):
        return (self.rim_h - self.pocket_below_rim, self.rim_h - self.pocket_below_rim + self.pocket_h)

    @property
    def skirt_groove_z(self):
        """Groove in the skirt, in the closed-lid position."""
        return (self.rim_h - self.lip_h + 1.5, self.rim_h - self.lip_h + 3.5)

    @property
    def skirt_groove_local(self):
        """The same groove in the lid's own (printed, upside-down) frame."""
        return tuple(self.rim_h + self.lid_t - z for z in reversed(self.skirt_groove_z))

    @property
    def pole_w(self):
        """Pole width as it lies: across the flats (the octagon's corners face diagonally)."""
        return self.pole_af

    @property
    def clip_a0(self):
        """Clip profile coordinate that lands on the panel's outer face."""
        return self.skirt_t + self.gap_xy + self.clip_fit + 1.8

    @property
    def horn_h(self):
        """How far each post reaches past the rim.

        Bambu Studio refuses to slice an object that has a whole empty layer, and the gap
        between the rim and the lid sitting on it is two of them. The posts run from the bed
        up past the lid plate instead, beside a bite cut in each corner of the plate, so no
        layer of the kit is ever empty. In use the four post tops locate the lid.
        """
        return _snap(self.gap_z + self.lid_t + self.horn_proud)

    @property
    def hook_h(self):
        return self.pocket_h - 2 * self.hook_clear

    def post_corner(self, grow=0.0):
        """The post's corner block in plan, outer corner rounded, grown outward by `grow`
        (the lid's bite is this with grow = gap_xy).

        The block is a square whose outer corner is rounded off. Grown by `grow`, the square
        grows on all four sides and the corner arc keeps its centre and gains `grow` in radius.
        """
        leg, r, g = self.wall_leg, self.post_corner_r, grow
        corner_bite = Pos(r / 2 - g, r / 2 - g) * Rectangle(r, r) - Pos(r, r) * Circle(r + g)   # [-g, r-g] square
        return Pos(leg / 2, leg / 2) * Rectangle(leg + 2 * g, leg + 2 * g) - corner_bite


# How much of the lid's first layer needs material right under it. That layer is a sheet laid
# over the whole crate opening and anchored all round on the rim. Stacks that stop short of the
# rim leave pockets under it, like the empty interior of any print-in-place lidded box: the
# sheet bridges them and only sags a little where nothing is near. So the lid needs its anchor
# ring, not full coverage.
LID_SUPPORT = 0.06
LID_HALF_GAP = math.inf            # measured from the rim, every pocket under the lid would fail

# How far the worst unsupported point of a part's first layer may be from the material under
# it: an 8 mm bridge. verify_kit.py enforces it. Parts that have a reason get their own value.
MAX_HALF_GAP = 4.0

# Which AMS slot each kind of part uses (1-based, like Bambu Studio).
KIND_EXTRUDER = {
    "panel": 1, "post": 1, "base": 1, "lid": 1, "clip": 1, "ladder": 1,
    "block": 2, "wedge": 2, "bridge": 2, "plug": 2, "pole": 2, "house": 2, "tree": 2,
    "tile": 2, "cap": 2, "person": 3, "car": 4,
}

# Landing spot for a cap tile on top of a piece, in the piece's own frame
# (width, length, x, y): the tile must sit on solid material, clear of anything that rises.
LANDING = {
    "person": (14.0, 20.0, 0.0, -11.5),   # the torso
    "car": (24.0, 5.6, 0.0, -3.4),        # the body, in front of the cabin
    "house": (6.5, 17.0, 7.75, -5.5),     # the wall beside the door
    "tree": (10.0, 12.0, 0.0, 5.0),       # the middle of the crown
}


@dataclass
class Obj:
    """One printed body in its position on the plate."""
    name: str
    shape: object
    kind: str
    min_support: float = 0.85   # fraction of its first layer that must have material below
    max_half_gap: float = MAX_HALF_GAP   # how far its worst unsupported point may be from that material

    @property
    def extruder(self):
        if self.kind == "gem":
            return 3 if int(self.name.rsplit("_", 1)[1]) % 2 else 4
        return KIND_EXTRUDER.get(self.kind, 1)


@dataclass
class Zone:
    """A stack of pieces and where its cap tile goes."""
    top: float
    land_w: float
    land_l: float
    cx: float
    cy: float
    rot: float
    min_support: float = 0.85   # fraction of the cap's first layer that must have material below
    max_half_gap: float = MAX_HALF_GAP


def _snap(v, step=0.2):
    """Round to a layer multiple so every part starts on a layer boundary."""
    return round(round(v / step) * step, 6)


def piece_area_ok(p, bb, tol=1e-3):
    """Whether a piece's bounding box stays where nothing else can touch it.

    Away from the corners the limit is the closed lid's lip; inside the corner squares the
    limit is the corner post's fins; near the floor it is the walls' ledge, which reaches
    further in than the lip does.
    """
    lip = p.panel_t + p.gap_xy + p.lip_t + p.gap_xy
    ledge = p.panel_t + p.ledge_d + p.gap_xy
    if bb.min.Z < p.z0 + p.ledge_h + p.ledge_d + p.gap_xy:
        lip = max(lip, ledge)
    hi_lip, hi_post = p.out - lip, p.out - p.in0
    corner = p.fin_len + p.gap_xy
    if bb.min.X < lip - tol or bb.max.X > hi_lip + tol or bb.min.Y < lip - tol or bb.max.Y > hi_lip + tol:
        return False
    near = (bb.min.X < corner or bb.max.X > p.out - corner) and (bb.min.Y < corner or bb.max.Y > p.out - corner)
    return not near or (bb.min.X >= p.in0 - tol and bb.min.Y >= p.in0 - tol
                        and bb.max.X <= hi_post + tol and bb.max.Y <= hi_post + tol)


# ---------------------------------------------------------------- piece builders
# Each returns a part in its print orientation: profile in XY, bounding box centred on
# the origin, extruded from Z=0.
def _finish(part, top_r=0.6, foot=0.2, vert_r=0.0, lowest_only=False):
    """Round vertical edges (optional), chamfer the bed edges, fillet the top edge.

    Vertical fillets are done in 3D on the extruded prism: 2D fillets on a union of sketches
    fail in build123d 0.13 as soon as the sketch's vertices were rebuilt.
    """
    if vert_r:
        edges = part.edges().filter_by(Axis.Z)
        part = fillet(edges.group_by(Axis.Y)[0] if lowest_only else edges, vert_r)
    if foot:
        part = elephant_foot(part, foot)
    if top_r:
        try:
            part = fillet(part.faces().sort_by(Axis.Z)[-1].edges(), top_r)
        except Exception as exc:  # thin necks and notches can defeat it; a sharp top prints fine
            warnings.warn(f"top fillet {top_r:g} skipped: {exc}")
    return part


def _round_corners(prof, pred, r):
    """2D fillet on the profile vertices where pred(x, y) holds.

    Done before extruding: afterwards the top-edge fillet runs along tangent arcs instead
    of having to blend across concave corners, which OCCT does asymmetrically.
    """
    with BuildSketch() as s:
        insert(prof)
        verts = [v for v in s.vertices() if pred(v.X, v.Y)]
        if verts:
            fillet(verts, r)
    return s.sketch


def block(p):
    return _finish(extrude(RectangleRounded(p.block_l, p.block_w, 2.0), amount=p.block_h), 1.0, 0.3)


def wedge(p):
    """Ramp: right triangle, legs block_l x block_h, block_w deep."""
    a, b = p.block_l / 2, p.block_h / 2
    tip = 2.0        # the sharp tip is cut back to a 1 mm flat: a knife edge does not print
    # The right angle stays at (-a, -b) so the hypotenuse runs through the origin: that is what
    # lets two wedges pair up into a slab (see _crate_layout). The bbox is 1 mm off-centre.
    part = extrude(Polygon((-a, -b), (a - tip, -b), (a - tip, -b + tip / 2), (-a, b), align=None),
                   amount=p.block_w)
    # Only the two corners on the short leg get rounded, and the 63 deg one only a little:
    # a 2 mm fillet on a sharp corner pulls the tip back several mm and shrinks the footprint.
    part = fillet([e for e in part.edges().filter_by(Axis.Z) if e.center().Y > 0], 1.2)
    part = fillet([e for e in part.edges().filter_by(Axis.Z) if e.center().Y < 0 and e.center().X < 0], 2.0)
    return _finish(part, 0.5, 0.3)


def bridge(p):
    """block_l x block_h slab with a semicircular arch cut out of the bottom edge."""
    slab = RectangleRounded(p.block_l, p.block_h, 2.0)
    arch = Pos(0, -p.block_h / 2) * Circle(p.arch_r)
    return _finish(extrude(slab - arch, amount=p.block_w), 0.8, 0.3)


def plug(p):
    """The half disc that came out of the bridge: a hill / tunnel when stood on its edge."""
    r = p.arch_r - p.gap_xy
    half = Circle(r) - Pos(0, -(r + 1) / 2) * Rectangle(4 * r, r + 1)   # keep the upper half
    return _finish(extrude(Pos(0, -r / 2) * half, amount=p.block_w), 0.6, 0.3)


def pole(p):
    """Octagonal prism lying along x: a cylinder that prints flat and does not roll off the desk."""
    radius = p.pole_af / (2 * math.cos(math.radians(22.5)))     # corner radius for this across-flats
    upright = extrude(RegularPolygon(radius, 8, rotation=22.5), amount=p.pole_l)
    return _finish(Pos(-p.pole_l / 2, 0, p.pole_af / 2) * Rot(0, 90, 0) * upright, 0.6, 0.25)


def person(p):
    hb, hs, hr = p.person_base_w / 2, p.person_w / 2, 7.0
    torso = Polygon((-hb, 0), (hb, 0), (hs, 28), (-hs, 28), align=None)
    prof = torso + Pos(0, 30) * Rectangle(8, 8) + Pos(0, p.person_h - hr) * Circle(hr)   # neck, head
    prof = _round_corners(prof, lambda x, y: y > 1.0, 1.0)      # shoulders and both neck joints
    return _finish(extrude(Pos(0, -p.person_h / 2) * prof, amount=p.token_t),
                   0.6, 0.25, vert_r=2.0, lowest_only=True)             # rounded feet


def car(p):
    body = Pos(0, 4.5) * RectangleRounded(p.car_l, 9.0, 2.5)
    cabin = Pos(-2.0, 10.5) * RectangleRounded(14.0, 7.0, 2.5)
    cabin = _round_corners(body + cabin, lambda x, y: abs(y - 7.0) < 0.2, 1.5)   # where the cabin meets the body
    return _finish(extrude(Pos(0, -p.car_h / 2) * cabin, amount=p.token_t), 0.5, 0.25)


def tree(p):
    """Lollipop tree: the crown is wide enough to stack on and to land a cap tile on."""
    w, h = p.tree_w, p.tree_h
    trunk = Pos(0, 6) * Rectangle(6, 12)
    crown = Pos(0, h - 12) * Ellipse(w / 2, 12)     # 24 tall, overlapping the trunk by 2 mm
    crown = _round_corners(trunk + crown, lambda x, y: abs(x) < 3.1 and 10.0 < y < 11.5, 1.0)   # trunk into crown
    return _finish(extrude(Pos(0, -h / 2) * crown, amount=p.token_t),
                   0.5, 0.25, vert_r=1.0, lowest_only=True)


def house(p):
    w, h, bh = p.house_w, p.house_h, p.house_body_h
    body = Pos(0, bh / 2) * Rectangle(w, bh)
    roof = Polygon((-w / 2, bh - 1), (w / 2, bh - 1), (0, h), align=None)
    door = Pos(0, 5.5) * SlotOverall(18.0, 7.0, rotation=90)
    prof = _round_corners(body + roof, lambda x, y: 18.5 < y < 19.5, 1.0)   # eaves
    return _finish(extrude(Pos(0, -h / 2) * (prof - door), amount=p.token_t), 0.5, 0.25)


_GEM_SHAPES = (  # radius multipliers for 7 points around an ellipse, one row per variant
    (1.00, 0.88, 1.00, 0.92, 0.96, 0.86, 0.98),
    (0.90, 1.00, 0.92, 1.00, 0.86, 0.98, 0.94),
    (0.96, 0.92, 0.86, 0.98, 1.00, 0.90, 1.00),
)


def gem(p, variant=0):
    """Small pebble. A different outline per variant so a handful does not look like a grid."""
    jit = _GEM_SHAPES[variant % len(_GEM_SHAPES)]
    pts = [(p.gem_a / 2 * jit[i] * math.cos(2 * math.pi * i / 7 - math.pi / 2),
            p.gem_b / 2 * jit[i] * math.sin(2 * math.pi * i / 7 - math.pi / 2)) for i in range(7)]
    return _finish(extrude(Polygon(*pts, align=None), amount=p.gem_t), 0.0, 0.2, vert_r=1.2)


def tile(w, l, t):
    """Flat platform. Caps that fill a stack out to the rim are tiles too."""
    r = min(1.5, w / 4, l / 4)
    return _finish(extrude(RectangleRounded(w, l, r), amount=t),
                   min(0.6, t / 4) if t >= 1.6 else 0.0, 0.15)


def _clip_profile(p):
    """The clip's side profile in its own centred frame, plus where that frame sits when installed.

    x runs from outside the box toward the wall; y runs up the wall from the underside of the
    bottom hook. Returns (points, width, length, face_x, face_z): put the printed clip at
    x = -face_x and z = face_z (after turning it upright) and its hooks land in the pocket
    and groove.
    """
    g0, g1 = p.skirt_groove_z                      # groove in the skirt, closed-lid heights
    z0 = 0.0                                       # underside of the bottom hook, = pocket_z[0] + fit/2
    hc = p.hook_clear
    z1 = p.hook_h                                 # top of the bottom hook, hook_clear under the pocket roof
    z_pocket = p.pocket_z[0] + hc                  # underside of the bottom hook
    z_shelf = p.rim_h - p.lip_h - p.clip_fit - z_pocket   # shelf top, just under the skirt's end
    a_in = -p.clip_fit                             # inner face of the lower spine
    a_skirt = -(p.skirt_t + p.gap_xy)              # skirt outer face
    a_up = a_skirt - p.clip_fit                    # inner face of the upper spine
    a_tip = a_skirt + p.skirt_groove_d - hc
    z_g0 = g0 + hc - z_pocket
    z_g1 = g1 - hc - z_pocket
    raw = [  # (a, z) with a = 0 at the panel's outer face and z = 0 under the bottom hook
        (a_in - 1.2, z0), (p.hook_d, z0), (p.hook_d, z1), (a_in, z1),
        (a_in, z_shelf), (a_up, z_shelf), (a_up, z_g0), (a_tip, z_g0), (a_tip, z_g1),
        (a_up - 1.8, z_g1), (a_up - 1.8, z_shelf - 1.2), (a_in - 1.2, z_shelf - 1.2),
    ]
    raw = [(p.clip_a0 + a, p.pocket_z[0] + p.hook_clear + z) for a, z in raw]
    cx = (max(a for a, _ in raw) + min(a for a, _ in raw)) / 2
    cy = (max(b for _, b in raw) + min(b for _, b in raw)) / 2
    w = max(a for a, _ in raw) - min(a for a, _ in raw)
    l = max(b for _, b in raw) - min(b for _, b in raw)
    return [(a - cx, b - cy) for a, b in raw], w, l, cx, cy     # panel face at x = 0, hook underside at pocket


def clip(p):
    """C-clip that locks the lid: bottom hook in a wall pocket, top hook in the skirt groove.

    Printed lying on its side (profile in XY, clip_w tall) on the lid's tray floor. A pad under
    it would have to follow the clip's outline to leave its mouth open, and then it is just as
    thin a strip as the clip's own first layer, so there is none.
    """
    return extrude(Polygon(*_clip_profile(p)[0], align=None), amount=p.clip_w)


def comb(gaps=(0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50), tooth_t=1.6, height=6.0):
    """Test-kit ladder: fins separated by candidate side gaps, left (tightest) to right.

    After printing, wiggle each fin. A fin that moves means that gap prints free.
    """
    n = len(gaps) + 1
    width = n * tooth_t + sum(gaps)
    part = Pos(0, -3.5, 0) * Box(width + 4, 3.0, height, align=(Align.CENTER, Align.CENTER, Align.MIN))
    x = -width / 2 + tooth_t / 2
    for i in range(n):
        if i:
            x += gaps[i - 1]
        part += Pos(x, 1.5, 0) * Box(tooth_t, 7.0, height, align=(Align.CENTER, Align.CENTER, Align.MIN))
        x += tooth_t
    return part


def _font():
    for cand in ("/usr/share/fonts/TTF/DejaVuSans-Bold.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        if Path(cand).exists():
            return cand
    return None


def step_tile(t, label):
    """Test-kit ladder: a 10 x 10 tile with its vertical gap (in tenths of a mm) engraved."""
    part = extrude(RectangleRounded(10, 10, 1.5), amount=t)
    txt = Text(label, 5.5, font="DejaVu Sans", font_path=_font(), align=(Align.CENTER, Align.CENTER))
    return part - Pos(0, 0, t) * extrude(txt, amount=-0.4)


def build_pieces(p):
    """One of each piece kind, in its print orientation. Needs rim_h (the clip uses it)."""
    out = {"block": block(p), "wedge": wedge(p), "bridge": bridge(p), "plug": plug(p), "pole": pole(p),
           "person": person(p), "car": car(p), "tree": tree(p), "house": house(p)}
    for v in range(len(_GEM_SHAPES)):
        out[f"gem_{v}"] = gem(p, v)
    return out


# ---------------------------------------------------------------- crate builders
def _spin(p, shape, k):
    """Rotate about the box centre by k quarter turns (the box is square)."""
    c = p.out / 2
    return Pos(c, c, 0) * Rot(0, 0, 90 * k) * Pos(-c, -c, 0) * shape


def _windows(p, style):
    """Window cutouts for the left wall, as sketches in the (y, z) plane."""
    lo, hi = 12.0, p.rim_h - 23.0        # keep the ledge zone and the clip pocket solid
    if style == "road" or hi - lo < 20.0:
        return []
    cuts = []
    if style == "arches":
        h = min(41.0, hi - lo)
        cuts += [Pos(p.out * f, lo + h / 2) * SlotOverall(h, 14.0, rotation=90) for f in (0.22, 0.5, 0.78)]
    elif style == "house":
        h = min(40.0, hi - lo)
        cuts.append(Pos(p.out * 0.33, lo + h / 2) * SlotOverall(h, 14.0, rotation=90))
        cuts += [Pos(p.out * f, lo + min(26.0, h * 0.65)) * RectangleRounded(13.0, 13.0, 2.0)
                 for f in (0.66, 0.84)]
    elif style == "shop":
        h = min(50.0, hi - lo)
        cuts.append(Pos(p.out / 2, lo + h / 2) * RectangleRounded(min(44.0, p.out * 0.42), h, 3.0))
    return cuts


def wall(p, style):
    """Left wall in place: x in [0, panel_t], y in [in0, out - in0], z in [0, rim_h].

    Inner face carries the ledge that hooks under the base plate; outer face carries the
    clip pocket just below the rim.
    """
    t, g, y0, L = p.panel_t, p.gap_xy, p.in0, p.panel_l
    part = Pos(0, y0, 0) * Box(t, L, p.rim_h, align=(Align.MIN, Align.MIN, Align.MIN))
    for sk in _windows(p, style):      # sketch on the wall plane first, then shift (Pos * Plane * x misplaces)
        part -= Pos(-1, 0, 0) * extrude(Plane.YZ * sk, amount=t + 2)

    zl = p.z0                                  # ledge underside, gap_z above the base plate
    x1 = t + p.ledge_d
    gusset = [(t, zl), (x1 - 1.0, zl), (x1, zl + 1.0),              # 45 deg under the outer edge
              (x1, zl + p.ledge_h), (t, zl + p.ledge_h + p.ledge_d)]
    y_end = p.fin_len + g                      # stop short of the corner post's fins
    part += Pos(0, y0 + L - y_end, 0) * Rot(90, 0, 0) * \
        extrude(Polygon(*gusset, align=None), amount=L - 2 * y_end)

    pz0, pz1 = p.pocket_z
    part -= Pos(-1, y0 + L / 2 - (p.clip_w + 0.4) / 2, pz0) * \
        Box(1 + p.pocket_d, p.clip_w + 0.4, pz1 - pz0, align=(Align.MIN, Align.MIN, Align.MIN))

    part = elephant_foot(part, 0.15)      # keep the bed strip wide: a tall thin wall needs the grip
    return chamfer(part.faces().sort_by(Axis.Z)[-1].edges(), 0.3)


def post(p):
    """Front-left corner post: a solid corner block plus two fins that form the panel slots.

    Each panel end slides into the gap between the corner block and a fin, with gap_xy on
    every face, so the post lifts straight off and drops back on. The corner block carries on
    past the rim as the horn (see Params.horn_h).
    """
    t, g, w, fl = p.panel_t, p.gap_xy, p.post_wall, p.fin_len
    face = (p.post_corner()                                        # solid corner: the slots' end wall
            + Pos(t + g + w / 2, fl / 2) * Rectangle(w, fl)       # fin beside the panel that runs along y
            + Pos(fl / 2, t + g + w / 2) * Rectangle(fl, w))      # fin above the panel that runs along x
    part = extrude(face, amount=p.rim_h) + Pos(0, 0, p.rim_h) * extrude(p.post_corner(), amount=p.horn_h)
    part = elephant_foot(part, 0.3)
    return chamfer(part.faces().sort_by(Axis.Z)[-1].edges(), 0.3)


def base_plate(p):
    """Base plate between the walls, notched around the corner posts' fins."""
    a = p.panel_t + p.gap_xy
    s = p.out - 2 * a
    face = Pos(p.out / 2, p.out / 2) * Rectangle(s, s)
    nx, ny = p.in0, p.fin_len + p.gap_xy
    notch = Pos(nx / 2, ny / 2) * Rectangle(nx, ny) + Pos(ny / 2, nx / 2) * Rectangle(ny, nx)
    for k in range(4):
        face -= _spin(p, notch, k)
    return elephant_foot(extrude(face, amount=p.base_t), 0.2)


def lid(p):
    """Lid as printed: plate down (this is the tray floor), lip segments and skirt pointing up.

    Closed on the box the plate sits on the rim, the lip drops inside the walls and the
    skirt hangs outside them with the clip groove near its end.
    """
    S, c, r = p.lid_size, p.out / 2, 4.0
    outer = Pos(c, c) * RectangleRounded(S, S, r)

    def ring(d, corner_r):
        """Ring of width d at the plate's edge."""
        return Pos(c, c) * (RectangleRounded(S, S, r) - RectangleRounded(S - 2 * d, S - 2 * d, corner_r))

    # a bite out of each corner: the post horns run up past the rim beside the plate
    bites = [_spin(p, p.post_corner(grow=p.gap_xy), k) for k in range(4)]
    plate = extrude(outer, amount=p.lid_t)
    for bite in bites:
        plate = cut(plate, Pos(0, 0, -1) * extrude(bite, amount=p.lid_t + 2), "lid plate bite")
    part = chamfer(plate.faces().sort_by(Axis.Z)[0].edges(), 0.4)   # the lid's top edge in use
    skirt = extrude(ring(p.skirt_t, p.skirt_corner_r), amount=p.lip_h)
    for bite in bites:
        skirt -= Pos(0, 0, -1) * extrude(bite, amount=p.lip_h + 2)
    skirt = Pos(0, 0, p.lid_t) * skirt
    g0, g1 = p.skirt_groove_local          # in the lid's frame, so cut after lifting the skirt into place
    skirt -= Pos(0, 0, g0) * extrude(ring(p.skirt_groove_d, r - p.skirt_groove_d), amount=g1 - g0)
    skirt = chamfer(skirt.faces().sort_by(Axis.Z)[-1].edges(), 0.3)   # the skirt's lower edge in use
    part += skirt

    lip_len = p.out - 2 * (p.fin_len + p.gap_xy)
    lip = Pos(p.panel_t + p.gap_xy + p.lip_t / 2, c, p.lid_t) * \
        extrude(Rectangle(p.lip_t, lip_len), amount=p.lip_h)
    lip = chamfer(lip.faces().sort_by(Axis.Z)[-1].edges(), 0.3)
    for k in range(4):
        part += _spin(p, lip, k)
    return part


def use_lid(p, lid_print):
    """The printed lid flipped onto the box."""
    c = p.out / 2
    return Pos(c, c, p.rim_h) * Rot(180, 0, 0) * Pos(-c, -c, -p.lid_t) * lid_print


def use_clip(p, clip_print, k):
    """A clip pushed onto wall k (0 = left wall, then a quarter turn each time)."""
    cx, cy = _clip_profile(p)[3:]
    placed = Pos(-cx, p.out / 2 + p.clip_w / 2, cy) * Rot(90, 0, 0) * clip_print
    return _spin(p, placed, k)


# ---------------------------------------------------------------- layout
class Layout:
    """Places pieces into the box and keeps a registry of every printed body."""

    def __init__(self, p, pieces):
        self.p = p
        self.pieces = pieces
        self.parts = {}
        self.count = Counter()

    def put(self, kind, x, y, z, rot=0.0, shape=None, min_support=0.85, name_kind=None,
            max_half_gap=MAX_HALF_GAP):
        self.count[kind] += 1
        name = f"{name_kind or kind}_{self.count[kind]:02d}"
        if shape is None:       # kinds with variants (gem_0, gem_1, ...) cycle through them
            shape = self.pieces[kind] if kind in self.pieces else \
                self.pieces[f"{kind}_{self.count[kind] % sum(k.startswith(kind + '_') for k in self.pieces)}"]
        self.parts[name] = Obj(name, Pos(x, y, z) * Rot(0, 0, rot) * shape, name_kind or kind, min_support,
                               max_half_gap)
        return name

    def stack(self, kind, x, y, z, n, rot=0.0, min_support=0.85, shape=None):
        """n identical pieces stacked flat; returns the top of the stack."""
        bb = (self.pieces[kind] if shape is None and kind in self.pieces else shape).bounding_box()
        h = _snap(bb.size.Z)      # bounding boxes run ~0.001 large; heights are whole layers
        for _ in range(n):
            self.put(kind, x, y, z, rot, shape, min_support)
            z += h + self.p.gap_z
        return z - self.p.gap_z

    def up(self, top):
        return _snap(top + self.p.gap_z)

    def deck(self, kinds, cx, cy, z, rot=0.0):
        """A stack of mixed tokens on one footprint.

        Trees sit a little lower so their feet line up with the person below; cars go in
        sideways (their length along the stack). Returns the top piece's info.
        """
        last = None
        for kind in kinds:
            r = 90 if kind == "car" else rot
            dy = -(self.p.person_h - self.p.tree_h) / 2 if kind == "tree" else 0.0
            top = self.stack(kind, cx, cy + dy, z, 1, r)
            last = (top, kind, cx, cy + dy, r)
            z = self.up(top)
        return last

    def zone(self, top, kind, cx, cy, rot):
        w, l, dx, dy = LANDING[kind]
        a = math.radians(rot)
        return Zone(top, w, l, cx + dx * math.cos(a) - dy * math.sin(a), cy + dx * math.sin(a) + dy * math.cos(a), rot)

    def caps(self, zones):
        """A tile on every stack that fills it out to the rim (zones without a landing skip)."""
        for i, z in enumerate(zones, 1):
            if not z.land_w:
                continue
            t = _snap(self.p.rim_h - self.p.gap_z - z.top)
            if t < self.p.min_cap_t - 1e-6:
                raise ValueError(f"stack {i} tops out at {z.top:.1f}, too close to the rim "
                                 f"{self.p.rim_h:.1f} for a {t:.1f} mm cap")
            self.put("cap", z.cx, z.cy, self.up(z.top), z.rot, min_support=z.min_support, max_half_gap=z.max_half_gap,
                     shape=tile(z.land_w, z.land_l, t))


# What each deck holds, bottom first. Persons carry trees or sideways cars, never the
# other way round: a person's head and a car's ends would hang in mid-air.
PRESETS = {
    "dense": dict(
        blocks=3, wedge_deck=["person"] * 5 + ["tree"], pole_layers=2, cars=4, houses=4,
        tray_deck=["person"] * 7 + ["tree"], side_deck=["person"] * 7 + ["car"] * 2,
    ),
    "light": dict(
        blocks=2, wedge_deck=["person"] * 3 + ["tree"], pole_layers=1, cars=3, houses=3,
        tray_deck=["person"] * 5 + ["tree"], side_deck=["person"] * 6 + ["car"],
    ),
}


def _crate_layout(L, spec):
    """The full-size crate: three cells across.

      column 1        column 2             column 3
      blocks          wedge slab           gem tray + platform, then token decks
      + person        + token deck
      ---------------- bridge + plug, poles, car and house decks on top --------
    """
    p, O, g, z0 = L.p, L.p.in0, L.p.gap_xy, L.p.z0
    A = p.block_w
    zones = []

    x1, y1 = O + A / 2, O + A + g / 2                # blocks lie lengthwise along the column
    top = L.stack("block", x1, y1, z0, spec["blocks"], rot=90)
    top = L.stack("person", x1, y1 + 2, L.up(top), 1)
    zones.append(L.zone(top, "person", x1, y1 + 2, 0))

    # wedge slab: two ramps paired into one 60 x 30 block, each slid 0.39 along its short
    # leg so the hypotenuses end up gap_xy apart (the slab is then 60.78 long, so it sits
    # 0.4 low: there are no corner posts in the way here, only the lid's lip, 1.6 mm further)
    sx = O + A + g
    cx, cy, cyw = sx + A / 2, O + 23.0, O + A - 0.125
    off = p.gap_xy * math.sqrt(5) / 2      # 0.39 each: the lines are 2 x this apart vertically
    L.put("wedge", cx, cyw - off, z0, rot=90)
    L.put("wedge", cx, cyw + off, z0, rot=270)
    top, kind, x, y, r = L.deck(spec["wedge_deck"], cx, cy, L.up(z0 + p.block_w))
    zones.append(L.zone(top, kind, x, y, r))

    y3 = O + 2 * A + 2 * g                            # bridge row
    L.put("bridge", O + p.block_l / 2, y3 + A / 2, z0)
    L.put("plug", O + p.block_l / 2, y3 + (p.arch_r - g) / 2, z0)
    # decks straight on the slab, then the poles laid across their tops (last, so nothing has
    # to start its first layer on a pole's narrow flats)
    base = L.up(z0 + p.block_w)
    tops = [L.stack("car", O + p.car_l / 2 + 0.5, y3 + dy, base, spec["cars"])
            for dy in (7.9, p.car_h + g + 7.9)]
    hx, hy = O + p.car_l + 1.35 + p.house_w / 2, y3 + A / 2
    tops.append(L.stack("house", hx, hy, base, spec["houses"]))
    top = max(tops)          # the decks get no cap of their own: the poles lie across their tops
    for _ in range(spec["pole_layers"]):
        zz = L.up(top)
        for dy in (7.9, p.car_h + g + 7.9):
            # the pole bridges the house's doorway and the gaps between decks: 7 mm at most
            L.put("pole", O + p.pole_l / 2, y3 + dy, zz, min_support=0.6)
        top = zz + p.pole_af
    # a platform tile lies across the logs, the block's footprint again: under the lid it is
    # a full sheet instead of a pocket. Its own first layer rests on two round tops, so its
    # support is a line along each crest, 14 mm apart; between the logs it drops 3 mm onto
    # their shoulders. It is allowed a 9 mm bridge for that.
    row_l, row_cy = p.car_h + g + p.pole_af, y3 + 7.9 + (p.car_h + g) / 2     # the two logs' extent
    zones.append(Zone(top, p.block_l, row_l, O + p.block_l / 2, row_cy, 0, min_support=0.15, max_half_gap=4.5))

    x4 = sx + A + g                                   # token column
    cx = x4 + p.person_w / 2
    cy = O + 22.5
    for dx in (-(p.gem_a + g) / 2, (p.gem_a + g) / 2):
        for i in range(5):
            L.put("gem", cx + dx, cy + (i - 2) * (p.gem_b + g), z0)
    top = L.stack("tile", cx, cy, L.up(z0 + p.gem_t), 1, min_support=0.45,   # bridges gem-to-gem
                  shape=tile(p.person_w, 45.0, 6.0))
    top, kind, x, y, r = L.deck(spec["tray_deck"], cx, cy, L.up(top))
    zones.append(L.zone(top, kind, x, y, r))

    cy = O + 45.7 + p.person_h / 2
    top, kind, x, y, r = L.deck(spec["side_deck"], cx, cy, z0)
    zones.append(L.zone(top, kind, x, y, r))
    return zones


def _test_layout(L):
    """Mini kit: two cells across, a block stack and a bridge stack. Prints in under an hour."""
    p, O, g, z0 = L.p, L.p.in0, L.p.gap_xy, L.p.z0
    A = p.block_w
    top = L.stack("block", O + A, O + A / 2, z0, 1)
    top = L.stack("person", O + A, O + A / 2, L.up(top), 1, rot=90)
    z1 = L.zone(top, "person", O + A, O + A / 2, 90)
    y2 = O + A + g
    L.put("bridge", O + p.block_l / 2, y2 + A / 2, z0)
    L.put("plug", O + p.block_l / 2, y2 + (p.arch_r - g) / 2, z0)
    top = L.stack("car", O + p.block_l / 2, y2 + A / 2, L.up(z0 + p.block_w), 1)
    return [z1, L.zone(top, "car", O + p.block_l / 2, y2 + A / 2, 0)]


class Kit:
    """Everything that prints for one kit, in print position."""

    def __init__(self, p, parts):
        self.p = p
        self.parts = parts        # name -> Obj, crate and pieces
        self.pieces = {}          # the un-placed canonical pieces
        self.lid_z = 0.0
        self.clip_z = {}

    @property
    def names(self):
        return list(self.parts)

    def shapes(self):
        return {n: o.shape for n, o in self.parts.items()}

    def by_kind(self):
        out = {}
        for n, o in self.parts.items():
            out.setdefault(o.kind, []).append(n)
        return out

    def bbox(self):
        return Compound(children=list(self.shapes().values())).bounding_box()

    def use_assembly(self):
        """Crate closed and clipped: base, walls, posts, lid and clips where a student puts them."""
        asm = {n: o.shape for n, o in self.parts.items() if o.kind in ("panel", "post", "base")}
        asm["lid_closed"] = use_lid(self.p, self.parts["lid"].shape.moved(Location((0, 0, -self.lid_z))))
        for i, n in enumerate(self.by_kind().get("clip", [])[:4]):
            asm[f"{n}_on"] = use_clip(self.p, self.pieces["clip"], i)   # the loose clip, not its turned print copy
        return asm


def build_kit(preset="dense", gap_xy=None, gap_z=None, rim_h=None):
    """Build one kit. rim_h is derived from the content unless given."""
    if preset not in PRESETS and preset != "test":
        raise ValueError(f"unknown preset {preset!r}; known: test, {', '.join(PRESETS)}")
    p = Params()
    p = replace(p, n_across=2) if preset == "test" else p
    if gap_xy is not None:
        p = replace(p, gap_xy=gap_xy)
    if gap_z is not None:
        p = replace(p, gap_z=gap_z)

    # the layout does not depend on rim_h; lay it out, derive the rim, then build for it
    probe = replace(p, rim_h=100.0)
    L = Layout(p, build_pieces(probe))
    zones = (_test_layout if preset == "test" else lambda l: _crate_layout(l, PRESETS[preset]))(L)
    top = max(z.top for z in zones)
    capped = max(z.top for z in zones if z.land_w)
    p = replace(p, rim_h=rim_h if rim_h is not None else _snap(top + 1.2))
    if p.rim_h < max(capped + p.gap_z + p.min_cap_t, top + p.gap_z + 0.4) - 1e-3:
        raise ValueError(f"rim_h {p.rim_h} is too low for a stack that tops out at {top:.1f}")
    L.p = p
    L.caps(zones)

    L.parts["base"] = Obj("base", base_plate(p), "base")
    for i, style in enumerate(("road", "arches", "house", "shop")):
        L.parts[f"panel_{style}"] = Obj(f"panel_{style}", _spin(p, wall(p, style), i), "panel")
    post_part = post(p)
    for i in range(4):
        L.parts[f"post_{i + 1}"] = Obj(f"post_{i + 1}", _spin(p, post_part, i), "post")

    k = Kit(p, L.parts)
    k.pieces = build_pieces(p)
    k.pieces["clip"] = clip(p)
    k.lid_z = p.rim_h + p.gap_z
    k.parts["lid"] = Obj("lid", Pos(0, 0, k.lid_z) * lid(p), "lid", min_support=LID_SUPPORT,
                         max_half_gap=LID_HALF_GAP)

    # clips print loose on the tray floor, one toward each corner; the test kit adds its ladder
    floor = k.lid_z + p.lid_t
    c = p.out
    for i, (x, y) in enumerate(((10, 10), (c - 10, 10), (10, c - 10), (c - 10, c - 10)), 1):
        n = f"clip_{i:02d}"
        k.clip_z[n] = floor + p.gap_z
        k.parts[n] = Obj(n, Pos(x, y, k.clip_z[n]) * Rot(0, 0, 90 * (i - 1)) * k.pieces["clip"], "clip")
    if preset == "test":
        z = floor + p.gap_z
        k.parts["ladder_comb"] = Obj("ladder_comb", Pos(c / 2, c / 2 - 7, z) * comb(), "ladder")
        for i, (dx, dy, gap) in enumerate(((-12, 11, 0.2), (12, 11, 0.5)), 1):
            x, y, last = c / 2 + dx, c / 2 + dy, z
            for suffix, t in (("a", 0.0), ("b", gap), ("c", 0.3)):
                if (i, suffix) == (2, "c"):
                    break
                n = f"ladder_step_{i}{suffix}"
                k.parts[n] = Obj(n, Pos(x, y, last + t) * (step_tile(1.6, str(round(t * 10))) if t else
                                                           extrude(RectangleRounded(10, 10, 1.5), amount=1.6)),
                                 "ladder")
                last += t + 1.6
    return k


def catalog(preset="dense"):
    """One of each unique part, centred on the origin, for the skill's build.py."""
    k = build_kit(preset)
    p = k.p
    out = {kind: shp for kind, shp in k.pieces.items() if not kind.startswith("gem") or kind == "gem_0"}
    for kind in ("base", "lid", "panel_road", "panel_arches", "panel_house", "panel_shop", "post_1"):
        s = k.parts[kind].shape
        bb = s.bounding_box()
        out[kind] = s.moved(Location((-bb.center().X, -bb.center().Y, -bb.min.Z)))
    caps = k.by_kind().get("cap", [])
    if caps:
        s = k.parts[caps[0]].shape
        out["cap_example"] = s.moved(Location((0, 0, -s.bounding_box().min.Z)))
    return out


def printed_mass_g(shape, density=1.24):
    """Rough slicer estimate: two perimeters everywhere plus 10% infill of the rest."""
    vol, area = shape.volume, shape.area
    shell = min(vol, area * 0.84)
    return (shell + 0.10 * max(vol - shell, 0.0)) / 1000 * density


def summary(k):
    """Per-kind counts and estimated mass."""
    rows = {}
    for o in k.parts.values():
        c, m = rows.get(o.kind, (0, 0.0))
        rows[o.kind] = (c + 1, m + printed_mass_g(o.shape))
    return rows


if __name__ == "__main__":
    for name in (sys.argv[1:] or ["test", "light", "dense"]):
        kit = build_kit(name)
        rows = summary(kit)
        pp = kit.p
        bb = kit.bbox()
        print(f"\n{name}: {len(kit.parts)} parts, about {sum(m for _, m in rows.values()):.0f} g, "
              f"crate {pp.out:.1f} x {pp.out:.1f} x {pp.rim_h + pp.gap_z + pp.lid_t + pp.lip_h:.1f} mm "
              f"(lid {pp.lid_size:.1f}), plate footprint {bb.size.X:.1f} x {bb.size.Y:.1f}")
        for kind, (c, m) in sorted(rows.items()):
            print(f"  {kind:14s} x{c:<3d} {m:6.1f} g")
