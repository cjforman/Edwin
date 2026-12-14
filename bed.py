"""Is the build plate clear?  A Jetson camera 1 picture of the bed against a
reference picture taken when the bed was known to be empty.

The printer is homed first (the head parks at X150 Y-49, out of the bed
area), camera 1 is set to the print view (cam1_print_view.json: crop, exposure,
gain and frame rate, the same settings the timelapse uses; the room or
flood light must be on, since Edwin does not use the read ring), one frame is grabbed and SymbolicTM's camera
settings are restored. The frame and the reference are compared inside
the bed polygon (calib/cam1_bed_mask.json, in crop pixels): grey, shrunk,
blurred, each normalised to zero mean and unit spread so a change of
lighting cancels, and the fraction of bed pixels that differ by more than
one spread is the score. A change of light alone scores about zero; a
30 mm cube covers about 6% of the bed area in this view, so the threshold
is 0.03 until a real calibration (the Jetson was off when this was
written on 2026-10-29) says otherwise.

  python bed.py reference HOST       take the empty-bed reference (bed EMPTY, printer homed and idle, no tool):
                                     the head goes to the back-left park, the bed to SafeZ, and the pose is
                                     written beside the picture (calib/cam1_bed_empty.json)
  python bed.py snapshot [OUT.jpg]   one picture of the bed
  python bed.py check [IMG.jpg]      score a picture (or a fresh one) against the reference
"""
import json
import os
import sys
import time

import cv2
import numpy as np

from timelapse import split_view

HERE = os.path.dirname(os.path.abspath(__file__))
CALIB = os.path.join(HERE, "calib")
REFERENCE = os.path.join(CALIB, "cam1_bed_empty.jpg")
MASK = os.path.join(CALIB, "cam1_bed_mask.json")
VIEW = os.path.join(HERE, "cam1_print_view.json")
BASE = os.path.join(HERE, "imagingParams_symbolictm.json")
THRESHOLD = 0.03   # fraction of bed pixels that differ; see the docstring
SIZE = (400, 300)  # comparison resolution
VIEW_WAIT = 90.0   # s: how long snapshot waits for a frame of the view (a camera server that is restarting)


def snapshot(out, view_path=VIEW, base_path=BASE):
    """Grab one frame of the bed from camera 1 into `out` (jpg) and restore the camera settings.

    The frame is one of the view's size, or jetson_cam.WrongView is
    raised and nothing is written: the camera server's "ok" to the view
    does not show that it is in force (jetson_cam.set_view), and a frame of
    SymbolicTM's own crop shows the wall above the bed, not the bed.
    """
    import jetson_cam
    with open(base_path) as f:
        base = json.load(f)
    with open(view_path) as f:
        view = json.load(f)
    params, led = split_view(view)
    cam = jetson_cam.JetsonCam(cam=1, timeout_s=30)
    img = None
    try:
        # the view, and a frame that shows it (asked for twice: a dead puller elsewhere steals alternate
        # frames); led is None with the standard view: no ring
        _, img = cam.set_view(dict(base, **params), led=led, wait_s=VIEW_WAIT)["frame"]
    finally:
        try:
            if led:
                cam.light({"off": True})
        except Exception:
            pass
        try:
            cam.update(base)
        except Exception:
            if img is not None:  # with no frame, the error that says why there is none is the one to raise
                raise
        finally:
            cam.close()
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    cv2.imwrite(out, img)
    return out


POSE_FILE = os.path.join(CALIB, "cam1_bed_empty.json")
# Where the machine stands for a picture of the bed: the head at the timelapse's back-left park, where neither
# it nor the gantry is in the picture. At the home park (X150 Y-49) the gantry's rail crosses the bed in this
# view and hides a third of it (seen 2026-12-13), so a picture taken straight after a home shows the rail.
POSE_XY = (-10.0, 150.0)
POSE_TOL_MM = 1.0


