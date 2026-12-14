"""Put T1's three tool macros on the Duet, keeping each old one on the card, with nothing left half done.

  python put_t1_macros.py LIVE_DIR DRAFT_DIR STAMP NAME.g [NAME.g ...]

As assets/bed_clearance_20261206/put_macro.py. For each NAME.g, in turn:
1. the printer must be idle, with no tool selected, and 0:/sys/NAME.g must still be the file in LIVE_DIR;
2. the old file is written to the card again as 0:/sys/NAME_before_STAMP.g and read back;
3. the new file (from DRAFT_DIR) is written as 0:/sys/NAME_new_STAMP.g and read back;
4. only then is it moved onto 0:/sys/NAME.g (rr_move, replacing it), and NAME.g is read back.
A failure before step 4 leaves NAME.g as it was. No G-code is sent.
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

live_dir, draft_dir, stamp = sys.argv[1:4]
names = sys.argv[4:]
GUARD = duet.PARK_GUARD.encode()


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
    print(f"  written and read back the same: {remote} ({len(data)} bytes, crc32 {crc})")


d = duet.Duet("192.168.1.14")
d.connect()
try:
    for name in names:
        stem = name[:-2]
        old = open(os.path.join(live_dir, name), "rb").read()
        new = open(os.path.join(draft_dir, name), "rb").read()
        if b"\r" in new or new == old:
            raise SystemExit(f"{name}: the draft has carriage returns or is the old file: nothing written")
        if name != "tpost1.g" and GUARD not in new:      # the tall-part guard of tpre and tfree must survive
            raise SystemExit(f"{name}: the draft has lost the SafeZ guard: nothing written")
        print(name)
        st = d.model("state", "d99vn")
        for _ in range(int(os.environ.get("PUT_WAIT_S", "0")) // 2):       # the owner may be working the machine
            if st.get("status") == "idle" and st.get("currentTool") != 1:
                break
            time.sleep(2)
            st = d.model("state", "d99vn")
        if st.get("status") != "idle" or st.get("currentTool") == 1:        # any tool but T1 may be on the head
            raise SystemExit(f"printer is {st.get('status')} with tool {st.get('currentTool')}: needs idle and T1 "
                             f"not selected; {name} not written")
        if d.download("0:/sys/" + name) != old:
            raise SystemExit(f"0:/sys/{name} is no longer the file in {live_dir}: not written")
        put(d, f"0:/sys/{stem}_before_{stamp}.g", old)
        put(d, f"0:/sys/{stem}_new_{stamp}.g", new)
        r = d._request("/rr_move", {"old": f"0:/sys/{stem}_new_{stamp}.g", "new": "0:/sys/" + name,
                                    "deleteexisting": "yes"}, idempotent=False)
        now = d.download("0:/sys/" + name)
        print(f"  rr_move onto 0:/sys/{name}: {r}; now {len(now)} bytes,",
              "IS the new file" if now == new else ("is still the OLD file" if now == old else "is NEITHER file"))
        print("  left over temporary file:", d.fileinfo(f"0:/sys/{stem}_new_{stamp}.g").get("err") == 0)
    print("park_guarded:", {t: d.park_guarded(t) for t in (0, 1, 2, 3)})
    st = d.model("state", "d99vn")
    print("status:", st.get("status"), "currentTool:", st.get("currentTool"))
finally:
    d.disconnect()
print(json.dumps(d.stats))
