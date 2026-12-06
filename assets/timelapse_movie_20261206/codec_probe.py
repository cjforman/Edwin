"""Scratch: which H.264 writers this OpenCV has on this machine."""
import glob
import os
import struct
import sys

import cv2

S = os.path.dirname(os.path.abspath(__file__))
frames = sorted(glob.glob("D:/Source/Orthodontic/print/teeth_collars/timelapse/frames/layer_0*.jpg"))[:24]
imgs = [cv2.imread(p) for p in frames]
h, w = imgs[0].shape[:2]
print("opencv", cv2.__version__, "frame", w, h)
info = cv2.getBuildInformation()
for key in ("FFMPEG", "Media Foundation", "MSMF", "avcodec", "GStreamer"):
    for ln in info.splitlines():
        if key in ln:
            print("  ", ln.strip())
os.makedirs(S + "/codec", exist_ok=True)
for name, api, four in (("msmf_h264", cv2.CAP_MSMF, "H264"), ("msmf_avc1", cv2.CAP_MSMF, "avc1"),
                        ("ffmpeg_avc1", cv2.CAP_FFMPEG, "avc1"), ("ffmpeg_mp4v", cv2.CAP_FFMPEG, "mp4v")):
    out = f"{S}/codec/{name}.mp4"
    if os.path.exists(out):
        os.remove(out)
    try:
        vw = cv2.VideoWriter(out, api, cv2.VideoWriter_fourcc(*four), 12, (w, h))
        ok = vw.isOpened()
        if ok:
            for im in imgs:
                vw.write(im)
        vw.release()
    except Exception as e:
        ok = False
        print(name, "error", e)
    size = os.path.getsize(out) if os.path.exists(out) else 0
    got = ""
    if size:
        cap = cv2.VideoCapture(out)
        f = int(cap.get(cv2.CAP_PROP_FOURCC))
        got = struct.pack("<I", f).decode("latin1") + f" {int(cap.get(cv2.CAP_PROP_FRAME_COUNT))} frames " \
            f"{cap.get(cv2.CAP_PROP_FPS):g} fps"
        cap.release()
    print(f"{name}: opened {ok}, {size} bytes, reads back as {got}")
sys.stdout.flush()
