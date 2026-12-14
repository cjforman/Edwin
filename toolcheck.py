"""Is the tool on the head after a pick-up? The corner camera looks, and the job is told.

The Duet's tpre<n>.g drives into the dock, locks the coupler and drives out,
and nothing tests the result; RepRapFirmware reports the tool as selected
either way. On 2026-12-12 recorder_v3p "printed" four layers with T2 still
in its dock. SymbolicTM has had a check for this since 2026-11-07
(src/symbolictm/driver/dock_verify.py, the owner's design), and this is
that check for Edwin's prints:

  * after every pick-up the job stands where the tool's macros end (T2 and
    T3: the park in front of the dock, where tpre<n>.g ends; T1: the end of
    the wipe in tpost1.g) and asks (toolchanger.pickup_check_code: one more
    in global.toolAsk, the tool in global.toolWant);
  * timelapse.py, which polls the Duet's globals and holds the camera, sees
    the question (ask_signal) and calls check_pickup: the head must be at
    the park, one frame of the whole sensor is taken (downscaled on the
    Jetson, as SymbolicTM's references were), and the tool's window in it is
    judged against two reference crops, the tool in its dock and the tool on
    the head (judge_head: a correlation on the pixels where the two differ,
    since 2026-12-13, when the grey-level distance SymbolicTM uses called
    every frame of the printer "uncertain" in that day's light). Only
    "with_tool" passes;
  * the job is answered (answer): global.toolOk when the tool is on the
    head, then global.toolSeen either way. Without the first, or with no
    answer at all in global.toolWait ms, the job turns its heaters off, sets
    global.toolFault and aborts itself, and nothing moves.

The windows, parks, thresholds and reference crops are in calib/tool_check.json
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
    python toolcheck.py look HOST --tool 2           # one frame now: is T2 in its dock, or on the head at its park?
    python toolcheck.py reference HOST --tool 2 --state empty|with_tool|vacant
                                                     # cut a reference crop from the machine as it stands (not moved):
                                                     # idle, the head at the tool's park, the firmware's tool agreeing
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
MIN_CORR = 0.6          # a rectangle votes for a reference it correlates with by this much or more...
CORR_MARGIN = 0.3       # ...and by this much more than with the other reference
MASK_FRACTION = 0.15    # the share of a rectangle, where the two references differ most, that is compared
MIN_DIFFERENCE = 4.0    # grey levels: references that differ by less than this on those pixels tell nothing
ALIGN_PX = 6           # local search radius (frame px at the capture downscale) that cancels the head's own jitter
PARK_TOL_MM = 1.5       # the head is "at the park" within this
SETTLE_S = 1.5          # the gantry rings after a fast leg: let it stop before the frame
VIEW_WAIT = 120.0       # s: how long a frame of the check's view is waited for (a camera server that is restarting)
FRAMES_DIR = "toolcheck"
RECORD = "toolcheck.jsonl"


# ---- the judge (SymbolicTM dock_verify.judge_head of 2026-11-07, by correlation since 2026-12-13) ----

def _grey(img):
    return (cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img).astype(np.float32)


def _corr(a, b, mask):
    """Correlation of two pictures on the pixels of ``mask``, each with its own mean removed: -1 to 1."""
    a, b = a[mask], b[mask]
    a, b = a - a.mean(), b - b.mean()
    return float((a * b).sum() / (np.sqrt(float((a * a).sum()) * float((b * b).sum())) + 1e-6))


def judge_head(frame, ds, window, refs, sub_rects=None, min_corr=MIN_CORR, margin=CORR_MARGIN, align_px=ALIGN_PX,
               origin=(0, 0), mask_fraction=MASK_FRACTION):
    """-> (state, details). state is 'empty', 'with_tool' or 'uncertain' (an error
    state: a tool neither docked nor properly on the head, a poorly coupled
    one, a hand in the picture, the lamp off).

    The two references show the same place with the tool in its dock
    (head_empty) and with the tool on the head (head_with_tool). Only the
    pixels where they differ say anything about the tool, so the frame is
    compared with each on those pixels alone: the ``mask_fraction`` of the
    rectangle where the references differ most. The comparison is a
    correlation, which a brighter, dimmer or moved lamp does not change;
    SymbolicTM's judge of 2026-11-07 took the mean grey-level distance over
    the whole window instead, and on 2026-12-13 called every frame of the
    printer 'uncertain' against references a month old, as it did the
    frames taken three hours before those references. A reference wins a
    rectangle when the frame correlates with it by ``min_corr`` or more and
    by ``margin`` more than with the other. The verdict needs every
    rectangle to agree, otherwise 'uncertain'; without sub_rects the whole
    window votes alone. Coordinates are full-sensor pixels; ``window`` is
    the crop the references were cut from; ``origin`` is the full-sensor
    pixel at the frame's top left (0, 0 for a frame of the whole sensor);
    ``ds`` the frame's downscale. details: {rectangle: (vote, correlation
    with head_empty, correlation with head_with_tool)}. The frame's
    rectangle is compared at every offset within ``align_px`` that the
    frame has room for and the best taken: the head parks with a jitter of
    about a millimetre.
    """
    ox, oy = origin
    wx, wy = (int(window[0]) - ox) // ds, (int(window[1]) - oy) // ds
    ww, wh = int(window[2]) // ds, int(window[3]) // ds
    empty, tool = refs
    if wx < 0 or wy < 0 or wy + wh > frame.shape[0] or wx + ww > frame.shape[1]:
        return "uncertain", {"window": ("error", 0.0, 0.0)}   # the window is not all in the frame
    if empty.shape[:2] != (wh, ww):
        empty, tool = cv2.resize(empty, (ww, wh)), cv2.resize(tool, (ww, wh))
    grey, empty, tool = _grey(frame), _grey(empty), _grey(tool)
    differ = cv2.GaussianBlur(np.abs(empty - tool), (0, 0), 3)
    rects = dict(sub_rects or {}) or {"window": list(window)}
    details, votes = {}, set()
    r = int(align_px)
    for name, (x, y, w, h) in rects.items():
        x0, y0 = max(0, int(x) // ds - int(window[0]) // ds), max(0, int(y) // ds - int(window[1]) // ds)
        x1, y1 = (int(x) + int(w)) // ds - int(window[0]) // ds, (int(y) + int(h)) // ds - int(window[1]) // ds
        b, c, d = empty[y0:y1, x0:x1], tool[y0:y1, x0:x1], differ[y0:y1, x0:x1]
        mask = d >= np.percentile(d, 100.0 * (1.0 - mask_fraction))
        ce = ct = -1.0
        if float(np.abs(b - c)[mask].mean()) >= MIN_DIFFERENCE:      # references that do not differ tell nothing
            for sy in range(-r, r + 1):
                for sx in range(-r, r + 1):
                    ay, ax = wy + y0 + sy, wx + x0 + sx
                    if ay < 0 or ax < 0:
                        continue
                    a = grey[ay:ay + (y1 - y0), ax:ax + (x1 - x0)]
                    if a.shape != b.shape:
                        continue
                    ce, ct = max(ce, _corr(a, b, mask)), max(ct, _corr(a, c, mask))
        if ce >= min_corr and ce - ct >= margin:
            v = "empty"
        elif ct >= min_corr and ct - ce >= margin:
            v = "with_tool"
        else:
            v = "error"
        details[name] = (v, ce, ct)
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
    """The tool's park, window, rectangles and thresholds, or None when it has no complete entry."""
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


