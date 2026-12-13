"""Offline: how far did the docked tool move between two frames taken with the head at the same park?

    python tool_shift.py REF.png OTHER.png [OTHER.png ...]

A patch on the docked tool (its plate and body, right of the head) is found again in the other frame
by normalised correlation, and so is a patch on the head itself as the control: the head's shift is
the park's own jitter, and the tool's shift less the head's is what the tool moved. Pixels of the
half-size frame.
"""
import os
import sys

import cv2
import numpy as np

PATCHES = {"head (control)": (1050, 640, 150, 200),       # x, y, w, h: the green coupler housing
           "docked tool": (1225, 590, 110, 180)}          # T2's body and plate in its dock, right of the head
S = 25


def find(ref, other, box):
    x, y, w, h = box
    t = ref[y:y + h, x:x + w]
    area = other[y - S:y + h + S, x - S:x + w + S]
    res = cv2.matchTemplate(area, t, cv2.TM_CCOEFF_NORMED)
    _, score, _, loc = cv2.minMaxLoc(res)
    # sub-pixel: a parabola through the peak and its neighbours
    def sub(v, i):
        if 0 < i < len(v) - 1:
            a, b, c = v[i - 1], v[i], v[i + 1]
            den = a - 2 * b + c
            return i + (0.5 * (a - c) / den if den else 0.0)
        return float(i)
    return sub(res[loc[1], :], loc[0]) - S, sub(res[:, loc[0]], loc[1]) - S, score


ref = cv2.cvtColor(cv2.imread(sys.argv[1]), cv2.COLOR_BGR2GRAY)
print("reference:", os.path.basename(sys.argv[1]))
for p in sys.argv[2:]:
    o = cv2.cvtColor(cv2.imread(p), cv2.COLOR_BGR2GRAY)
    out = {}
    for name, box in PATCHES.items():
        out[name] = find(ref, o, box)
    hx, hy, hs = out["head (control)"]
    tx, ty, ts = out["docked tool"]
    print("  %-22s head %+5.1f, %+5.1f px (match %.2f)   docked tool %+5.1f, %+5.1f px (match %.2f)   tool less head %+5.1f, %+5.1f px"
          % (os.path.basename(p), hx, hy, hs, tx, ty, ts, tx - hx, ty - hy))
