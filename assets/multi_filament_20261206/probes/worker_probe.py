"""Scratch: slice a two-tool box model with Edwin's new prusa functions."""
import os
import sys

sys.path.insert(0, "D:/Source/Edwin")
import prusa  # noqa

HERE = os.path.dirname(os.path.abspath(__file__))
P = "D:/Source/Edwin/profiles"


def box(lo, hi):
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    f = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
         (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return v, [list(t) for t in f]


def tower(name, ext, x0, x1, y, w, h, foot=3.0, fh=0.75):
    v1, f1 = box((x0, y - w / 2, 0), (x1, y + w / 2, h))
    v2, f2 = box((x0 - foot, y - w / 2 - foot, 0), (x1 + foot, y + w / 2 + foot, min(fh, h)))
    return (name, [(name, ext, v1, f1), (name + "_foot", ext, v2, f2)])


stem = sys.argv[1]
base = "--base" in sys.argv
H = 1.75
objs = [tower("tower_pla", 3, 95, 110, 140, 1.67, H), tower("tower_tpu", 2, 95, 110, 155, 2.49, H)]
if base:
    name, vols_ = tower("tower_tpu", 3, 95, 110, 155, 2.49, 0.75)
    v, f = box((95, 155 - 1.245, 0.75), (110, 155 + 1.245, H))
    objs[1] = (name, vols_ + [("tower_tpu_upper", 2, v, f)])
pla = box((130, 90, 0), (150, 110, H))
tpu = box((150, 90, 0.75 if base else 0), (170, 110, H))
vols = [("pla", 3, *pla), ("tpu", 2, *tpu)]
if base:
    vols.append(("slab", 3, *box((150, 90, 0), (170, 110, 0.75))))
objs.append(("coupon", vols))
mf = os.path.join(HERE, stem + ".3mf")
prusa.write_project(mf, objs)
ini = prusa.write_ini(os.path.join(HERE, stem + ".ini"),
                      prusa.multi_profile({1: {"standby": 150}, 2: {"standby": 150}}, 55,
                                          {1: f"{P}/filament_tpu.ini", 2: f"{P}/filament.ini"}))
out = os.path.join(HERE, stem + ".gcode")
prusa.slice_model(mf, out, loads=[f"{P}/printer.ini", f"{P}/print.ini", f"{P}/filament.ini", ini],
                  flags=("dont-arrange",))
print(out)
