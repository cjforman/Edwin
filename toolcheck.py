"""Is the tool on the head after a pick-up? The corner camera looks, and the job is told.

The Duet's tpre<n>.g drives into the dock, locks the coupler and drives out,
and nothing tests the result; RepRapFirmware reports the tool as selected
either way. On 2026-12-12 recorder_v3p "printed" four layers with T2 still
in its dock. SymbolicTM has had a check for this since 2026-11-07
(src/symbolictm/driver/dock_verify.py, the owner's design), and this is
that check for Edwin's prints:

  * after every pick-up the job stands where the macro ends, the tool's park
    in front of its dock, and asks (toolchanger.pickup_check_code: one more
    in global.toolAsk, the tool in global.toolWant);
  * timelapse.py, which polls the Duet's globals and holds the camera, sees
    the question (ask_signal) and calls check_pickup: the head must be at
    the park, one frame of the whole sensor is taken (downscaled on the
    Jetson, as SymbolicTM's references were), and the tool's window in it is
    judged against two reference crops, the head empty and the head with the
    tool (judge_head). Only "with_tool" passes;
  * the job is answered (answer): global.toolOk when the tool is on the
    head, then global.toolSeen either way. Without the first, or with no
    answer at all in global.toolWait ms, the job turns its heaters off, sets
    global.toolFault and aborts itself, and nothing moves.

The windows, parks, tolerances and reference crops are in calib/tool_check.json
and calib/tool_check/dock<n>/ (head_empty.png, head_with_tool.png). A tool
with no entry or no references is NOT checked, and none is while the config
says "enabled": false: agent.py then leaves the job's wait switched off and
says so in capitals before the print, and a question that comes all the
same is answered "ok" and logged in capitals too. The frame of every check is kept in the timelapse folder
(toolcheck/), with a line in toolcheck.jsonl.

The frame is of the whole sensor, not the print view, so the camera's view
is changed for it and changed back, and each change reopens the cameras on
the Jetson. The print view is proved again with a frame afterwards
(timelapse.ViewKeeper), as at the start.

    python toolcheck.py judge FRAME.png --tool 2     # judge a saved full frame (downscaled as the config says)
"""
import argparse
import json
import os
import sys
import time

import cv2
import numpy as np

import jetson_cam
import toolchanger

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "calib", "tool_check.json")
FULL_VIEW = {"crop_xpos_cam1": 0, "crop_ypos_cam1": 0, "crop_width_cam1": 3264, "crop_height_cam1": 2464}
MATCH_TOLERANCE = 5.0   # grey levels: a rectangle must sit this close to a reference to vote for it
ALIGN_PX = 6            # local search radius (frame px at the capture downscale) that cancels the head's own jitter
PARK_TOL_MM = 1.5       # the head is "at the park" within this
SETTLE_S = 1.5          # the gantry rings after a fast leg: let it stop before the frame
VIEW_WAIT = 120.0       # s: how long a frame of the check's view is waited for (a camera server that is restarting)
FRAMES_DIR = "toolcheck"
RECORD = "toolcheck.jsonl"


# ---- the judge (SymbolicTM dock_verify.judge_head, 2026-11-07) ---------------------

