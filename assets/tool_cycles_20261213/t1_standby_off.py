import sys, time
sys.path.insert(0, "D:/Source/Edwin")
import duet
d = duet.Duet("192.168.1.14"); d.connect()
try:
    print("SENT G10 P1 R0 S0", repr(d.gcode("G10 P1 R0 S0", wait_reply=1.0)))
    time.sleep(1)
    h = d.model("heat.heaters", "d99vn")[2]
    t = [t for t in d.model("tools", "d99vn") if t and t.get("number") == 1][0]
    print("heater 2:", h.get("state"), h.get("current"), "active", h.get("active"), "standby", h.get("standby"), "| T1 active", t.get("active"), "standby", t.get("standby"))
finally:
    d.disconnect()
