import sys
sys.path.insert(0, "D:/Source/Edwin")
import duet
d = duet.Duet("192.168.1.14"); d.connect()
try:
    code = "echo move.axes[0].machinePosition, move.axes[0].machinePosition > 200"
    print("SENT", code, "->", repr(d.gcode(code, wait_reply=1.5)))
finally:
    d.disconnect()
