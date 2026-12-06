"""Scratch check: the wall-first step, the parks and the checks on the raw scratch slice of teeth_collars."""
import os
import sys

sys.path.insert(0, "D:/Source/Edwin")
import toolchanger  # noqa: E402

D = os.path.dirname(os.path.abspath(__file__)) + "/teeth"
raw = open(D + "/raw_marked.gcode", encoding="utf-8").read()
print("raw: layers off the wall", toolchanger.prime_wall_first(raw))
try:
    fixed = toolchanger.wall_first(raw)
except ValueError as e:
    print("ValueError:", e)
    sys.exit(0)
open(D + "/wall_first.gcode", "w", encoding="utf-8", newline="\n").write(fixed)
print("wall_first: layers off the wall", toolchanger.prime_wall_first(fixed))
print("filament raw  ", toolchanger._filament(raw)[:2], toolchanger._filament(raw)[2][:3], toolchanger._filament(raw)[3])
print("filament fixed", toolchanger._filament(fixed)[:2], toolchanger._filament(fixed)[2][:3],
      toolchanger._filament(fixed)[3])
print("lines", len(raw.splitlines()), "->", len(fixed.splitlines()),
      "edwin lines:", sum("; edwin:" in ln for ln in fixed.splitlines()))
parked = toolchanger.frame_parks(fixed)
print("parks", toolchanger.frame_park_count(parked), "signals", toolchanger.frame_signal_count(parked),
      "own retracts", parked.count("timelapse: retract before the trip"))
print("parked: layers off the wall", toolchanger.prime_wall_first(parked))
final = parked
problems, summary = toolchanger.check(final, 2)
open(D + "/teeth_collars.T2.gcode", "w", encoding="utf-8", newline="\n").write(final)
print("check problems:", problems)
print({k: summary[k] for k in ("frame_parks", "frame_park_at", "prime_wall_not_first", "prime_wall_layers",
                               "extruding_moves", "mesh")})
