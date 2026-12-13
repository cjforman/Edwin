"""Offline: Edwin's judge on SymbolicTM's saved frames of 2026-11-07 (no device is contacted).

    python judge_saved.py

Every frame is a whole-sensor frame at downscale 2 (1632x1232), as Edwin's check takes them.
The file name says what the frame shows: T<n>_collect_* and T<n>_regrip_* the tool on the head,
T<n>_dock_* the head empty in front of the dock.
"""
import glob
import os
import sys

import cv2

sys.path.insert(0, r"D:\Source\Edwin")
import toolcheck

S = r"D:\Source\SymbolicTM\assets\tool_check"
cfg = toolcheck.load_config()
cfg["enabled"] = True
wrong = total = 0
for tool in (2, 3):
    frames = []
    for pat, want in (("T%d_collect_*.png", "with_tool"), ("T%d_regrip_*.png", "with_tool"), ("T%d_dock_*.png", "empty")):
        frames += [(p, want) for p in sorted(glob.glob(os.path.join(S, "cycle_frames", pat % tool)))]
    frames += [(os.path.join(S, "dock%d" % tool, "frame_head_with_tool.png"), "with_tool"),
               (os.path.join(S, "dock%d" % tool, "frame_head_empty.png"), "empty")]
    frames += [(os.path.join(S, "calibration_frames", "T%d_on_head.png" % tool), "with_tool (not at the park?)")]
    for p, want in frames:
        im = cv2.imread(p)
        if im is None:
            print("T%d  %-34s NOT READ" % (tool, os.path.basename(p)))
            continue
        state, det = toolcheck.judge_frame(cfg, tool, im)
        v, de, dt = det["window"]
        total += 1
        bad = state != want.split()[0]
        wrong += bad
        print("T%d  %-34s shows %-28s judged %-10s to empty %5.1f  to with_tool %5.1f  %s"
              % (tool, os.path.basename(p), want, state, de, dt, "<-- WRONG" if bad else ""))
print("%d frames, %d judged other than what they show" % (total, wrong))
