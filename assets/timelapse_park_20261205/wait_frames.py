"""Wait for timelapse frames beyond the first N, then describe them for review.

  python wait_frames.py TIMELAPSE_DIR N [TIMEOUT_S]

Blocks until frames.jsonl in TIMELAPSE_DIR has more than N lines (or the
timeout passes, default 240 s), then prints one JSON line per new frame:
the record timelapse.py wrote, plus "n" (its line number, pass the last
one back as N), "sharpness" (variance of the Laplacian of the grey frame:
a smeared frame scores well below its neighbours) and "review" (an
800 x 600 copy of the frame to look at). Prints FINISHED when the last
frame of the print (layer_9999_final.jpg) is among them, WAITING when
nothing new came in time.
"""
import json
import os
import sys
import time

import cv2


def main():
    out, n = sys.argv[1], int(sys.argv[2])
    timeout = float(sys.argv[3]) if len(sys.argv) > 3 else 240.0
    path = os.path.join(out, "frames.jsonl")
    review = os.path.join(out, "review")
    os.makedirs(review, exist_ok=True)
    t0 = time.time()
    lines = []
    while time.time() - t0 < timeout:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                lines = [ln for ln in f.read().splitlines() if ln.strip()]
            if len(lines) > n:
                break
        time.sleep(2.0)
    if len(lines) <= n:
        print("WAITING: no new frame in", round(time.time() - t0), "s; frames so far:", len(lines))
        return
    time.sleep(1.0)  # let the picture finish writing
    finished = False
    for i, ln in enumerate(lines[n:], n + 1):
        r = json.loads(ln)
        r["n"] = i
        name = r.get("file")
        if name:
            img = cv2.imread(os.path.join(out, "frames", name))
            if img is not None:
                grey = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
                r["sharpness"] = round(float(cv2.Laplacian(grey, cv2.CV_64F).var()), 1)
                small = os.path.join(review, name)
                cv2.imwrite(small, cv2.resize(img, (800, 600), interpolation=cv2.INTER_AREA))
                r["review"] = small.replace("\\", "/")
            finished = finished or name == "layer_9999_final.jpg"
        print(json.dumps(r))
    if finished:
        print("FINISHED")


if __name__ == "__main__":
    main()
