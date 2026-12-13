"""Scratch: read-only look at the Duet before the handshake dry test. Sends no G-code."""
import json
import sys

sys.path.insert(0, "D:/Source/Edwin")
import duet  # noqa: E402

d = duet.Duet("192.168.1.14")
d.connect()
try:
    st = d.model("state", "d99vn")
    print("status", st.get("status"), "| currentTool", st.get("currentTool"), "| upTime", st.get("upTime"),
          "| msUpTime", st.get("msUpTime"))
    job = d.model("job", "d99vn")
    print("job file", (job.get("file") or {}).get("fileName"), "| lastFileName", job.get("lastFileName"))
    print("heaters", [(h.get("current"), h.get("active"), h.get("state")) for h in d.model("heat.heaters", "d99vn") if h])
    print("homed", [a.get("homed") for a in d.model("move.axes", "d99vn")])
    print("globals", json.dumps(d.model("global", "d99vn")))
    boards = d.model("boards", "d99vn")
    print("firmware", [(b.get("shortName"), b.get("firmwareVersion")) for b in boards])
    names = [f["name"] for f in d.filelist("0:/sys")] if hasattr(d, "filelist") else []
    print("sys files with stop/cancel/pause:", [n for n in names if any(k in n for k in ("stop", "cancel", "pause", "resume"))])
finally:
    d.disconnect()
