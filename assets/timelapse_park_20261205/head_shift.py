"""Is the parked head in the same place in every timelapse frame?

  python head_shift.py TIMELAPSE_DIR [REF_FRAME_NUMBER]

Cuts the head out of the reference frame (the 4th by default: the head at
the brush park is at the right-hand edge of camera 1's print view) and
finds it again in every other frame by template matching. Prints, per
frame that is more than 6 pixels out, the layer, how far the head was
from the park when the frame was asked for (park_mm), the time to the
Jetson's answer (ack_s) and the shift in pixels (full resolution; negative
x: the head had not yet arrived), then the shift against park_mm.

Found with it on brush_tube (2026-12-05): 24 of 74 frames out of place,
all asked for 2 mm or more before the head arrived; hence
toolchanger.FRAME_SHOT_NEAR = 1.
"""
import json
import sys

import cv2
import numpy as np

BOX = (1450, 150, 1590, 520)   # x0, y0, x1, y1 of the head in the reference frame
SEARCH = 120                   # pixels to the left it may be found
OUT = 6                        # pixels: more than this is out of place


def main():
    t = sys.argv[1]
    ref_n = int(sys.argv[2]) if len(sys.argv) > 2 else 4
    with open(t + "/frames.jsonl", encoding="utf-8") as f:
        recs = [json.loads(ln) for ln in f if ln.strip()]
    recs = [r for r in recs if r.get("park_mm") is not None and r.get("file")]

    def grey(name):
        return cv2.cvtColor(cv2.imread(f"{t}/frames/{name}"), cv2.COLOR_BGR2GRAY)

    x0, y0, x1, y1 = BOX
    tmpl = grey(recs[ref_n - 1]["file"])[y0:y1, x0:x1]
    rows = []
    for r in recs:
        img = grey(r["file"])
        res = cv2.matchTemplate(img[y0 - 30:y1 + 30, x0 - SEARCH:], tmpl, cv2.TM_CCOEFF_NORMED)
        _, score, _, loc = cv2.minMaxLoc(res)
        rows.append((r["layer"], r["park_mm"], r["ack_s"], loc[0] - SEARCH, loc[1] - 30, round(score, 2)))
    dx = np.array([q[3] for q in rows], float)
    pm = np.array([q[1] for q in rows], float)
    print(f"{len(rows)} frames; shift in x from {dx.min():.0f} to {dx.max():.0f} px; "
          f"{int((abs(dx) > OUT).sum())} more than {OUT} px out")
    for q in rows:
        if abs(q[3]) > OUT:
            print(f"  layer {q[0]}: asked at {q[1]} mm, ack {q[2]} s, shift x {q[3]} y {q[4]}, match {q[5]}")
    for a, b in ((0, 2), (2, 5), (5, 8), (8, 100)):
        m = (pm >= a) & (pm < b)
        if m.any():
            print(f"asked at {a} to {b} mm: {int(m.sum())} frames, {int((abs(dx[m]) > OUT).sum())} out, "
                  f"mean shift {dx[m].mean():.1f} px, worst {dx[m][np.argmax(abs(dx[m]))]:.0f}")


if __name__ == "__main__":
    main()