def thresholds_of(cfg, tool):
    """(min_corr, margin) for ``tool``: its own, else the config's, else MIN_CORR and CORR_MARGIN."""
    t = tool_cfg(cfg, tool) or {}
    return (float(t.get("min_corr", cfg.get("min_corr", MIN_CORR))),
            float(t.get("margin", cfg.get("margin", CORR_MARGIN))))


def judge_frame(cfg, tool, frame, refs=None):
    """judge_head for ``tool`` on a frame taken as the config says (its view and downscale)."""
    t = tool_cfg(cfg, tool)
    view = dict(FULL_VIEW, **(cfg.get("view") or {}))
    return judge_head(frame, int(cfg.get("downscale", 2)), t["window"], refs or load_refs(cfg, tool),
                      t.get("sub_rects"), *thresholds_of(cfg, tool), int(cfg.get("align_px", ALIGN_PX)),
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


def unhomed(axes):
    """The letters of X and Y that the firmware says are not homed: after M84 the head can be moved by hand, and
    the position the firmware gives is where the motors last stood, not where the head is."""
    return [a.get("letter") for a in axes or [] if a and a.get("letter") in ("X", "Y") and a.get("homed") is False]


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
    report = "; ".join(f"{k}: {vote} (correlation with head_empty {de:+.2f}, with head_with_tool {dt:+.2f})"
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


# ---- before a drop-off on the firmware's word --------------------------------------

CAM_BASE = os.path.join(HERE, "imagingParams_symbolictm.json")
# the three reference pictures of a tool: the tool in its dock with the head bare at the tool's park; the tool on
# the head at its park; and, for a tool whose park is in front of its dock, the dock with the tool gone
STATES = {"empty": "head_empty.png", "with_tool": "head_with_tool.png", "vacant": "dock_vacant.png"}
VACANT_AWAY_MM = 60.0     # a "vacant" picture is taken with the head at least this far from the tool's park


def reference_path(cfg, tool, state):
    return os.path.join(cfg.get("_dir", ""), cfg.get("reference_dir", "tool_check"), f"dock{tool}", STATES[state])
DROPOFF_RECORD = "dropoff.jsonl"


def look(cfg, say=print, base_path=CAM_BASE):
    """One frame of the check's view from camera 1 when no timelapse is running; the camera's own settings go back.

    As bed.snapshot: the view is proved by the size of the frame
    (jetson_cam.set_view), and the camera server's own settings are sent
    again afterwards. A restore that fails is said and not raised: the frame
    is good, and whatever takes the next picture sets and proves its own view.
    """
    import jetson_cam
    with open(base_path) as f:
        base = json.load(f)
    cam = jetson_cam.JetsonCam(cam=1, timeout_s=30)
    try:
        got = cam.set_view(dict(base, **dict(FULL_VIEW, **(cfg.get("view") or {}))),
                           wait_s=float(cfg.get("view_wait_s", VIEW_WAIT)), say=say,
                           downscale=int(cfg.get("downscale", 2)))
        return got["frame"][1]
    finally:
        try:
            cam.update(base)
        except Exception as e:
            say(f"drop-off guard: the camera server's own settings could not be put back ({e})")
        finally:
            cam.close()


def dock_rect_of(t):
    """The rectangle that shows the tool's dock and nothing of the head at the park, or None (full-sensor pixels)."""
    return t.get("dock_rect") or (t.get("sub_rects") or {}).get("dock")


def dock_state(cfg, tool, frame):
    """("docked" | "vacant" | "uncertain" | None, (corr with docked, corr with vacant)) for the tool's dock alone.

    None when the tool has no dock rectangle. The dock is compared with two
    pictures of itself: the tool in it (head_empty.png) and the tool gone.
    The tool gone is dock_vacant.png where there is one, taken with the
    tool on the head and the head away from the dock; else
    head_with_tool.png, which serves when the tool's park is far from its
    dock (T1's is the end of its wipe). A dock looks the same wherever the
    head stands, as long as the head is not in front of it.
    """
    t = tool_cfg(cfg, tool)
    rect = dock_rect_of(t)
    refs = load_refs(cfg, tool)
    if not rect or refs is None:
        return None, (0.0, 0.0)
    path = reference_path(cfg, tool, "vacant")
    vacant = cv2.imread(path) if os.path.exists(path) else None
    view = dict(FULL_VIEW, **(cfg.get("view") or {}))
    state, details = judge_head(frame, int(cfg.get("downscale", 2)), t["window"],
                                (refs[0], vacant if vacant is not None else refs[1]), {"dock": rect},
                                *thresholds_of(cfg, tool), int(cfg.get("align_px", ALIGN_PX)),
                                origin=(view["crop_xpos_cam1"], view["crop_ypos_cam1"]))
    vote, docked, gone = details["dock"]
    return {"empty": "docked", "with_tool": "vacant"}.get(vote, "uncertain"), (docked, gone)


def judge_dropoff(cfg, tool, frame, parked, near=False):
    """("in_dock" | "on_head" | "out_of_dock" | "uncertain", details) for a tool the firmware says is on the head.

    Only one of these is dangerous: the tool in its dock, where a drop-off
    drives the locked pin into it. With the dock vacant the drop-off meets
    nothing even when the head is bare.

    "in_dock": the tool is seen in its dock. "on_head": the picture matches
    the tool on the head, which only means something with the head at the
    tool's park (``parked``). "out_of_dock": the dock is seen vacant, so the
    tool is out, wherever the head is. A dock read as occupied and a head
    read as carrying the tool contradict each other: "uncertain".

    Where the tool is looked for depends on where its park is:

    - a tool whose park is far from its dock (T1, T2, T3): the dock looks the
      same wherever the head stands. The dock rectangle decides where the
      tool has one (dock_state), else the whole window (on 2026-12-13, 54
      judgements of 18 frames with the head at four places: a tool out of
      its dock was never read as in it).
    - a tool whose park is in front of its dock (T0; it has dock_vacant.png):
      on the head at its park it stands where it stands in the dock, as the
      camera sees it, so the dock rectangle cannot tell the two apart there.
      With the head at the park the whole window decides, by the head beside
      the tool. With the head within VACANT_AWAY_MM of the park but not at it
      (``near``) nothing can be said: "uncertain". With the head away, the
      dock rectangle decides.
    """
    state, details = judge_frame(cfg, tool, frame)
    dock, (docked, gone) = dock_state(cfg, tool, frame)
    if dock is not None:
        details = dict(details, dock_alone=({"docked": "empty", "vacant": "with_tool"}.get(dock, dock), docked, gone))
    if os.path.exists(reference_path(cfg, tool, "vacant")):
        if parked:
            return {"empty": "in_dock", "with_tool": "on_head"}.get(state, "uncertain"), details
        if near:
            return "uncertain", details
        return {"docked": "in_dock", "vacant": "out_of_dock"}.get(dock, "uncertain"), details
    on_head = state == "with_tool" and parked
    if dock == "docked" or (dock is None and state == "empty"):
        return ("uncertain" if on_head else "in_dock"), details
    if on_head:
        return "on_head", details
    if dock == "vacant":
        return "out_of_dock", details
    return "uncertain", details


def check_dropoff(d, cfg, tool, out_dir, say, look=look, after_job=False):
    """Before T-1 is sent on the firmware's word that ``tool`` is selected: where is the tool? Nothing is sent.

    {"time", "tool", "state", "why", "details", "frame", "at_park", "near_park", "head", "after_job"}.
    state: "in_dock", "on_head", "out_of_dock", "uncertain" (judge_dropoff), "no_frame", or
    "unchecked" (no references for this tool).

    ``after_job``: the same look, asked the other way round, straight after
    a job's last drop-off (agent.docked_after): the firmware has no tool and
    the question is whether the tool is back in its dock. The job's M84 has
    switched the motors off by then, so the axes say "not homed", but the
    head stands where the job left it a moment ago: the position the
    firmware gives is taken for the head's place. "in_dock" never rests on
    that position alone: it needs the picture of the tool in its dock.
    """
    who = "dock look" if after_job else "drop-off guard"
    v = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "tool": tool, "state": None, "why": None, "details": None,
         "frame": None, "at_park": None, "near_park": None, "head": None, "after_job": bool(after_job)}
    if not checked(cfg, tool):
        v.update(state="unchecked", why=why_unchecked(tool, cfg))
        return v
    t = tool_cfg(cfg, tool)
    try:
        axes = d.model("move.axes", "d99vn")
        v["at_park"], pos = at_park(axes, t["park"], float(cfg.get("park_tol_mm", PARK_TOL_MM)))
        v["near_park"] = at_park(axes, t["park"], VACANT_AWAY_MM)[0] and not v["at_park"]
        v["head"] = list(pos)
        if unhomed(axes) and not after_job:
            v["at_park"], v["near_park"] = False, True      # where the head is, is not known
            say(f"{who}: {' and '.join(unhomed(axes))} not homed (the motors have been off): the head may "
                "have been moved by hand, so it is not taken to be at the park the firmware gives")
    except Exception as e:
        v["at_park"], v["near_park"] = False, True      # not known to be away from the dock either
        say(f"{who}: the head's position could not be read ({type(e).__name__}: {str(e)[:120]})")
    try:
        frame = look(cfg, say=say)
    except Exception as e:
        v.update(state="no_frame", why=f"no frame from the corner camera ({type(e).__name__}: {str(e)[:160]})")
        return v
    state, details = judge_dropoff(cfg, tool, frame, bool(v["at_park"]), bool(v["near_park"]))
    v.update(state=state, details={k: [vote, round(de, 2), round(dt, 2)] for k, (vote, de, dt) in details.items()})
    report = "; ".join(f"{k}: {vote} (correlation with the tool in its dock {de:+.2f}, on the head {dt:+.2f})"
                       for k, (vote, de, dt) in details.items())
    v["why"] = {"in_dock": f"T{tool} is in its dock, not on the head",
                "on_head": f"T{tool} is on the head at its park",
                "out_of_dock": f"T{tool}'s dock is vacant: the tool is out of it",
                "uncertain": (f"T{tool} is not seen in its dock, and the head is not at T{tool}'s park "
                              f"X{t['park'][0]:g} Y{t['park'][1]:g} where it could be seen on the head"
                              if not v["at_park"] else
                              f"T{tool} is neither clearly on the head nor clearly in its dock")}[state] + f" ({report})"
    try:
        os.makedirs(out_dir, exist_ok=True)
        name = f"{'docked' if after_job else 'dropoff'}_{time.strftime('%Y%m%d_%H%M%S')}_T{tool}_{state}.jpg"
        cv2.imwrite(os.path.join(out_dir, name), frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
        v["frame"] = name
        with open(os.path.join(out_dir, DROPOFF_RECORD), "a", encoding="utf-8") as f:
            f.write(json.dumps(v) + "\n")
    except Exception as e:
        say(f"{who}: the frame could not be saved ({e})")
    return v


# ---- taking the reference pictures -------------------------------------------------

def take_reference(d, cfg, tool, state, say=print, look=look, frames_dir=None, force=False):
    """Cut one reference crop for ``tool`` from a frame of the machine as it stands; the printer is not moved.

    ``state`` is "empty" (the tool in its dock, the head bare at the tool's
    park), "with_tool" (the tool on the head at its park) or "vacant" (the
    tool on the head and the head at least VACANT_AWAY_MM from that park, so
    that the window shows the dock with nothing in it or in front of it;
    for a tool whose park is in front of its dock). The tool needs its
    "park" and "window" in the config already. Refused, with nothing
    written, unless the printer is idle with the head where the state puts
    it and the firmware's tool agrees with the state (none selected for
    "empty", this tool for the other two): a reference taken of the wrong
    state would make the check pass what it should stop. When references
    exist already and they read the frame as another state, that is refused
    too unless ``force``. The whole frame goes to ``frames_dir`` (the parts folder: it
    can show the room), only the crop into the repo.
    Returns {"written", "frame", "was", "window"}; raises ValueError with the reason otherwise.
    """
    if state not in STATES:
        raise ValueError(f"state is 'empty', 'with_tool' or 'vacant', not {state!r}")
    t = tool_cfg(cfg, tool)
    if not t:
        raise ValueError(f"T{tool} has no \"park\" and \"window\" in {os.path.join(cfg.get('_dir', ''), 'tool_check.json')}: "
                         "write them there first (the park is where the tool's pick-up macros end; the window is in "
                         "full-sensor pixels and holds the dock and the head at that park)")
    st = d.status()
    if st["status"] != "idle":
        raise ValueError(f"the printer is '{st['status']}', not idle")
    have, want = st.get("current_tool"), (-1 if state == "empty" else tool)
    if (have if have is not None else -1) != want:
        raise ValueError(f"the firmware's tool is {have}, and a reference of '{state}' needs "
                         + ("no tool selected and the head bare" if state == "empty" else
                            f"T{tool} selected and on the head"))
    axes = d.model("move.axes", "d99vn")
    if unhomed(axes):
        raise ValueError(f"{' and '.join(unhomed(axes))} not homed: the motors have been off and the head may have been "
                         "moved by hand, so the position the firmware gives cannot place it. Home first")
    ok, pos = at_park(axes, t["park"], float(cfg.get("park_tol_mm", PARK_TOL_MM)))
    if state == "vacant":
        if pos[0] is None or pos[1] is None or at_park(axes, t["park"], VACANT_AWAY_MM)[0]:
            raise ValueError(f"the head is at X{pos[0]} Y{pos[1]}, within {VACANT_AWAY_MM:g} mm of T{tool}'s park "
                             f"X{t['park'][0]:g} Y{t['park'][1]:g}: take it away from the dock (the reference shows "
                             "the dock with nothing in it and nothing in front of it)")
    elif not ok:
        raise ValueError(f"the head is at X{pos[0]} Y{pos[1]}, not at T{tool}'s park X{t['park'][0]:g} Y{t['park'][1]:g}: "
                         "put it there (the reference shows the dock and the head as they stand after a pick-up)")
    frame = look(cfg, say=say)
    ds = int(cfg.get("downscale", 2))
    view = dict(FULL_VIEW, **(cfg.get("view") or {}))
    x, y, w, h = t["window"]
    x0, y0 = (x - view["crop_xpos_cam1"]) // ds, (y - view["crop_ypos_cam1"]) // ds
    crop = frame[y0:y0 + h // ds, x0:x0 + w // ds]
    if crop.shape[:2] != (h // ds, w // ds):
        raise ValueError(f"T{tool}'s window {t['window']} does not lie inside the frame ({frame.shape[1]}x{frame.shape[0]})")
    was = None
    if state == "vacant":
        if load_refs(cfg, tool) is not None and dock_rect_of(t):
            was = dock_state(cfg, tool, frame)[0]
            if was == "docked" and not force:
                raise ValueError(f"the references T{tool} has now read its dock as occupied in this frame: look at "
                                 "the machine; nothing was written (--force to write it all the same)")
    elif load_refs(cfg, tool) is not None:
        was = judge_frame(cfg, tool, frame)[0]
        if was not in (state, "uncertain") and not force:
            raise ValueError(f"the references T{tool} has now read this frame as '{was}', not '{state}': look at the "
                             "machine; nothing was written (force=True, or --force, to write it all the same)")
    out = reference_path(cfg, tool, state)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    cv2.imwrite(out, crop)
    kept = None
    if frames_dir:
        os.makedirs(frames_dir, exist_ok=True)
        kept = os.path.join(frames_dir, f"reference_{time.strftime('%Y%m%d_%H%M%S')}_T{tool}_{state}.jpg")
        cv2.imwrite(kept, frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
    say(f"reference: {out} ({crop.shape[1]}x{crop.shape[0]}) for T{tool} '{state}'"
        + (f"; the references it replaces read the frame as '{was}'" if was else "; T{0} had none".format(tool))
        + (f"; whole frame {kept}" if kept else ""))
    return {"written": out, "frame": kept, "was": was, "window": t["window"]}


def record(out_dir, verdict):
    with open(os.path.join(out_dir, RECORD), "a", encoding="utf-8") as f:
        f.write(json.dumps(verdict) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("judge", "look", "reference"))
    ap.add_argument("target", help="judge: a frame taken as the config says (the whole sensor, downscaled); "
                                   "look, reference: the printer's host")
    ap.add_argument("--tool", type=int, default=2)
    ap.add_argument("--state", choices=tuple(STATES), help="reference: which of the pictures to take")
    ap.add_argument("--force", action="store_true",
                    help="reference: write it although the present references read the frame as the other state")
    ap.add_argument("--frames", help="look, reference: where the whole frame is kept "
                                     "(default <parts>/tool_guard/: never the repo, a whole frame can show the room)")
    ap.add_argument("--config", default=CONFIG)
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    if a.action == "judge":
        if not checked(cfg, a.tool):
            print(f"T{a.tool} has no entry or no references in {a.config}")
            return 2
        frame = cv2.imread(a.target)
        if frame is None:
            print(f"{a.target} is not an image")
            return 2
        state, details = judge_frame(cfg, a.tool, frame)
        print(json.dumps({"tool": a.tool, "state": state,
                          "details": {k: [v, round(de, 2), round(dt, 2)] for k, (v, de, dt) in details.items()}}))
        return 0 if state == "with_tool" else 1
    import duet
    import part
    frames = a.frames or os.path.join(part.PARTS_DIR, "tool_guard")
    d = duet.Duet(a.target)
    d.connect()
    try:
        if a.action == "look":
            v = check_dropoff(d, cfg, a.tool, frames, print)
            print(json.dumps(v))
            return 0 if v["state"] in ("in_dock", "on_head") else 1
        if not a.state:
            print("reference: say which picture, --state empty (the tool in its dock, the head bare at the tool's "
                  "park), --state with_tool (the tool on the head at its park) or --state vacant (the tool on the "
                  "head and the head well away, for a tool whose park is in front of its dock)")
            return 2
        try:
            take_reference(d, cfg, a.tool, a.state, frames_dir=frames, force=a.force)
        except ValueError as e:
            print(f"reference: {e}; nothing was written")
            return 2
        return 0
    finally:
        d.disconnect()


if __name__ == "__main__":
    sys.exit(main())