def judge_head(frame, ds, window, refs, sub_rects=None, tolerance=MATCH_TOLERANCE, align_px=ALIGN_PX,
               origin=(0, 0)):
    """-> (state, details). state is 'empty', 'with_tool' or 'uncertain' (an error
    state: a tool neither docked nor properly on the head, or a poorly coupled one).

    Two small sub-rectangles, fixed in the same place in both references and
    in the frame: one on the edge of the head (a carried tool changes it) and
    one squarely on the dock (a docked tool fills it). Each votes by which
    reference it is nearer, and only when it is within its tolerance of that
    reference; the verdict needs all to agree, otherwise 'uncertain'. Without
    sub_rects the whole window votes alone. Coordinates are full-sensor
    pixels; ``window`` is the crop the references were cut from; ``origin``
    is the full-sensor pixel at the frame's top left (0, 0 for a frame of the
    whole sensor); ``ds`` the frame's downscale. details: {rectangle: (vote,
    distance to head_empty, distance to head_with_tool)}, in grey levels with
    the mean brightness removed (the flood lamp drifts by a few per cent).
    The frame's rectangle is compared at every offset within ``align_px``
    and the best taken: the head parks with a jitter of about a millimetre.
    """
    ox, oy = origin
    wx, wy = (int(window[0]) - ox) // ds, (int(window[1]) - oy) // ds
    ww, wh = int(window[2]) // ds, int(window[3]) // ds
    roi = frame[max(wy, 0):wy + wh, max(wx, 0):wx + ww].astype(np.float32)
    empty, tool = refs
    if wx < 0 or wy < 0 or roi.shape[0] != wh or roi.shape[1] != ww:
        return "uncertain", {"window": ("error", float("inf"), float("inf"))}   # the window is not all in the frame
    if roi.shape[:2] != empty.shape[:2]:
        empty = cv2.resize(empty, (roi.shape[1], roi.shape[0]))
        tool = cv2.resize(tool, (roi.shape[1], roi.shape[0]))
    empty = empty.astype(np.float32)
    tool = tool.astype(np.float32)
    rects = dict(sub_rects or {}) or {"window": list(window)}
    details, votes = {}, set()
    r = int(align_px)
    for name, (x, y, w, h) in rects.items():
        x0, y0 = max(0, int(x) // ds - int(window[0]) // ds), max(0, int(y) // ds - int(window[1]) // ds)
        x1, y1 = (int(x) + int(w)) // ds - int(window[0]) // ds, (int(y) + int(h)) // ds - int(window[1]) // ds
        b, c = empty[y0:y1, x0:x1], tool[y0:y1, x0:x1]
        bm, cm = b - b.mean(), c - c.mean()
        de = dt = float("inf")
        for sy in range(-r, r + 1):
            for sx in range(-r, r + 1):
                if y0 + sy < 0 or x0 + sx < 0:
                    continue
                a = roi[y0 + sy:y1 + sy, x0 + sx:x1 + sx]
                if a.shape[:2] != b.shape[:2]:
                    continue
                am = a - a.mean()
                de = min(de, float(np.abs(am - bm).mean()))
                dt = min(dt, float(np.abs(am - cm).mean()))
        tol = (tolerance.get(name, tolerance.get("default", MATCH_TOLERANCE)) if isinstance(tolerance, dict)
               else tolerance)
        if de <= tol and de < dt:
            v = "empty"
        elif dt <= tol and dt < de:
            v = "with_tool"
        else:
            v = "error"
        details[name] = (v, de, dt)
        votes.add(v)
    state = votes.pop() if len(votes) == 1 and "error" not in votes else "uncertain"
    return state, details


# ---- the configuration and the references ------------------------------------------

def load_config(path=CONFIG):
    """The check's settings, {} when there is no file (then no tool is checked)."""
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
    except OSError:
        return {}
    cfg["_dir"] = os.path.dirname(os.path.abspath(path))
    return cfg


def tool_cfg(cfg, tool):
    """The tool's park, window, rectangles and tolerance, or None when it has no complete entry."""
    t = (cfg.get("tools") or {}).get(str(tool))
    if t and t.get("park") and t.get("window"):
        return t
    return None


def load_refs(cfg, tool):
    """(head_empty, head_with_tool) for ``tool`` from <config's folder>/<reference_dir>/dock<tool>/, or None."""
    d = os.path.join(cfg.get("_dir", ""), cfg.get("reference_dir", "tool_check"), f"dock{tool}")
    e, t = cv2.imread(os.path.join(d, "head_empty.png")), cv2.imread(os.path.join(d, "head_with_tool.png"))
    return (e, t) if e is not None and t is not None else None


def checked(cfg, tool):
    """True when a pick-up of ``tool`` can be judged: an entry in the config and both references."""
    return bool(cfg.get("enabled", True) and tool_cfg(cfg, tool) and load_refs(cfg, tool) is not None)


def unchecked_tools(tools, cfg=None):
    """Those of ``tools`` whose pick-up is not checked, sorted."""
    cfg = load_config() if cfg is None else cfg
    return sorted(t for t in set(tools) if not checked(cfg, t))


def why_unchecked(tool, cfg=None):
    """Why a pick-up of ``tool`` is not checked, in the log's words; None when it is."""
    cfg = load_config() if cfg is None else cfg
    if checked(cfg, tool):
        return None
    if not cfg:
        return f"there is no {CONFIG}"
    if not cfg.get("enabled", True):
        return f'the check is switched off ("enabled": false in {os.path.join(cfg.get("_dir", ""), "tool_check.json")})'
    return (f"there are no reference pictures of T{tool} for the corner camera "
            f"({os.path.join(cfg.get('_dir', ''), cfg.get('reference_dir', 'tool_check'), f'dock{tool}')})")


def tolerance_of(cfg, tool):
    t = tool_cfg(cfg, tool) or {}
    return t.get("tolerance", cfg.get("match_tolerance", MATCH_TOLERANCE))


def judge_frame(cfg, tool, frame, refs=None):
    """judge_head for ``tool`` on a frame taken as the config says (its view and downscale)."""
    t = tool_cfg(cfg, tool)
    view = dict(FULL_VIEW, **(cfg.get("view") or {}))
    return judge_head(frame, int(cfg.get("downscale", 2)), t["window"], refs or load_refs(cfg, tool),
                      t.get("sub_rects"), tolerance_of(cfg, tool), int(cfg.get("align_px", ALIGN_PX)),
                      origin=(view["crop_xpos_cam1"], view["crop_ypos_cam1"]))


# ---- the job's question and the answer ---------------------------------------------

def ask_signal(globals_, last):
    """(pick-ups asked about since the last poll, the count to remember, the tool wanted) from the Duet's globals.

    As timelapse.park_signal: ``last`` is the count at the poll before, None
    at the first poll, when whatever the global holds is left over from an
    earlier job and sets nothing off; a global that does not exist yet
    counts as 0; a count that has gone down (a new job set it to 0) is taken
    as it is.
    """
    g = globals_ or {}
    ask, want = g.get(toolchanger.TOOL_ASK_GLOBAL), g.get(toolchanger.TOOL_WANT_GLOBAL)
    if ask is None:
        return 0, (0 if last is None else last), want
    if last is None:
        return 0, ask, want
    return max(ask - last, 0), ask, want


def answer(d, count, ok):
    """Tell the job: global.toolOk = count when the tool is on the head, then global.toolSeen = count."""
    if ok:
        d.set_existing_global(toolchanger.TOOL_OK_GLOBAL, count)
    d.set_existing_global(toolchanger.TOOL_SEEN_GLOBAL, count)


def at_park(axes, park, tol=PARK_TOL_MM):
    """(True when the head's machine X and Y are within ``tol`` of the park, (x, y)) from move.axes."""
    pos = {a.get("letter"): a.get("machinePosition") for a in axes or [] if a}
    x, y = pos.get("X"), pos.get("Y")
    ok = x is not None and y is not None and abs(x - park[0]) <= tol and abs(y - park[1]) <= tol
    return ok, (x, y)


def check_pickup(cam, d, cfg, base, tool, count, out_dir, say, settle=SETTLE_S, sleep=time.sleep):
    """Look at the head after pick-up number ``count`` of ``tool`` and return the verdict; nothing is told to the job.

    {"count", "tool", "state", "ok", "why", "details", "frame"}. state:
    "with_tool" (ok), "empty", "uncertain", "not_at_park" (the head is not
    where the pick-up macro ends, so the window shows something else),
    "no_frame" (the camera gave no frame of the check's view), or
    "unchecked" (no references for this tool: ok, and said in capitals).
    ``base`` is the camera server's own settings; the check's view is merged
    over them, and the caller puts its own view back afterwards.
    """
    v = {"time": time.strftime("%H:%M:%S"), "count": count, "tool": tool, "state": None, "ok": False, "why": None,
         "details": None, "frame": None}
    if tool is None or tool < 0 or not checked(cfg, tool):
        v.update(state="unchecked", ok=True, why=why_unchecked(tool, cfg) if tool is not None and tool >= 0
                 else "the job did not say which tool")
        say(f"TOOL CHECK: pick-up {count}, T{tool}: NOT CHECKED ({v['why']}); the job is told to go on")
        return v
    t = tool_cfg(cfg, tool)
    try:
        ok, pos = at_park(d.model("move.axes", "d99vn"), t["park"], float(cfg.get("park_tol_mm", PARK_TOL_MM)))
    except Exception as e:
        ok, pos = False, (None, None)
        v["why"] = f"the head's position could not be read ({type(e).__name__}: {str(e)[:120]})"
    if not ok:
        v.update(state="not_at_park", why=v["why"] or f"the head is at X{pos[0]} Y{pos[1]}, not at T{tool}'s park "
                                                      f"X{t['park'][0]:g} Y{t['park'][1]:g}")
        say(f"TOOL CHECK FAILED: pick-up {count}, T{tool}: {v['why']}")
        return v
    sleep(settle)
    ds = int(cfg.get("downscale", 2))
    try:
        got = cam.set_view(dict(base, **dict(FULL_VIEW, **(cfg.get("view") or {}))),
                           wait_s=float(cfg.get("view_wait_s", VIEW_WAIT)), say=say, downscale=ds)
        frame = got["frame"][1]
    except Exception as e:
        v.update(state="no_frame", why=f"no frame from the corner camera ({type(e).__name__}: {str(e)[:160]})")
        say(f"TOOL CHECK FAILED: pick-up {count}, T{tool}: {v['why']}")
        return v
    state, details = judge_frame(cfg, tool, frame)
    report = "; ".join(f"{k}: {vote} (to head_empty {de:.1f}, to head_with_tool {dt:.1f})"
                       for k, (vote, de, dt) in details.items())
    v.update(state=state, ok=state == "with_tool", details={k: [vote, round(de, 2), round(dt, 2)]
                                                              for k, (vote, de, dt) in details.items()})
    try:
        os.makedirs(os.path.join(out_dir, FRAMES_DIR), exist_ok=True)
        name = os.path.join(FRAMES_DIR, f"pickup_{count:04d}_T{tool}_{state}.jpg")
        cv2.imwrite(os.path.join(out_dir, name), frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
        v["frame"] = name
    except Exception as e:
        say(f"tool check: the frame could not be saved ({e})")
    if v["ok"]:
        say(f"tool check: pick-up {count}, T{tool} is on the head ({report}); frame {v['frame']}")
    else:
        v["why"] = {"empty": f"the head is EMPTY: T{tool} is still in its dock",
                    "uncertain": f"T{tool} is neither clearly on the head nor clearly in its dock"}[state]
        say(f"TOOL CHECK FAILED: pick-up {count}, T{tool}: {v['why']} ({report}); frame {v['frame']}. "
            "The job stops itself: heaters off, nothing moved. Look at the machine")
    return v


def record(out_dir, verdict):
    with open(os.path.join(out_dir, RECORD), "a", encoding="utf-8") as f:
        f.write(json.dumps(verdict) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("judge",))
    ap.add_argument("frame", help="a frame taken as the config says (the whole sensor, downscaled)")
    ap.add_argument("--tool", type=int, default=2)
    ap.add_argument("--config", default=CONFIG)
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    if not checked(cfg, a.tool):
        print(f"T{a.tool} has no entry or no references in {a.config}")
        return 2
    frame = cv2.imread(a.frame)
    if frame is None:
        print(f"{a.frame} is not an image")
        return 2
    state, details = judge_frame(cfg, a.tool, frame)
    print(json.dumps({"tool": a.tool, "state": state,
                      "details": {k: [v, round(de, 2), round(dt, 2)] for k, (v, de, dt) in details.items()}}))
    return 0 if state == "with_tool" else 1


if __name__ == "__main__":
    sys.exit(main())
