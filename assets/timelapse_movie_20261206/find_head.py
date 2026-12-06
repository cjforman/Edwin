"""Scratch: which timelapse frames differ from their neighbours (the head in the picture), and what their records say."""
import collections
import glob
import json
import os
import statistics
import sys

import cv2
import numpy as np

T = sys.argv[1]
recs = [json.loads(ln) for ln in open(os.path.join(T, "frames.jsonl"), encoding="utf-8")]
print(len(recs), "records;", collections.Counter(str(r.get("parked_at_ack")) for r in recs),
      "missed:", [(r["seq"], r["missed"]) for r in recs if r.get("missed")],
      "errors:", [(r.get("seq"), r["error"][:60]) for r in recs if r.get("error")])
acks = sorted(r["ack_s"] for r in recs if r.get("ack_s") is not None)
print("ack_s min", acks[0], "median", statistics.median(acks), "max", acks[-1])
by_file = {r.get("file"): r for r in recs}
paths = sorted(glob.glob(os.path.join(T, "frames", "layer_*.jpg")))
small = []
for p in paths:
    img = cv2.imread(p, cv2.IMREAD_GRAYSCALE)
    small.append(cv2.resize(img, (320, 240), interpolation=cv2.INTER_AREA).astype(np.float32))
print("frames", len(paths), "size", cv2.imread(paths[0]).shape)
scores = []
for i, s in enumerate(small):
    near = [small[j] for j in range(max(0, i - 3), min(len(small), i + 4)) if j != i]
    med = np.median(np.stack(near), axis=0)
    d = np.abs(s - med)
    scores.append((float((d > 25).mean()) * 100, i))    # % of the picture that differs a lot from its neighbours
vals = [v for v, _ in scores]
print("percent of picture changed: median", round(statistics.median(vals), 2), "90th", round(sorted(vals)[int(len(vals) * .9)], 2))
for v, i in sorted(scores, reverse=True)[:14]:
    r = by_file.get(os.path.basename(paths[i]), {})
    print(f"{v:6.2f}%  {os.path.basename(paths[i])}  time {r.get('time')} park {r.get('park')} ack_s {r.get('ack_s')} "
          f"parked_at_ack {r.get('parked_at_ack')} z {r.get('z')}")
