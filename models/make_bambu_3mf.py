#!/usr/bin/env python3
"""Turn the plain plate 3MFs from build_plates.py into Bambu Studio project 3MFs.

Same idea as DelphianBallisticsGroup's make_bambu_3mf.py (plain 3MF with Metadata/ injected
and the BambuStudio namespace patched into the model), with three differences that matter
for a kit that prints in place:

  - each kit is ONE object made of named parts. Bambu Studio never re-arranges parts inside
    an object, will not drop them to the bed one at a time, and only runs its toolpath
    conflict check between objects: as four neighbouring objects a kit fails that check
  - every part carries its extruder (crate, terrain, red, blue)
  - the slicer settings are not typed by hand: they are the presets that ship with the
    Bambu Studio installed on this machine, with their inheritance followed (its command
    line does not do that), over the full key set Bambu Studio exports. Only a handful are
    overridden (see OVERRIDES).

It can also exercise the result with that same Bambu Studio, headless:
    --check    load the file with Bambu Studio's importer (--info) and compare object and
               part counts and volumes with what went in, then have it export the project
               again and compare every part's name and extruder with what went in
    --slice   slice the plate with nothing but the settings in the file and report the
               predicted time, filament use and the settings it really used
The command line of Bambu Studio 02.08.02.61 always slices with a single filament, whatever
the file says (part extruders, object extruders, a per-plate filament list and --load-filaments
were all tried), so that slice is a one-colour print: it proves the geometry, the
print-in-place gaps and the settings. The colour assignment is proven only as far as the
importer: it gives every part the extruder written here (that is what --check's re-export
shows). Look at the parts' filaments in the GUI once before printing.

Usage:
    python models/make_bambu_3mf.py <plain.3mf> [...] [--out DIR] [--check] [--slice]
                                         [--single-colour] [--bambu PATH] [--profiles DIR]
<plain.3mf> comes from build_plates.py; part extruders are read from the <preset>_manifest.json
next to it. Output goes to out DIR (models/print by default) as
ModularKit_<preset>_x<N>_bambu.3mf.
"""
from __future__ import annotations

import argparse
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import Counter
from datetime import date
from pathlib import Path
from xml.etree import ElementTree as ET

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from kit import KIND_EXTRUDER  # noqa: E402

CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
BAMBU_NS = "http://schemas.bambulab.com/package/2021"
DESIGNER = "nullsect0r"

# Bambu Studio on this machine and the presets it ships with
BAMBU = shutil.which("bambu-studio") or "/usr/bin/bambu-studio"
PROFILES = Path("/opt/bambustudio-bin/resources/profiles/BBL")
MACHINE = "machine/Bambu Lab X1 Carbon 0.4 nozzle.json"
PROCESS = "process/0.20mm Standard @BBL X1C.json"
FILAMENT = "filament/Bambu PLA Basic @BBL X1C.json"
EXTRUDERS = 4

# AMS slot -> what it prints, and the colour shown in Bambu Studio
COLOURS = {1: "#8C96A0", 2: "#D9B48F", 3: "#D62D2D", 4: "#1F6FB2"}   # crate, terrain, red, blue

# Settings changed on top of the presets. Everything else is exactly the X1C 0.4 nozzle +
# "0.20mm Standard" + Bambu PLA Basic set as Bambu Studio ships it.
OVERRIDES = {
    "brim_type": "no_brim",          # a brim would fill the 0.35 mm moat and weld the crate shut
    "enable_support": "0",
    "print_sequence": "by layer",    # the only order that works when parts stack inside each other
    "sparse_infill_density": "10%",  # the pieces are shells; they do not need more
    "curr_bed_type": "Textured PEI Plate",
}

PRINT_NOTES = ("X1C, 0.4 nozzle, as laid out: no supports, no brim, by layer, four PLA colours. "
               "Snap the lid off, pull the four clips off its floor and push them onto the walls "
               "to lock it. Lift the posts and walls out of the base plate to use them as pieces. "
               "Keep the four objects of a kit where they are: they only fit together as placed.")
NOTES = {
    "test": "ModularKit gap test. Print this first, as laid out: no supports, no brim, by layer. "
            "Then pull the parts apart and read the ladder on the lid: the fin comb has side gaps "
            "0.20 to 0.50 mm from left to right, the numbered tiles have vertical gaps of 0.2, 0.3 "
            "and 0.5 mm. Note which of those are stuck together.",
    "light": "ModularKit light: a demo kit that prints already packed in its crate. " + PRINT_NOTES,
    "dense": "ModularKit dense: a demo kit that prints already packed in its crate. " + PRINT_NOTES,
}

CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
    ' <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
    ' <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
    ' <Default Extension="png" ContentType="image/png"/>\n'
    ' <Default Extension="gcode" ContentType="text/x.gcode"/>\n'
    '</Types>'
)
RELS = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
    ' <Relationship Target="/3D/3dmodel.model" Id="rel-1" '
    'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
    '</Relationships>'
)


def _quiet(cmd, timeout, cwd=None):
    """Run Bambu Studio, keeping its output out of the terminal (it is very chatty)."""
    with open(os.devnull, "w") as devnull:
        return subprocess.run(cmd, stdout=devnull, stderr=devnull, timeout=timeout, check=False, cwd=cwd)


# ---------------------------------------------------------------- reading the plain 3MF
def read_plain(path):
    """{kit number: [(part name, vertices, triangles)]} from build_plates.py's 3MF.

    vertices are (x, y, z) floats in plate coordinates, triangles are index triples.
    """
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("3D/3dmodel.model"))
    kits = {}
    for obj in root.iter(f"{{{CORE}}}object"):
        mesh = obj.find(f"{{{CORE}}}mesh")
        if mesh is None:
            continue        # build123d also writes an empty wrapper object around every part
        m = re.fullmatch(r"K(\d+)_(.+)", obj.get("partnumber") or "")
        if not m:
            raise SystemExit(f"{path.name}: object id {obj.get('id')} is called {obj.get('partnumber')!r}; "
                             "expected K<kit>_<part>, as build_plates.py writes it")
        verts = [(float(v.get("x")), float(v.get("y")), float(v.get("z")))
                 for v in mesh.find(f"{{{CORE}}}vertices")]
        tris = [(int(t.get("v1")), int(t.get("v2")), int(t.get("v3")))
                for t in mesh.find(f"{{{CORE}}}triangles")]
        kits.setdefault(int(m.group(1)), []).append((m.group(2), verts, tris))
    if not kits:
        raise SystemExit(f"{path.name}: no meshes found")
    return kits


def mesh_volume(verts, tris):
    """Signed volume of a closed, outward-facing triangle mesh."""
    total = 0.0
    for a, b, c in tris:
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = verts[a], verts[b], verts[c]
        total += ax * (by * cz - bz * cy) + ay * (bz * cx - bx * cz) + az * (bx * cy - by * cx)
    return total / 6.0


def part_extruders(preset, names, manifest_path, single_colour):
    """Extruder per part name: build_plates' manifest when it is there, otherwise derived from
    the name through kit.KIND_EXTRUDER."""
    table = {}
    if manifest_path.exists():
        table = {n: v["extruder"] for n, v in json.loads(manifest_path.read_text())["parts"].items()}
    out = {}
    for n in names:
        if single_colour:
            out[n] = 1
        elif n in table:
            out[n] = table[n]
        else:
            kind = n.rsplit("_", 1)[0]
            out[n] = (3 if int(n.rsplit("_", 1)[1]) % 2 else 4) if kind == "gem" else KIND_EXTRUDER.get(kind, 1)
    return out


# ---------------------------------------------------------------- what Bambu Studio says about itself
def bambu_version():
    """'02.08.02.61' from `bambu-studio --help`, or None if it cannot be run."""
    try:
        out = subprocess.run([BAMBU, "--help"], capture_output=True, text=True, timeout=120).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"BambuStudio-(\d[\d.]+)", out)
    return m.group(1) if m else None


# Keys of a preset file that describe the preset rather than print with it
PRESET_BOOKKEEPING = {"name", "inherits", "from", "setting_id", "instantiation", "description", "type",
                      "include", "compatible_printers", "compatible_printers_condition",
                      "print_settings_id", "printer_settings_id", "filament_settings_id"}


def _find_preset(folder, name):
    for path in (PROFILES / folder).rglob(f"{name}.json"):
        return path
    raise SystemExit(f"preset not found: {folder}/{name}.json under {PROFILES} (point --profiles at it)")


def flatten_preset(folder, name):
    """A preset with its `inherits` chain resolved: the values Bambu Studio's GUI really uses.

    The command line does not do this: given a preset file it takes that file's own keys only,
    which for BBL presets is a handful of overrides on top of a long inheritance chain.
    """
    data = json.loads(_find_preset(folder, name).read_text())
    out = flatten_preset(folder, data["inherits"]) if data.get("inherits") else {}
    out.update({k: v for k, v in data.items() if k not in PRESET_BOOKKEEPING})
    return out


