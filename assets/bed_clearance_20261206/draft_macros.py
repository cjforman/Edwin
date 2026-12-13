"""Scratch: write the draft macros (a clearance above the part, not a height above the plate) from the live ones.

  python draft_macros.py LIVE_DIR DRAFT_DIR DIFF_FILE

Nothing is sent to the printer. Each draft is the live file with one block replaced; a block that is not found
exactly once stops the script.
"""
import difflib
import os
import sys

live, draft, diff_path = sys.argv[1:4]
os.makedirs(draft, exist_ok=True)

OLD_GUARD = """; Only when the bed is closer than SafeZ: a tall part would be hit if the bed rose into it
; (2026-10-30: a 179 mm print was crushed at the end-of-print park).
if move.axes[2].machinePosition < global.SafeZ
  G53 G1 Z{global.SafeZ} F1200 ; this is picked to be larger than all tool clearances
"""

TFREE = """; 2026-12-06: the bed goes down by a clearance from where it is, not to a height above the plate.
; The nozzle is at the top of the part when this runs, so "from where it is" is "above the part".
;   global.toolClear mm (10 if the Duet has no such global), and as much more as the next tool
;   reaches lower than this one (the tools' Z offsets). With no tool to follow (T-1) it makes room
;   for the longest tool, and then goes on to SafeZ as before if the bed is still closer than that.
; The bed is never moved towards the nozzle (2026-10-30: a 179 mm print was crushed at the park).
var clear = exists(global.toolClear) ? global.toolClear : 10
var reach = max(-tools[0].offsets[2], -tools[1].offsets[2], -tools[2].offsets[2], -tools[3].offsets[2])
if state.nextTool >= 0
  set var.reach = -tools[state.nextTool].offsets[2]
G91
G1 Z{var.clear + max(var.reach + tools[%(n)d].offsets[2], 0)} F1200
G90
M400
if state.nextTool < 0
  if move.axes[2].machinePosition < global.SafeZ
    G53 G1 Z{global.SafeZ} F1200 ; no tool follows: room to reach the part, as before
; tell tpre1.g or tpre2.g, when one of them follows, that the bed is already clear of the part
if !exists(global.bedCleared)
  global bedCleared = false
set global.bedCleared = state.nextTool == 1 || state.nextTool == 2
"""

TPRE = """; 2026-12-06: after a drop-off (tfree1.g, tfree2.g) the bed is already clear of the part for this
; tool and is left where it is. Picked up from an empty carriage, or after the camera, nothing says
; where the top of the part is, so the old rule holds: to SafeZ when the bed is closer than that,
; and never towards the nozzle (2026-10-30: a 179 mm print was crushed at the end-of-print park).
if !exists(global.bedCleared)
  global bedCleared = false
if global.bedCleared
  set global.bedCleared = false
elif move.axes[2].machinePosition < global.SafeZ
  G53 G1 Z{global.SafeZ} F1200 ; this is picked to be larger than all tool clearances
"""

OLD_HOME_Y_CALL = """;Home Y with the tool still on the head (2026-11-07): a stall on the approach leaves the head
;short of the dock and the tool comes away on the coupler; the home re-finds Y first
G28 Y
"""

HOME_Y_INLINE = """;Home Y with the tool still on the head (2026-11-07): a stall on the approach leaves the head
;short of the dock and the tool comes away on the coupler; the home re-finds Y first
; 2026-12-06: homed here with homey.g's own four moves, not with G28 Y: homey.g first takes the bed
; to SafeZ, which undoes the clearance above
G91
G53 G1 H1 Y-400 F4000 ; fast seek towards the front until the endstop triggers
G53 G1 Y5 F4000 ; move away from the endstop
G53 G1 H1 Y-400 F300 ; slow re-seek
G53 G1 Y2 F300 ; release
G90
"""

HOME_GUARD = """; 2026-12-06: only when the bed is closer than SafeZ. A bed further away than that has a tall part
; on it, and this move would raise the part into the nozzle (tfree0.g and tfree2.g home Y with
; G28 Y at every drop-off). Just switched on, the Duet takes Z for 0 and the bed goes down as before.
if move.axes[2].machinePosition < global.SafeZ
  G53 G1 H2 Z{global.SafeZ} F1200
"""

HOME_OLD = {"homey.g": "G53 G1 H2 Z{global.SafeZ} F1200 ; h2 overide unhomed condition \n",
            "homex.g": "G53 G1 H2 Z{global.SafeZ} F1200 ; h2 overides unhomed condition \n",
            "homec.g": "G53 G1 H2 Z{global.SafeZ} F1200\n"}


def swap(text, old, new, name):
    if text.count(old) != 1:
        raise SystemExit(f"{name}: the block to replace is there {text.count(old)} times, not once:\n{old}")
    return text.replace(old, new)


jobs = {}
for n in (1, 2):
    jobs[f"tfree{n}.g"] = [(OLD_GUARD, TFREE % {"n": n})]
    jobs[f"tpre{n}.g"] = [(OLD_GUARD, TPRE)]
jobs["tfree2.g"].append((OLD_HOME_Y_CALL, HOME_Y_INLINE))
for name, old in HOME_OLD.items():
    jobs[name] = [(old, HOME_GUARD)]

diffs = []
for name, swaps in sorted(jobs.items()):
    with open(os.path.join(live, name), encoding="utf-8", newline="") as f:
        was = f.read()
    if "\r" in was:
        raise SystemExit(f"{name}: has CR line ends; the blocks here are written with LF")
    now = was
    for old, new in swaps:
        now = swap(now, old, new, name)
    with open(os.path.join(draft, name), "w", encoding="utf-8", newline="") as f:
        f.write(now)
    longest = max(len(ln) for ln in now.splitlines())
    print(f"{name}: {len(was.splitlines())} -> {len(now.splitlines())} lines, longest line {longest} characters")
    diffs += difflib.unified_diff(was.splitlines(keepends=True), now.splitlines(keepends=True),
                                  f"live_20261206/{name}", f"clearance_20261206/{name}", n=2)
with open(diff_path, "w", encoding="utf-8", newline="") as f:
    f.writelines(diffs)
print("diff:", diff_path, len(diffs), "lines")
