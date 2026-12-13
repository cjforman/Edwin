"""Offline experiment: which comparison tells 'with tool' from 'empty' across a change of light?

SymbolicTM's frames of 2026-11-07: the references were cut at 14:44-14:46, the cycle frames at
11:27-11:50 (other light) and 14:47-14:51 (the references' light). No device is contacted.
"""
import glob
import os
import sys

import cv2
import numpy as np

S = r"D:\Source\SymbolicTM\assets\tool_check"
WIN = {2: [2000, 1120, 700, 680], 3: [2100, 980, 1100, 1300], 0: [1300, 1100, 620, 500]}
R = 6


def grey(im):
    return cv2.cvtColor(im, cv2.COLOR_BGR2GRAY).astype(np.float32)


def local_norm(g, s=12.0):
    mu = cv2.GaussianBlur(g, (0, 0), s)
    sd = np.sqrt(np.maximum(cv2.GaussianBlur((g - mu) ** 2, (0, 0), s), 0))
    return (g - mu) / (sd + 4.0)


def ncc(a, b, m):
    a, b = a[m], b[m]
    a, b = a - a.mean(), b - b.mean()
    return float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-6))


def best(fr, ref, m, pad):
    """best NCC of the reference against the frame's padded crop over shifts of +-R px"""
    h, w = ref.shape
    out = -2.0
    for sy in range(-R, R + 1):
        for sx in range(-R, R + 1):
            a = fr[pad + sy:pad + sy + h, pad + sx:pad + sx + w]
            out = max(out, ncc(a, ref, m))
    return out


for tool in (2, 3, 0):
    x, y, w, h = [v // 2 for v in WIN[tool]]
    E = grey(cv2.imread(os.path.join(S, "dock%d" % tool, "head_empty.png")))
    T = grey(cv2.imread(os.path.join(S, "dock%d" % tool, "head_with_tool.png")))
    En, Tn = local_norm(E), local_norm(T)
    d = cv2.GaussianBlur(np.abs(En - Tn), (0, 0), 3)
    mask = d > np.percentile(d, 85)
    allm = np.ones_like(mask)
    print("T%d window %dx%d, mask %d px, |E-T| raw mean %.1f" % (tool, w, h, mask.sum(), np.abs(E - T).mean()))
    frames = []
    for pat, want in (("T%d_collect_*.png", "with_tool"), ("T%d_regrip_*.png", "with_tool"), ("T%d_dock_*.png", "empty")):
        frames += [(p, want) for p in sorted(glob.glob(os.path.join(S, "cycle_frames", pat % tool)))]
    frames += [(p, "?") for p in sorted(glob.glob(os.path.join(S, "dock%d" % tool, "tests", "*.png")))]
    for p, want in frames:
        im = cv2.imread(p)
        if im is None or im.shape[0] != 1232:
            print("   %-26s skipped %s" % (os.path.basename(p), None if im is None else im.shape))
            continue
        g = grey(im)
        gn = local_norm(g)
        cn = gn[y - R:y + h + R, x - R:x + w + R]
        cr = g[y - R:y + h + R, x - R:x + w + R]
        row = []
        for name, fr, re, rt, m in (("raw/all", cr, E, T, allm), ("raw/mask", cr, E, T, mask),
                                    ("norm/all", cn, En, Tn, allm), ("norm/mask", cn, En, Tn, mask)):
            ce, ct = best(fr, re, m, R), best(fr, rt, m, R)
            row.append("%s E %.2f T %.2f d %+.2f" % (name, ce, ct, ct - ce))
        t = os.path.getmtime(p)
        import time
        print("   %-26s %s %-9s | %s" % (os.path.basename(p), time.strftime("%H:%M", time.localtime(t)), want, " | ".join(row)))
