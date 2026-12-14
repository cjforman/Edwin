"""T0's references from SymbolicTM, judged on today's frames (T0 in its dock in all of them) and on SymbolicTM's own."""
import glob, os, sys, copy, cv2
sys.path.insert(0, r"D:\Source\Edwin")
import toolcheck
cfg = toolcheck.load_config()
cfg = copy.deepcopy(cfg)
cfg["tools"]["0"] = {"park": [-10.5, 150.0], "window": [1300, 1100, 620, 500],
                     "sub_rects": {"dock": [1710, 1140, 120, 140], "head_edge": [1570, 1110, 100, 90]}}
e, t = toolcheck.load_refs(cfg, 0)
print("refs", e.shape, t.shape)
def show(p, parked):
    im = cv2.imread(p)
    if im is None: return
    if im.shape[1] > 2000: im = cv2.resize(im, (im.shape[1] // 2, im.shape[0] // 2), interpolation=cv2.INTER_AREA)
    s, det = toolcheck.judge_frame(cfg, 0, im)
    d2 = toolcheck.judge_dropoff(cfg, 0, im, parked)[0]
    print(os.path.basename(p).ljust(34), im.shape[1], s.ljust(9), d2.ljust(9), " ".join(f"{k[:4]}{a:+.2f}/{b:+.2f}" for k, (v, a, b) in det.items()))
for p in sorted(glob.glob(sys.argv[1] + "/*.png")): show(p, False)
S = r"D:/Source/SymbolicTM/assets/tool_check"
for p in sorted(glob.glob(S + "/dock0/frame_*.png")) + sorted(glob.glob(S + "/cycle_frames/T0*.png")): show(p, True)
