import glob, os, sys, cv2
sys.path.insert(0, r"D:\Source\Edwin")
import toolcheck
cfg = toolcheck.load_config()
for f in sorted(glob.glob(r"D:\OneDrive\work\Org\Forman\3DParts\tool_guard\dropoff_*_T2_*.jpg")):
    frame = cv2.imread(f)
    state, details = toolcheck.judge_dropoff(cfg, 2, frame, parked=True)
    print(os.path.basename(f), frame.shape[:2], "->", state, {k: (v[0], round(v[1], 2), round(v[2], 2)) for k, v in details.items()})
