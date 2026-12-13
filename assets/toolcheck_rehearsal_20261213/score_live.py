"""Offline: today's live frames scored against November's references by correlation on the pixels
where the two references differ (the candidate replacement for the grey-level distance).

    python score_live.py TOOL FRAME.png [FRAME.png ...]
"""
import os
import sys

import cv2
import numpy as np

S = r"D:\Source\SymbolicTM\assets\tool_check"
WIN = {2: [2000, 1120, 700, 680], 3: [2100, 980, 1100, 1300], 0: [1300, 1100, 620, 500]}
R = 6


def grey(im):
    return cv2.cvtColor(im, cv2.COLOR_BGR2GRAY).astype(np.float32)


def ncc(a, b, m):
    a, b = a[m], b[m]
    a, b = a - a.mean(), b - b.mean()
    return float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-6))


def best(fr, ref, m):
    h, w = ref.shape
    out, at = -2.0, None
    for sy in range(-R, R + 1):
        for sx in range(-R, R + 1):
            c = ncc(fr[R + sy:R + sy + h, R + sx:R + sx + w], ref, m)
            if c > out:
                out, at = c, (sx, sy)
    return out, at


tool = int(sys.argv[1])
x, y, w, h = [v // 2 for v in WIN[tool]]
E = grey(cv2.imread(os.path.join(S, "dock%d" % tool, "head_empty.png")))
T = grey(cv2.imread(os.path.join(S, "dock%d" % tool, "head_with_tool.png")))
d = cv2.GaussianBlur(np.abs(E - T), (0, 0), 3)
for pct in (85, 70):
    mask = d > np.percentile(d, pct)
    print("mask: the %d%% of the window where the references differ most (%d px)" % (100 - pct, mask.sum()))
    for p in sys.argv[2:]:
        g = grey(cv2.imread(p))
        cr = g[y - R:y + h + R, x - R:x + w + R]
        ce, ae = best(cr, E, mask)
        ct, at = best(cr, T, mask)
        raw_e = float(np.abs((cr[R:R + h, R:R + w] - cr[R:R + h, R:R + w].mean()) - (E - E.mean())).mean())
        raw_t = float(np.abs((cr[R:R + h, R:R + w] - cr[R:R + h, R:R + w].mean()) - (T - T.mean())).mean())
        print("   %-28s corr to empty %+.2f at %s, to with_tool %+.2f at %s, difference %+.2f   (grey distance %4.1f / %4.1f)"
              % (os.path.basename(p), ce, ae, ct, at, ct - ce, raw_e, raw_t))
