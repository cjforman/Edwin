"""Scratch: put the guarded homey.g on the Duet, keeping the old one on the card, with nothing left half done.

  python put_homey.py LIVE_DIR DRAFT_DIR

1. the printer must be idle and 0:/sys/homey.g must still be the file read on 2026-12-06;
2. the old file is written to the card again as 0:/sys/homey_before_20261212.g and read back;
3. the new file is written as 0:/sys/homey_new_20261212.g and read back;
4. only then is it moved onto 0:/sys/homey.g (rr_move, replacing it), and homey.g is read back.
A failure before step 4 leaves homey.g as it was. No G-code is sent.
"""
import http.client
import json
import os
import sys
import time
import urllib.parse
import zlib

sys.path.insert(0, "D:/Source/Edwin")
import duet  # noqa: E402

live_dir, draft_dir = sys.argv[1:3]
old = open(os.path.join(live_dir, "homey.g"), "rb").read()
new = open(os.path.join(draft_dir, "homey.g"), "rb").read()
assert duet.PARK_GUARD.encode() in new and duet.PARK_GUARD.encode() not in old


def put(d, remote, data):
    """One rr_upload of ``data`` to ``remote``; raises unless the Duet says err 0 and reads back the same bytes."""
    crc = format(zlib.crc32(data) & 0xFFFFFFFF, "08x")
    query = urllib.parse.urlencode({"name": remote, "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "crc32": crc},
                                   safe=":/")
    conn = http.client.HTTPConnection(d.host, timeout=30)
    try:
        conn.request("POST", "/rr_upload?" + query, body=data, headers={
            "X-Session-Key": str(d.session_key), "Content-Type": "application/octet-stream",
            "Content-Length": str(len(data)), "Connection": "keep-alive"})
        r = conn.getresponse()
        reply = r.read().decode("utf-8", "replace")
    finally:
        conn.close()
    if r.status != 200 or json.loads(reply or "{}").get("err", 0) != 0:
        raise SystemExit(f"upload of {remote} refused: {r.status} {reply[:120]}")
    back = d.download(remote)
    if back != data:
        raise SystemExit(f"{remote} read back differs from what was sent ({len(back)} against {len(data)} bytes)")
    print(f"written and read back the same: {remote} ({len(data)} bytes, crc32 {crc})")


d = duet.Duet("192.168.1.14")
d.connect()
try:
    status = d.model("state.status", "")
    if status != "idle":
        raise SystemExit(f"printer is {status}, not idle: nothing written")
    if d.download("0:/sys/homey.g") != old:
        raise SystemExit("0:/sys/homey.g is no longer the file read on 2026-12-06: nothing written")
    put(d, "0:/sys/homey_before_20261212.g", old)
    put(d, "0:/sys/homey_new_20261212.g", new)
    r = d._request("/rr_move", {"old": "0:/sys/homey_new_20261212.g", "new": "0:/sys/homey.g",
                                "deleteexisting": "yes"}, idempotent=False)
    print("rr_move onto 0:/sys/homey.g:", r)
    now = d.download("0:/sys/homey.g")
    print("0:/sys/homey.g now:", len(now), "bytes;", "IS the guarded file" if now == new else
          ("is still the OLD file" if now == old else "is NEITHER file"))
    print("left over 0:/sys/homey_new_20261212.g:", d.fileinfo("0:/sys/homey_new_20261212.g").get("err") == 0)
    print("Edwin's check, park_guarded(2):", d.park_guarded(2), "| park_guarded(1):", d.park_guarded(1))
    print("status:", d.model("state.status", ""))
finally:
    d.disconnect()