def machine_pos(d):
    """{"X", "Y", "Z"} machine positions from the Duet; None for an axis it does not give."""
    pos = {a.get("letter"): a.get("machinePosition") for a in d.model("move.axes", "d99vn") or [] if a}
    return {k: pos.get(k) for k in "XYZ"}


def to_pose(d, say=print, timeout=60.0, sleep=time.sleep):
    """Send the head to the bed picture's park (X and Y only; the bed is not moved) and return machine_pos.

    Only on an idle, homed printer; otherwise ValueError says why and nothing is sent.
    """
    st = d.status()
    if st["status"] != "idle":
        raise ValueError(f"the printer is '{st['status']}', not idle")
    if not all(st["homed"].get(a) for a in "XYZ"):
        raise ValueError(f"the printer is not homed ({st['homed']})")
    pos = machine_pos(d)
    if all(pos[a] is not None and abs(pos[a] - want) <= POSE_TOL_MM for a, want in zip("XY", POSE_XY)):
        return pos
    say(f"bed picture: the head goes to machine X{POSE_XY[0]:g} Y{POSE_XY[1]:g}, out of the camera's view of the bed")
    d.gcode("G90", wait_reply=0.5)
    d.gcode(f"G53 G1 X{POSE_XY[0]:g} Y{POSE_XY[1]:g} F6000", wait_reply=0.5)
    t0 = time.time()
    while time.time() - t0 < timeout:
        pos = machine_pos(d)
        there = all(pos[a] is None or abs(pos[a] - want) <= POSE_TOL_MM for a, want in zip("XY", POSE_XY))
        if there and d.status()["status"] == "idle":
            return pos
        sleep(1.0)
    raise ValueError(f"the head did not reach the bed picture's park within {timeout:g} s (it is at {pos})")


def reference_pose(path=POSE_FILE):
    """The machine position the empty-bed reference was taken at ({"X", "Y", "Z"}), or None when it is not recorded."""
    try:
        with open(path) as f:
            return json.load(f).get("machine")
    except (OSError, ValueError):
        return None


def pose_differs(pos, ref=None, tol=POSE_TOL_MM):
    """Why a picture taken at ``pos`` cannot be compared with the reference, or None when it can.

    The camera sees the bed from the side, so a bed 50 mm lower is a
    different picture: one taken at another height, or with the head
    elsewhere, says nothing about what is on the bed.
    """
    ref = reference_pose() if ref is None else ref
    if not ref:
        return None                                    # an old reference without a pose: compared as before
    for a in "XYZ":
        if pos.get(a) is None or ref.get(a) is None:
            continue
        if abs(pos[a] - ref[a]) > tol:
            return (f"the machine is at {a}{pos[a]:g} and the empty-bed reference was taken at {a}{ref[a]:g}"
                    + (": the bed is lower than it was for the reference (a tall part on it, or lowered by hand), "
                       "and Edwin does not raise a bed it has not seen empty" if a == "Z" and pos[a] > ref[a] else ""))
    return None


def take_reference(d, say=print, out=REFERENCE, pose_file=POSE_FILE):
    """The empty-bed reference, on the owner's word that the bed is empty: pose, picture, and the pose written down.

    The head goes to the bed picture's park and the bed to the Duet's SafeZ,
    where a job leaves it and a home puts it; this is the one place where
    Edwin raises the bed for a picture, because the bed was said to be empty.
    """
    pos = to_pose(d, say)
    safe_z = float((d.model("global", "d99vn") or {}).get("SafeZ", 65.0))
    if pos["Z"] is not None and abs(pos["Z"] - safe_z) > 0.05:
        say(f"bed reference: the bed goes from machine Z{pos['Z']:g} to SafeZ, Z{safe_z:g}")
        d.gcode(f"G53 G1 Z{safe_z:g} F1200", wait_reply=0.5)
        t0 = time.time()
        while time.time() - t0 < 120:
            pos = machine_pos(d)
            if (pos["Z"] is None or abs(pos["Z"] - safe_z) <= 0.05) and d.status()["status"] == "idle":
                break
            time.sleep(1.0)
        else:
            raise ValueError(f"the bed did not reach Z{safe_z:g} (it is at {pos})")
    time.sleep(1.5)                                    # the gantry has stopped ringing
    snapshot(out)
    with open(pose_file, "w") as f:
        json.dump({"machine": pos, "taken": time.strftime("%Y-%m-%d %H:%M:%S"),
                   "view": os.path.basename(VIEW), "picture": os.path.basename(out)}, f, indent=1)
    say(f"bed reference: {out}, taken at machine X{pos['X']:g} Y{pos['Y']:g} Z{pos['Z']:g} ({pose_file})")
    return out, pos