def _cfg(v):
    """Preset value -> the form Bambu Studio stores in a project (strings, mostly)."""
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float)):
        return repr(v) if isinstance(v, float) else str(v)
    return v


def _variant0(v):
    """Process and filament presets give many values twice, once per hot end variant
    ("Direct Drive Standard", "Direct Drive High Flow"). The X1C's stock hot end is the first."""
    return v[0] if isinstance(v, list) and len(v) == 2 else v


def bambu_settings(model_file, out_path):
    """Bambu Studio's own export of its full settings: the complete key set and its defaults."""
    for key in (MACHINE, PROCESS, FILAMENT):
        if not (PROFILES / key).exists():
            raise SystemExit(f"preset not found: {PROFILES / key} (point --profiles at the BBL profile folder)")
    out_path.unlink(missing_ok=True)
    _quiet([BAMBU, "--info", str(model_file), "--load-settings", f"{PROFILES / MACHINE};{PROFILES / PROCESS}",
            "--load-filaments", ";".join(str(PROFILES / FILAMENT) for _ in range(EXTRUDERS)),
            "--export-settings", str(out_path), "--outputdir", str(out_path.parent)], timeout=900)
    if not out_path.exists():
        raise SystemExit("Bambu Studio did not export its settings; run it by hand to see why:\n  "
                         f"{BAMBU} --info <file.3mf> --load-settings '{PROFILES / MACHINE};{PROFILES / PROCESS}' "
                         f"--load-filaments '{PROFILES / FILAMENT}' --export-settings settings.json")
    return json.loads(out_path.read_text())


def project_settings(base, single_colour=False):
    """The settings for the kit: Bambu's full key set, the real presets on top, then OVERRIDES.

    The machine, process and filament values come straight from the preset files with their
    chains resolved. Per-filament settings get one entry per filament, because the slicer
    rejects a project where any of them has a different number of entries than
    filament_colour (settle_settings() lets the slicer itself name any that were missed).
    The X1C has one nozzle and an AMS, so it is one extruder with several filaments
    (single_extruder_multi_material = 1, from the machine preset): nozzle_diameter and the
    other per-extruder lists keep their single entry, as in projects saved by the GUI.
    """
    s = dict(base)
    machine = flatten_preset("machine", Path(MACHINE).stem)
    process = flatten_preset("process", Path(PROCESS).stem)
    filament = flatten_preset("filament", Path(FILAMENT).stem)
    for source in (machine, process):
        for k, v in source.items():
            s[k] = [_cfg(x) for x in v] if isinstance(v, list) else _cfg(v)
    for k, v in filament.items():
        v = _variant0(v)
        s[k] = [_cfg(x) for x in v] if isinstance(v, list) else [_cfg(v)] * EXTRUDERS
    s.pop("filament_id", None)     # the preset has it as a list; Bambu Studio's project loader wants a plain string
    for k in PER_FILAMENT_KEYS:
        if k in s and isinstance(s[k], list) and len(s[k]) != EXTRUDERS:
            s[k] = (s[k] * EXTRUDERS)[:EXTRUDERS]

    s.update({k: (v if isinstance(v, list) else _cfg(v)) for k, v in OVERRIDES.items()})
    s["print_settings_id"] = Path(PROCESS).stem
    s["printer_settings_id"] = Path(MACHINE).stem
    s["filament_settings_id"] = [Path(FILAMENT).stem] * EXTRUDERS
    s["filament_type"] = ["PLA"] * EXTRUDERS
    s["filament_colour"] = [COLOURS[1]] * EXTRUDERS if single_colour \
        else [COLOURS[i] for i in range(1, EXTRUDERS + 1)]
    # The slicer matches each filament to the printer's extruder by looking for an entry where
    # filament_extruder_variant is that extruder's variant and filament_self_index is the
    # filament's number (DynamicPrintConfig::get_index_for_extruder). The machine preset carries
    # one entry, so every filament after the first would fail that lookup and fall back.
    s["filament_extruder_variant"] = [s["filament_extruder_variant"][0]] * EXTRUDERS
    return s


def write_settings(path, settings):
    """Replace just the settings member of a finished project."""
    with zipfile.ZipFile(path) as zin:
        members = {i.filename: zin.read(i.filename) for i in zin.infolist()}
    members["Metadata/project_settings.config"] = json.dumps(settings, indent=4, sort_keys=True).encode()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zout:
        for k, v in members.items():
            zout.writestr(k, v)


