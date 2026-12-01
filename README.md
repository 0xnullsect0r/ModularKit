# ModularKit

A demo kit that prints already packed in its own box, on a Bambu Lab X1C.

Students use the pieces as stand-ins for people, cars and terrain. One print gives a closed
crate: four wall panels and four corner posts standing on the bed, a base plate between them,
the pieces stacked inside with print-in-place gaps, and the lid printed on top as an open tray.
Flip the lid onto the box and push on four clips. The box itself comes apart into pieces: the
lid is a tray, the panels are walls with windows, the posts are pillars.

![closed crate](docs/closed.png)

Every piece is an extruded 2D profile, so nothing overhangs and everything stacks flat.

| preset | printed parts | pieces | closed size | one kit, sliced |
|---|---|---|---|---|
| dense | 77 | 63 | 101.7 x 101.7 x 116.8 mm | 8h 46m, 349 g |
| light | 65 | 51 | 101.7 x 101.7 x 90.4 mm | 7h 0m, 276 g |
| test | 27 | 7 + gap ladder | 71.3 x 71.3 x 56.0 mm | 2h 32m, 99 g |

Pieces (dense / light): block 60 x 30 x 30 mm (3 / 2), wedge (2 / 2), bridge with arch plug
(1 / 1), D-log 60 mm long (4 / 2), person token 22 x 45 x 10 (20 / 15), car token 34 x 14 x 10
(10 / 7), house (4 / 3), tree (2 / 2), gem 10 x 8 x 4.4 (10 / 10), platform tile 60 x 27.5 mm
(1 / 1) and four small cap tiles. The other 14 printed parts are the crate: 4 panels, 4 posts,
base, lid, 4 clips.

![take apart](docs/exploded.png)

![section through a silo](docs/section.png)

## Print it

The project 3MFs are in `models/print/`. Each kit is one object with named parts. The times
and weights are one-colour slices.

| file | kits | sliced | prime tower |
|---|---|---|---|
| `ModularKit_test_x1_bambu.3mf` | 1 | 2h 32m, 99 g | fits |
| `ModularKit_test_x2_bambu.3mf` | 2 | 5h 5m, 199 g | fits |
| `ModularKit_test_x4_bambu.3mf` | 4 | 10h 9m, 397 g | fits |
| `ModularKit_light_x1_bambu.3mf` | 1 | 7h 0m, 276 g | fits |
| `ModularKit_light_x2_bambu.3mf` | 2 | 13h 59m, 553 g | fits |
| `ModularKit_light_x3_bambu.3mf` | 3 | 21h 1m, 829 g | fits |
| `ModularKit_light_x4_bambu.3mf` | 4 | 27h 57m, 1.11 kg | no room: one colour |
| `ModularKit_dense_x1_bambu.3mf` | 1 | 8h 46m, 349 g | fits |
| `ModularKit_dense_x2_bambu.3mf` | 2 | 17h 32m, 698 g | fits |
| `ModularKit_dense_x3_bambu.3mf` | 3 | 26h 20m, 1.05 kg | fits |
| `ModularKit_dense_x4_bambu.3mf` | 4 | 35h 9m, 1.40 kg | no room: one colour |

Printing in colour needs the prime tower, 35 mm square at the stock preset. Four full kits
leave a 21 mm square on the bed, so take three per plate for colour: three kits leave the
back-right quadrant free.

![three per plate](docs/plate_x3.png)

1. Print `ModularKit_test_x1_bambu.3mf` first. It calibrates the two gaps on your printer and
   shows every joint in under three hours.
2. Open a project in Bambu Studio. It is set up for the X1C with the 0.4 nozzle, the stock
   `0.20mm Standard` process and Bambu PLA Basic. When it asks, keep the settings in the file.
   They are the stock presets with five changes: no supports, no brim, by layer, 10% infill,
   Textured PEI plate.
3. For colour, load the AMS as slot 1 grey (crate), 2 tan (terrain), 3 red (people), 4 blue
   (cars). Gems alternate between red and blue. The object list shows every part with its
   filament.
4. Slice. Bambu Studio warns "object kit_N has floating regions". That is expected: the
   stacked pieces and the lid print over air. Do not enable supports.
5. Leave the objects where they are. Do not auto-orient or arrange them.
6. Print, let the plate cool, and take each kit off as one block.

At 15 USD per kg of PLA, the filament for one dense kit costs about 5 USD.

## Open it

