"""Every live frame judged by the drop-off rule for T1, T2, T3 (parked as the frame's name says)."""
import glob, os, sys, cv2
sys.path.insert(0, r"D:\Source\Edwin")
import toolcheck
cfg = toolcheck.load_config()
for p in sorted(glob.glob(os.path.join(sys.argv[1], "*.png"))):
    n = os.path.basename(p)[:-4]
    im = cv2.imread(p)
    own = int(n.split("_")[1][1]) if n.split("_")[1][0] == "T" else None
    row = [n.ljust(26)]
    for tool in (1, 2, 3):
        parked = own == tool and n != "012_T1_with_at_dockpark"
        s, det = toolcheck.judge_dropoff(cfg, tool, im, parked)
        da = det.get("dock_alone")
        row.append(f"T{tool} {s:11s}" + (f" dock {da[1]:+.2f}/{da[2]:+.2f}" if da else ""))
    print(" | ".join(row))
