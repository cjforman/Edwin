"""Scratch: stands in for timelapse.py with a picture that comes LATE seconds after the job's signal.

Polls the Duet's globals ten times a second; when global.frameAt goes up it waits LATE seconds (the request
that timed out and was sent again, on teeth_collars' second print), reads whether the job still holds the
head (frameLeft behind), and then tells the job (frameShot). Stops when the job has been idle for 5 s.
  python slow.py LATE_S
"""
import sys
import time

sys.path.insert(0, "D:/Source/Edwin")
import duet  # noqa: E402
import timelapse  # noqa: E402
import toolchanger as tc  # noqa: E402

late = float(sys.argv[1])
d = duet.Duet("192.168.1.14", timeout=timelapse.PARK_TIMEOUT)
d.connect()
last, seen, idle_since = None, False, None
try:
    while True:
        g = d.model("global", "d99vn")
        arrived, last = timelapse.park_signal(g, last)
        if arrived:
            t0 = time.time()
            time.sleep(late)
            left = (d.model("global", "d99vn", retries=1) or {}).get(tc.FRAME_LEFT_GLOBAL)
            d.set_existing_global(tc.FRAME_SHOT_GLOBAL, last)
            print(f"park {last}: answered {time.time() - t0:.2f} s after the signal; head still held then: {left < last}",
                  flush=True)
        status = d.model("state.status", "")
        seen = seen or status == "processing"
        idle_since = None if status == "processing" else (idle_since or time.time())
        if seen and idle_since and time.time() - idle_since > 5:
            break
        if not seen and idle_since and time.time() - idle_since > 90:
            break
        time.sleep(0.1)
finally:
    d.disconnect()