- Lift the lid tray off and turn it over: that is the lid.
- Pick the four clips off the tray floor.
- Lift the four corner posts straight up, then slide the four panels out sideways.
- Lift the base plate.
- Pull the stacks of pieces apart. Twist anything that resists instead of pulling.
- To close: drop the lid on so its lip goes inside the walls, then push a clip onto each wall.

The corner posts run 2.8 mm past the rim and stand 0.8 mm proud of the closed lid, through
notches in the lid's corners. Bambu Studio refuses to slice a project with an empty layer, and
the tallest stack leaves one above the rim. The posts fill it. Trim them if you want a flush lid.

## Fit

Side faces print 0.35 mm apart and layers 0.4 mm apart (two layers). If pieces weld together,
raise the gaps. If the box feels loose, lower them. The test kit's ladder shows which gaps
your printer holds: the comb on the tray floor has side gaps from 0.20 to 0.50 mm, and the
numbered tiles have vertical gaps of 0.2, 0.3 and 0.5 mm.

![test kit](docs/test_kit.png)

Rebuild with the gaps you choose:

```
python models/build_plates.py light dense --counts 1,3 --gap-xy 0.4 --gap-z 0.4
python models/make_bambu_3mf.py models/out/plates/light_x1.3mf models/out/plates/light_x3.3mf models/out/plates/dense_x1.3mf models/out/plates/dense_x3.3mf --check --slice
```

`--single-colour` puts every part on slot 1.

## Regenerate everything

Needs Python with build123d, and Bambu Studio (`bambu-studio` on the path) for the checks.

```
python models/verify_kit.py --extremes                  # print-in-place checks and renders
python models/build_plates.py test --counts 1,2,4
python models/build_plates.py light dense               # 1, 2, 3 and 4 per plate
python models/make_bambu_3mf.py models/out/plates/*_x?.3mf --check --slice
```

Per-part STEP, STL and 3MF of each unique part, with a printability report:
`python ~/.zcode/skills/3d-model/scripts/build.py models/catalog.py -o models/out/catalog --bed 256x256x256`.

| file | what it is |
|---|---|
| `models/kit.py` | the model: parameters, pieces, crate, layouts, presets |
| `models/verify_kit.py` | print-in-place checks and renders |
| `models/build_plates.py` | 1, 2, 3 or 4 kits on the X1C bed, as plain 3MF |
| `models/make_bambu_3mf.py` | plain 3MF to Bambu Studio project, `--check`, `--slice` |
| `models/catalog.py` | one of each part, for the 3d-model skill's `build.py` |
| `models/print/` | the project 3MFs |
| `models/print/slice/` | one-colour G-code from the checks, if you want to send a plate straight to the printer (not kept in git) |
| `models/out/` | scratch: plain plate 3MFs, renders, logs (not kept in git) |

To change what a kit holds, edit `PRESETS` in `models/kit.py`. Sizes and gaps are in `Params`.

## What is and is not verified

Checked with Bambu Studio 02.08.02.61:

- `verify_kit.py`: every part is one solid and starts and ends on a layer boundary, no two
  parts touch, each part has material 0.4 mm under its first layer and no unsupported point
  further than 4 mm from it (the lid and the platform tile have stated exceptions), no layer
  is empty, the lid sits on the rim and the clips seat. It passes for all three presets at
  side gaps of 0.25, 0.35 and 0.45 mm.
- Each project loads in Bambu Studio as manifold objects whose volume matches the model.
- Bambu Studio exports each project again with every part's name and filament unchanged.
- Each project slices with only the settings inside it. The table comes from those slices.

Not verified:

- A four-colour slice. Bambu Studio's command line slices with one filament whatever the file
  says, so the purge, the prime tower position and the real time in colour are unmeasured.
  Colour printing will take longer and use more filament than the table.
- Any of it in plastic. Nothing has been printed. Whether the pieces separate cleanly, the lid
  fits and the clips hold is what the test kit is for.
- The lid's first layer. It is a sheet laid over the open crate: about 30% of it has material
  0.4 mm underneath (the rim, the cap tiles and the platform), the rest bridges up to 33 mm in
  air. The platform tile was added to halve that span. If the lid still sags or tears on your
  printer, print it on its own instead: the catalog command below writes `lid.stl`, which
  prints in the same orientation with no supports.

One thing to know when you read G-code: the stock X1C preset carries `extruder_offset` `0x2`,
which moves every print 2 mm toward the front of the bed. Every plate here keeps at least
10 mm to each edge, so it does not matter.

## License

AGPL-3.0, see `LICENSE`.
