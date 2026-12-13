"""Read-only: the home and coupler macros on the Duet. Sends no G-code. config.g is read in
memory and only its lines about the coupler, C axis and globals are printed (it names the network)."""
import sys

sys.path.insert(0, r"D:\Source\Edwin")
import duet

d = duet.Duet("192.168.1.14")
d.connect()


def get(path):
    t = d.download(path)
    return t.decode("utf-8", "replace") if isinstance(t, bytes) else t


try:
    for name in ("0:/sys/homeall.g", "0:/sys/homec.g", "0:/sys/homex.g", "0:/sys/homey.g",
                 "0:/macros/Coupler - Unlock", "0:/macros/Coupler - Lock"):
        try:
            print("=====", name)
            print(get(name))
        except Exception as e:
            print("NOT READ", type(e).__name__, str(e)[:100])
    print("===== 0:/sys/config.g (coupler, C axis and global lines only)")
    for i, line in enumerate(get("0:/sys/config.g").splitlines(), 1):
        low = line.lower()
        if "m587" in low or "m552" in low or "m551" in low or "m550" in low:
            continue
        if any(k in low for k in ("global", "coupler", "unlock", " c", "m584", "m906", "m913", "m915", "m574", "m208",
                                  "m92", "m566", "m203", "m201")):
            print("%4d  %s" % (i, line))
    print("===== 0:/sys listing")
    for f in d.filelist("0:/sys"):
        print("  ", f.get("name"), f.get("size"), f.get("date"))
    print("===== 0:/macros listing")
    for f in d.filelist("0:/macros"):
        print("  ", f.get("name"), f.get("size"), f.get("date"))
finally:
    d.disconnect()