# Settings Bambu Studio insisted on having one entry per filament (learned from its validator)
PER_FILAMENT_KEYS = set()
COUNT_MISMATCH = re.compile(r"(\S+)'s count (\d+) not equal to filament_colour's size (\d+)")


def settle_settings(project_path, settings, work):
    """Slice once early and read the slicer's own complaints about per-filament settings.

    Returns True when Bambu Studio accepts the settings. Any setting it says has the wrong
    number of entries is given one per filament and its name is remembered for the rest of the run.
    """
    global PER_FILAMENT_KEYS
    work.parent.mkdir(parents=True, exist_ok=True)
    work.mkdir(exist_ok=True)
    for attempt in range(60):
        write_settings(project_path, settings)
        r = subprocess.run([BAMBU, str(project_path), "--slice", "0", "--debug", "3", "--outputdir", str(work)],
                           capture_output=True, text=True, timeout=12 * 3600)
        log = r.stdout + r.stderr
        res = work / "result.json"
        if res.exists() and json.loads(res.read_text()).get("return_code") == 0:
            return True
        errors = [line.split("]")[-1].strip() for line in log.splitlines() if "[error]" in line]
        if not res.exists():            # it gave up before writing a result: its own log says why
            print("  Bambu Studio could not load the settings: " + (errors[-1] if errors else f"exit {r.returncode}"))
            return False
        # the result only says "invalid"; the setting at fault is named in the slicer's own log
        m = COUNT_MISMATCH.search(log)
        if not m:
            print("  Bambu Studio rejects the settings: " + (errors[-1] if errors else json.loads(res.read_text()).get("error_string", "")))
            return False
        key, size = m.group(1), int(m.group(3))
        v = settings.get(key)
        if not isinstance(v, list):
            v = [v if v is not None else "0"]
        settings[key] = (v * (size // max(len(v), 1) + 1))[:size]
        PER_FILAMENT_KEYS.add(key)
    return False


# ---------------------------------------------------------------- writing the project
def _num(v):
    return "0" if v == 0 else f"{v:.6f}".rstrip("0").rstrip(".")


class Plate:
    """A plate read from a plain 3MF and cut into Bambu Studio objects, one per kit."""

    def __init__(self, kits, extruders):
        self.kits, self.extruders = kits, extruders
        counter = itertools.count(1)
        # (kit, part name) -> (mesh object id, vertices, triangles); part names repeat from kit to kit
        self.meshes = {(kit, name): (next(counter), verts, tris)
                       for kit, parts in kits.items() for name, verts, tris in parts}
        self.objects = []                                             # (object id, kit, [part names])
        for kit, parts in sorted(kits.items()):
            self.objects.append((next(counter), kit, [name for name, _, _ in parts]))
        self.origins = {}                                             # kit -> (x, y) of its centre on the plate
        for kit, parts in kits.items():
            xs = [v[0] for _, verts, _ in parts for v in verts]
            ys = [v[1] for _, verts, _ in parts for v in verts]
            self.origins[kit] = (round((min(xs) + max(xs)) / 2, 3), round((min(ys) + max(ys)) / 2, 3))

    def object_name(self, kit):
        return f"kit_{kit}"

    def volume(self, kit, names):
        return sum(abs(mesh_volume(self.meshes[kit, n][1], self.meshes[kit, n][2])) for n in names)

    def model_xml(self, app, title, description):
        """One mesh object per part and one object per kit that lists its parts as components.

        Part vertices are in the kit's own frame (centred on the kit); each object's place on
        the plate is its build item's transform. That is how Bambu Studio lays out its files.
        """
        resources = [
            f'<object id="{mid}" type="model"><mesh><vertices>'
            + "".join(f'<vertex x="{_num(x - self.origins[kit][0])}" y="{_num(y - self.origins[kit][1])}" z="{_num(z)}"/>'
                      for x, y, z in verts)
            + "</vertices><triangles>"
            + "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in tris)
            + "</triangles></mesh></object>"
            for kit, parts in sorted(self.kits.items()) for name, _, _ in parts
            for mid, verts, tris in [self.meshes[kit, name]]
        ]
        for oid, kit, names in self.objects:
            comps = "".join(f'<component objectid="{self.meshes[kit, n][0]}" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>'
                            for n in names)
            resources.append(f'<object id="{oid}" type="model"><components>{comps}</components></object>')
        items = [
            f'<item objectid="{oid}" transform="1 0 0 -0 1 0 0 0 1 {self.origins[kit][0]:.4f} {self.origins[kit][1]:.4f} 0" '
            f'printable="1"/>'
            for oid, kit, _ in self.objects
        ]
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<model unit="millimeter" xml:lang="en-US" xmlns="{CORE}" xmlns:BambuStudio="{BAMBU_NS}">\n'
            f' <metadata name="Application">{app}</metadata>\n'
            ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n'
            ' <metadata name="Copyright"></metadata>\n'
            f' <metadata name="CreationDate">{date.today().isoformat()}</metadata>\n'
            f' <metadata name="Description">{description}</metadata>\n'
            f' <metadata name="Designer">{DESIGNER}</metadata>\n'
            ' <metadata name="License">AGPL-3.0</metadata>\n'
            + f' <metadata name="ModificationDate">{date.today().isoformat()}</metadata>\n'
            + ' <metadata name="Origin"></metadata>\n'
            + f' <metadata name="Title">{title}</metadata>\n'
            + ' <resources>\n  ' + "\n  ".join(resources) + "\n"
            + ' </resources>\n <build>\n  ' + "\n  ".join(items) + "\n </build>\n</model>\n"
        )

    def model_settings_xml(self, plate_name):
        """Names and extruders the way Bambu Studio stores them: one <object> per kit with
        one <part> per component (part id = component's object id), each with its extruder."""
        out = ['<?xml version="1.0" encoding="UTF-8"?>\n<config>\n']
        for oid, kit, names in self.objects:
            out.append(f'  <object id="{oid}">\n'
                       f'    <metadata key="name" value="{self.object_name(kit)}"/>\n'
                       '    <metadata key="extruder" value="1"/>\n'
                       f'    <metadata face_count="{sum(len(self.meshes[kit, n][2]) for n in names)}"/>\n')
            for name in names:
                mid, _, tris = self.meshes[kit, name]
                out.append(f'    <part id="{mid}" subtype="normal_part">\n'
                           f'      <metadata key="name" value="{name}"/>\n'
                           '      <metadata key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>\n'
                           '      <metadata key="source_file" value="ModularKit"/>\n'
                           '      <metadata key="source_object_id" value="0"/>\n'
                           '      <metadata key="source_volume_id" value="0"/>\n'
                           '      <metadata key="source_offset_x" value="0.000000"/>\n'
                           '      <metadata key="source_offset_y" value="0.000000"/>\n'
                           '      <metadata key="source_offset_z" value="0.000000"/>\n'
                           f'      <metadata key="extruder" value="{self.extruders[name]}"/>\n'
                           f'      <mesh_stat face_count="{len(tris)}" edges_fixed="0" degenerate_facets="0" '
                           'facets_removed="0" facets_reversed="0" backwards_edges="0"/>\n'
                           '    </part>\n')
            out.append('  </object>\n')
        out.append('  <plate>\n    <metadata key="plater_id" value="1"/>\n'
                   f'    <metadata key="plater_name" value="{plate_name}"/>\n'
                   '    <metadata key="locked" value="false"/>\n'
                   '    <metadata key="filament_map_mode" value="Auto For Flush"/>\n'
                   f'    <metadata key="filament_maps" value="{"1," * (len(self.objects) - 1)}1"/>\n'
                   '    <metadata key="filament_volume_maps" value="0"/>\n')
        for i, (oid, _, _) in enumerate(self.objects):
            out.append('    <model_instance>\n'
                       f'      <metadata key="object_id" value="{oid}"/>\n'
                       '      <metadata key="instance_id" value="0"/>\n'
                       f'      <metadata key="identify_id" value="{1000 + 40 * i}"/>\n'
                       '    </model_instance>\n')
        out.append('  </plate>\n</config>\n')
        return "".join(out)


def write_project(out_path, model, model_settings, settings, version):
    """Assemble the 3MF package the way Bambu Studio saves one (without its thumbnails)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("_rels/.rels", RELS)
        z.writestr("3D/3dmodel.model", model)
        z.writestr("Metadata/model_settings.config", model_settings)
        z.writestr("Metadata/project_settings.config", json.dumps(settings, indent=4, sort_keys=True))
        z.writestr("Metadata/slice_info.config",
                   '<?xml version="1.0" encoding="UTF-8"?>\n<config>\n  <header>\n'
                   '    <header_item key="X-BBL-Client-Type" value="slicer"/>\n'
                   f'    <header_item key="X-BBL-Client-Version" value="{version}"/>\n'
                   '  </header>\n</config>\n')
        z.writestr("Metadata/filament_sequence.json",
                   json.dumps({"plate_1": {"nozzle_sequence": [], "optimal_assignment": [], "sequence": []}}))


def plate_from(plain, single_colour=False):
    """Read a plain plate 3MF and work out the extruder of every part on it."""
    m = re.fullmatch(r"([a-z]+)_x(\d+)\.3mf", plain.name)
    if not m:
        raise SystemExit(f"{plain.name}: expected <preset>_x<count>.3mf, as build_plates.py writes it")
    preset, count = m.group(1), int(m.group(2))
    kits = read_plain(plain)
    extruders = part_extruders(preset, [n for parts in kits.values() for n, _, _ in parts],
                               plain.with_name(f"{preset}_manifest.json"), single_colour)
    if max(extruders.values()) > EXTRUDERS:
        raise SystemExit(f"{plain.name}: a part asks for extruder {max(extruders.values())}")
    return Plate(kits, extruders), preset, count


def convert(plain, out_path, settings, version, single_colour=False):
    """Write the Bambu Studio project for one plain plate 3MF. Returns what went into it."""
    plate, preset, count = plate_from(plain, single_colour)
    title = f"ModularKit {preset}, {count} per plate"
    write_project(out_path, plate.model_xml(f"BambuStudio-{version}", title, NOTES.get(preset, PRINT_NOTES)),
                  plate.model_settings_xml(title), settings, version)
    return {"file": out_path, "preset": preset, "count": count, "kits": len(plate.kits),
            # per object, in build order: (parts, volume, extruders used)
            "objects": [(len(names), plate.volume(kit, names), sorted({plate.extruders[n] for n in names}))
                        for _, kit, names in plate.objects],
            # object name -> [(part name, extruder)], what Bambu Studio should write back
            "object_parts": {plate.object_name(kit): [(n, str(plate.extruders[n])) for n in names]
                             for _, kit, names in plate.objects}}


def probe_project(path, settings, version):
    """A one-cube project with the same settings, to have Bambu Studio judge the settings fast."""
    from build123d import Align, Box, Mesher, Pos
    plain = path.with_name("probe_x1.3mf")
    mesher = Mesher()
    mesher.add_shape(Pos(120, 120, 0) * Box(10, 10, 10, align=(Align.MIN, Align.MIN, Align.MIN)),
                     linear_deflection=0.1, angular_deflection=0.3, part_number="K1_probe")
    mesher.write(str(plain))
    return convert(plain, path, settings, version)["file"]


# ---------------------------------------------------------------- exercising it with Bambu Studio
def parse_info(text):
    """Objects as `bambu-studio --info` reports them, one block per object."""
    objs, cur = [], None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            cur = {}
            objs.append(cur)
        elif cur is not None and " = " in line:
            k, v = line.split(" = ", 1)
            cur[k] = v
    return objs


def check_with_bambu(path, expect):
    """Load the project with Bambu Studio's importer and compare it with what went in."""
    r = subprocess.run([BAMBU, "--info", str(path)], capture_output=True, text=True, timeout=3600)
    objs = parse_info(r.stdout)
    problems = []
    if len(objs) != len(expect["objects"]):
        problems.append(f"Bambu Studio sees {len(objs)} object(s), expected {len(expect['objects'])}")
    for i, o in enumerate(objs):
        parts, volume = expect["objects"][i][:2] if i < len(expect["objects"]) else (None, None)
        n_parts = o.get("number_of_parts", "").strip()
        if parts is not None and n_parts != str(parts):
            problems.append(f"object {i + 1}: {n_parts or '?'} parts, expected {parts}")
        if o.get("manifold") != "yes":
            problems.append(f"object {i + 1}: not manifold")
        got = float(o.get("volume", "0"))
        if volume and abs(got - volume) > 0.002 * volume:
            problems.append(f"object {i + 1}: volume {got:.0f} mm^3, the model has {volume:.0f}")
    return problems, objs


def roundtrip_with_bambu(path, expect):
    """Have Bambu Studio export the project again and compare what it writes with what went in.

    Its exporter needs no display (it only skips the thumbnails) and writes every part with its
    extruder, so a match proves the importer gave each part the filament meant for it.
    Returns (problems, {object name: [(part name, extruder)]}).
    """
    with tempfile.TemporaryDirectory(prefix="modularkit_roundtrip_") as tmp:
        out = Path(tmp) / "again.3mf"
        _quiet([BAMBU, str(path.resolve()), "--export-3mf", str(out)], timeout=3600, cwd=tmp)
        if not out.exists():
            return ["Bambu Studio could not export the project again"], {}
        with zipfile.ZipFile(out) as z:
            ms = ET.fromstring(z.read("Metadata/model_settings.config"))
    written = {}
    for obj in ms.iter("object"):
        name = obj.find("./metadata[@key='name']")
        written[name.get("value") if name is not None else ""] = [
            (p.find("./metadata[@key='name']").get("value"), p.find("./metadata[@key='extruder']").get("value"))
            for p in obj.findall("part")]
    problems = []
    if sorted(written) != sorted(expect):
        problems.append(f"Bambu Studio writes back objects {sorted(written)}, expected {sorted(expect)}")
    for name, parts in expect.items():
        back = written.get(name) or []
        got = dict(back)
        moved = [f"{n} went in on {e} and came out {got[n] if n in got else 'missing'}"
                 for n, e in parts if n not in got or got[n] != e]
        if moved or len(back) != len(parts):
            problems.append(f"{name}: {len(back)} parts written back, expected {len(parts)}; {moved[:6]}")
    return problems, written



def slice_with_bambu(path, out_dir, density_g_cm3=1.24):
    """Slice the plate with nothing but the settings inside the file. Returns a summary."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.iterdir():
        old.unlink()
    _quiet([BAMBU, str(path), "--slice", "0", "--outputdir", str(out_dir)], timeout=12 * 3600)
    if not (out_dir / "result.json").exists():
        return {"error": f"Bambu Studio sliced nothing for {path.name}; run it by hand to see why"}
    res = json.loads((out_dir / "result.json").read_text())
    summary = {"return_code": res.get("return_code"), "error_string": res.get("error_string"), "plates": []}
    for plate in res.get("sliced_plates", []):
        e = {"id": plate.get("id"), "filament_changes": plate.get("filament_change_times"),
             "predicted_s": plate.get("total_predication"), "feature_times_s": plate.get("feature_type_times"),
             "objects": plate.get("objects"), "warning": plate.get("warning_message")}
        gcode = out_dir / f"plate_{e['id']}.gcode"
        if gcode.exists():
            e["gcode"] = str(gcode)
            e.update(gcode_summary(gcode.read_text(errors="replace"), density_g_cm3))
        summary["plates"].append(e)
    return summary


HEADER_STATS = (
    ("time", r"; model printing time: (.+?);"),
    ("layers", r"; total layer number: (\d+)"),
    ("filament_mm", r"; total filament length \[mm\] : ([\d.]+)"),
    ("filament_g", r"; total filament weight \[g\] : ([\d.]+)"),
)
# older versions wrote these at the end of the file
TRAILER_STATS = (
    ("time", r"; estimated printing time \(normal mode\) = (.+)"),
    ("layers", r"; total layer number = (\d+)"),
    ("filament_mm", r"; filament used \[mm\] = ([\d.]+)"),
    ("filament_g", r"; total filament used \[g\] = ([\d.]+)"),
)
# settings worth reading back out of the G-code, as proof of what the slicer really used
READ_BACK = ("line_width", "layer_height", "wall_loops", "sparse_infill_density", "sparse_infill_pattern",
             "top_shell_layers", "bottom_shell_layers", "brim_type", "enable_support", "print_sequence",
             "fan_min_speed", "nozzle_temperature", "curr_bed_type", "printable_area", "printable_height",
             "filament_type", "filament_colour", "nozzle_diameter", "skirt_loops", "enable_prime_tower")


def gcode_summary(text, density_g_cm3=1.24):
    """What the slicer says it will do: time, layers, filament, tool changes, key settings."""
    out = {}
    for key, pat in HEADER_STATS + TRAILER_STATS:
        m = re.search(pat, text)
        if m:
            out[key] = m.group(1).strip()
    if out.get("filament_mm"):
        mm = float(out["filament_mm"])
        out["filament_g"] = out.get("filament_g") if float(out.get("filament_g", "0")) > 0.01 \
            else f"{mm * 2.405 * density_g_cm3 / 1000:.1f}"     # 1.75 mm filament: 2.405 mm^2
        out["filament_m"] = f"{mm / 1000:.1f}"
    out["tool_changes"] = len(re.findall(r"^T[1-9]\d*$", text, re.M))
    out["settings"] = {}
    for line in text.splitlines():
        m = re.match(r"; (\w+) = ?(.*)$", line)
        if m and m.group(1) in READ_BACK:
            out["settings"][m.group(1)] = m.group(2).strip()
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("plain", nargs="+", type=Path, help="plain plate 3MFs from build_plates.py")
    ap.add_argument("--out", default=str(HERE / "print"), help="where the project 3MFs go")
    ap.add_argument("--single-colour", action="store_true", help="every part on extruder 1")
    ap.add_argument("--check", action="store_true",
                    help="load each result with Bambu Studio, compare it, and have it export the project again")
    ap.add_argument("--slice", action="store_true", help="slice each result headless; report time and filament")
    ap.add_argument("--bambu", default=BAMBU, help="path to bambu-studio")
    ap.add_argument("--profiles", default=str(PROFILES), help="Bambu Studio's BBL profile folder")
    a = ap.parse_args()
    globals()["BAMBU"], globals()["PROFILES"] = a.bambu, Path(a.profiles)
    for plain in a.plain:
        if not plain.exists():
            raise SystemExit(f"no such file: {plain}")

    version = bambu_version()
    if version is None:
        raise SystemExit(f"cannot run {BAMBU}; its command line is needed for the settings and the version string")
    with tempfile.TemporaryDirectory(prefix="modularkit_") as tmp:
        tmp = Path(tmp)
        base = bambu_settings(a.plain[0], tmp / "settings.json")
        settings = project_settings(base, single_colour=a.single_colour)
        print(f"Bambu Studio {version}: {len(base)} settings, with the X1C 0.4 nozzle, "
              f"'{Path(PROCESS).stem}' and {EXTRUDERS} x '{Path(FILAMENT).stem}' presets laid over them "
              f"(inheritance followed), then {len(OVERRIDES)} overridden")
        t0 = time.time()
        if not settle_settings(probe_project(tmp / "probe_bambu.3mf", settings, version), settings,
                               Path(a.out) / "slice" / "_settings_check"):
            raise SystemExit("Bambu Studio does not accept the project settings; see the message above")
        if PER_FILAMENT_KEYS:
            print(f"  the slicer asked for one entry per filament on {len(PER_FILAMENT_KEYS)} more settings")
        print(f"  it slices a probe project with these settings  ({time.time() - t0:.0f} s)")

    failed = False
    for plain in a.plain:
        t0 = time.time()
        out = Path(a.out) / f"ModularKit_{plain.stem}_bambu.3mf"
        print(f"\n=== {plain.name} -> {out.name} ===")
        expect = convert(plain, out, settings, version, single_colour=a.single_colour)
        parts, _, extruders = expect["objects"][0]
        print(f"  {expect['kits']} object(s) of {parts} parts each, extruders {extruders}, "
              f"{out.stat().st_size / 1e6:.1f} MB  ({time.time() - t0:.0f} s)")
        if a.check:
            problems, objs = check_with_bambu(out, expect)
            for i, o in enumerate(objs[:1], 1):
                print(f"  Bambu Studio loads object {i}: {o.get('number_of_parts', '?').strip()} parts, "
                      f"manifold {o.get('manifold')}, volume {float(o.get('volume', '0')):.0f} mm^3")
            for pr in problems:
                print(f"  !! {pr}")
            failed |= bool(problems)
            rt, written = roundtrip_with_bambu(out, expect["object_parts"])
            if rt:
                for pr in rt:
                    print(f"  !! {pr}")
                failed = True
            else:
                used = Counter(e for parts in written.values() for _, e in parts)
                print("  Bambu Studio exports it again with every part's extruder kept: "
                      + ", ".join(f"extruder {e}: {used[e]} parts" for e in sorted(used)))
        if a.slice:
            work = Path(a.out) / "slice" / out.stem
            s = slice_with_bambu(out, work, density_g_cm3=float(settings.get("filament_density", ["1.24"])[0] or 1.24))
            if "error" in s or s.get("return_code") != 0:
                print(f"  !! slice failed: {s.get('error') or s.get('error_string')}")
                failed = True
            else:
                (work / "summary.json").write_text(json.dumps(s, indent=1))
                for e in s["plates"]:
                    print(f"  sliced: {e.get('time')}, {e.get('filament_g')} g ({e.get('filament_m')} m), "
                          f"{e.get('layers')} layers, {e.get('tool_changes')} tool changes")
                    if e.get("warning"):
                        print(f"  slicer warning (expected for parts that print in place): {e['warning']}")
                    print("  settings the slicer used: " + "; ".join(f"{k}={v}" for k, v in e.get("settings", {}).items()))
                    print(f"  G-code and summary in {work}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
