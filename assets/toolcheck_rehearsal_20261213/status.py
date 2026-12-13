"""Read-only: the printer's state before the pick-up rehearsal. Sends no G-code."""
import json
import sys

sys.path.insert(0, r"D:\Source\Edwin")
import duet

d = duet.Duet("192.168.1.14")
d.connect()
try:
    st = d.model("state", "d3vn")
    print("status", st.get("status"), "currentTool", st.get("currentTool"), "upTime", st.get("upTime"))
    print("messageBox", json.dumps(st.get("messageBox")))
    axes = d.model("move.axes", "d99vn")
    for a in axes:
        a = a or {}
        print(" axis", a.get("letter"), "machine", a.get("machinePosition"), "user", a.get("userPosition"),
              "homed", a.get("homed"))
    heat = d.model("heat.heaters", "d99vn")
    for i, h in enumerate(h for h in heat):
        h = h or {}
        print(" heater", i, "state", h.get("state"), "current", h.get("current"), "active", h.get("active"),
              "standby", h.get("standby"))
    tools = d.model("tools", "d99vn")
    for t in tools:
        t = t or {}
        print(" tool", t.get("number"), t.get("name"), "state", t.get("state"), "heaters", t.get("heaters"),
              "active", t.get("active"), "standby", t.get("standby"), "offsets", t.get("offsets"))
    g = d.model("global", "d99vn")
    print("globals", json.dumps(g))
    job = d.model("job", "d2vn")
    print("job file", (job.get("file") or {}).get("fileName"), "lastFileName", job.get("lastFileName"))
    for name in ("tpre1.g", "tpost1.g", "tfree1.g", "tpre2.g", "tpost2.g", "tfree2.g", "tpre3.g", "tpost3.g",
                 "tfree3.g", "stop.g", "cancel.g", "pause.g", "resume.g"):
        try:
            txt = d.download("0:/sys/" + name)
            if isinstance(txt, bytes):
                txt = txt.decode("utf-8", "replace")
            print("=====", name, len(txt))
            print(txt)
        except Exception as e:
            print("=====", name, "NOT THERE", type(e).__name__, str(e)[:80])
finally:
    d.disconnect()
