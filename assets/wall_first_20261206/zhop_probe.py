"""Scratch probe: what Edwin does today with a Z-hop profile (retract_lift), on a small walled tube. No printer."""
import os
import shutil
import sys

sys.path.insert(0, "D:/Source/Edwin")
import agent  # noqa: E402
import toolchanger  # noqa: E402

S = os.path.dirname(os.path.abspath(__file__))
job = os.path.join(S, "zhop")
shutil.rmtree(job, ignore_errors=True)
os.makedirs(job)
shutil.copy(os.path.join(S, "objwall", "tube.stl"), os.path.join(job, "tube.stl"))

# keep what the slicer wrote, before Edwin touches it
raw = {}
real = toolchanger.wall_first


def spy(text):
    raw["text"] = text
    return real(text)


toolchanger.wall_first = spy
for lift in (0.0, 0.4):
    print(f"==== retract_lift {lift}")
    try:
        out = agent.slice_model(os.path.join(job, "tube.stl"), [], 2, job=job, overrides={"retract_lift": lift})
    except SystemExit as e:
        print("REFUSED:", e)
        out = None
    text = raw["text"]
    lines = text.splitlines()
    lc = [i for i, ln in enumerate(lines) if ln.startswith(";LAYER_CHANGE")] + [len(lines)]
    per_layer = []
    for a, b in zip(lc, lc[1:]):
        per_layer.append(sum(1 for ln in lines[a:b] if ln.startswith("G1 Z")))
    print("layers", len(lc) - 1, "Z moves per layer (as sliced):", per_layer)
    print("as sliced, layers whose first plastic is off the wall:", toolchanger.prime_wall_first(text))
    if out:
        final = open(out, encoding="utf-8").read()
        print("parks", toolchanger.frame_park_count(final), "check problems", toolchanger.check(final, 2)[0])
        k = lc[2]
        print("---- layer 3 as sliced (first 16 lines)")
        print("\n".join(lines[k:k + 16]))
        fl = final.splitlines()
        k2 = [i for i, ln in enumerate(fl) if ln.startswith(";LAYER_CHANGE")][2]
        print("---- layer 3 with the parks (first 24 lines)")
        print("\n".join(ln[:110] for ln in fl[k2:k2 + 24]))