def load_mask(shape, path=MASK):
    """uint8 mask of the bed area in an image of `shape`; the lower 55% when there is no polygon file."""
    h, w = shape[:2]
    m = np.zeros((h, w), np.uint8)
    if os.path.exists(path):
        with open(path) as f:
            poly = np.array(json.load(f)["polygon"], np.int32)
        cv2.fillPoly(m, [poly], 255)
    else:
        m[int(0.45 * h):, :] = 255
    return m


def _prep(img):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    g = cv2.GaussianBlur(cv2.resize(g, SIZE), (7, 7), 0).astype(np.float32)
    return (g - g.mean()) / (g.std() + 1e-6)


def score(img, ref, mask=None):
    """Fraction of bed pixels where the normalised pictures differ by more than one spread."""
    diff = np.abs(_prep(img) - _prep(ref))
    if mask is None:
        mask = load_mask(img.shape, path="")
    m = cv2.resize(mask, SIZE, interpolation=cv2.INTER_NEAREST) > 0
    return float((diff[m] > 1.0).mean()) if m.any() else 0.0


def check(img_path, ref_path=REFERENCE, mask_path=MASK, threshold=THRESHOLD):
    """Score `img_path` against the reference. Raises FileNotFoundError without a reference."""
    if not os.path.exists(ref_path):
        raise FileNotFoundError(f"no empty-bed reference at {ref_path}; take one with 'python bed.py reference'")
    img, ref = cv2.imread(img_path), cv2.imread(ref_path)
    if img is None or ref is None:
        raise ValueError(f"cannot read {img_path if img is None else ref_path}")
    if img.shape != ref.shape:
        img = cv2.resize(img, (ref.shape[1], ref.shape[0]))
    s = score(img, ref, load_mask(ref.shape, mask_path))
    return {"score": round(s, 4), "threshold": threshold, "clear": s <= threshold,
            "picture": img_path, "reference": ref_path}


def main(argv=None):
    a = argv if argv is not None else sys.argv[1:]
    if not a or a[0] not in ("reference", "snapshot", "check"):
        print(__doc__)
        return 2
    if a[0] == "reference":
        if len(a) < 2:
            print("reference: say which printer (python bed.py reference HOST): the head has to stand at the bed "
                  "picture's park and the bed at SafeZ, and the pose is written down beside the picture")
            return 2
        import duet
        d = duet.Duet(a[1])
        d.connect()
        try:
            st = d.status()
            if st.get("current_tool") not in (None, -1):
                print(f"reference: T{st['current_tool']} is selected; park it first")
                return 2
            take_reference(d)
        except ValueError as e:
            print(f"reference: {e}; nothing was written")
            return 2
        finally:
            d.disconnect()
        return 0
    if a[0] == "snapshot":
        out = a[1] if len(a) > 1 else f"bed_{time.strftime('%Y%m%d_%H%M%S')}.jpg"
        print("snapshot:", snapshot(out))
        return 0
    img = a[1] if len(a) > 1 else snapshot(f"bed_{time.strftime('%Y%m%d_%H%M%S')}.jpg")
    r = check(img)
    print(json.dumps(r))
    return 0 if r["clear"] else 1


if __name__ == "__main__":
    sys.exit(main())
