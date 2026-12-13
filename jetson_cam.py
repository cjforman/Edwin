"""Read-only frame grabs from the SymbolicTM Jetson camera server.

grab() sends only ping / capture / get_frame / frame_received. update()
rewrites ALL the Jetson's camera parameters and reopens both cameras
(SymbolicTM's CamClient sends one on connect too), so it is used only to
set the print view from SymbolicTM's own settings and to put them back.
light() drives the NeoPixel read ring ("light" command); the ring stays as
last commanded until told off, so whoever lights it turns it off again.
Default camera is 1: camera 0 belongs to SymbolicTM.

Caveat: the server PUSHes frames round-robin to every connected PULL
socket, so don't run this while a SymbolicTM session is also connected.
A client killed without close() counts as connected until the Jetson
notices the dead TCP peer (about twenty minutes on 2026-10-29), and every
other frame goes to it meanwhile; grab() then times out, so retry once.

The reply to an update proves nothing about the view. The server answers
"ok" BEFORE it reopens the cameras, and it runs under systemd with
Restart=always and its own imagingParams.json (SymbolicTM's settings:
camera 1 is 1500 x 500). When the reopening fails (Argus), the server
dies, comes back about 30 s later with its own settings, ZeroMQ connects
again without a word, and every frame after that is SymbolicTM's crop.
That is how spool_holder's whole timelapse was lost on 2026-12-06: the
bed check's restore crashed nvargus-daemon, the timelapse's update, sent
30 s later and answered "ok", killed the server, and all 433 frames are
1500 x 500. The only proof of a view is a frame of its size, so
set_view() takes one, and every caller that needs a view checks the size
of what it gets (view_size, frame_size).
"""
import json
import time

import cv2
import numpy as np
import zmq

JETSON_IP = "192.168.56.102"
CMD_PORT = 5556
IMG_PORT = 5555
# s: how long set_view keeps trying. A server that died on the update is ready again some 30 s later
# (47 s after a boot), and the view then has to be sent once more.
VIEW_WAIT_S = 120.0
VIEW_RETRY_S = 5.0  # s between tries


class WrongView(RuntimeError):
    """The camera does not give the view that was asked for."""


def view_size(params, cam=1):
    """(width, height) of the frames camera ``cam`` gives with these camserver parameters: its crop."""
    return int(params[f"crop_width_cam{cam}"]), int(params[f"crop_height_cam{cam}"])


def frame_size(img):
    """(width, height) of a frame from grab()."""
    return int(img.shape[1]), int(img.shape[0])


class JetsonCam:
    def __init__(self, ip=JETSON_IP, cam=1, timeout_s=15.0):
        self.cam = int(cam)
        self.timeout_s = timeout_s
        self.ctx = zmq.Context.instance()
        self.ip = ip
        self._open_cmd()
        self.pull = self.ctx.socket(zmq.PULL)
        self.pull.setsockopt(zmq.LINGER, 0)
        self.pull.connect(f"tcp://{ip}:{IMG_PORT}")

    def _open_cmd(self):
        self.cmd = self.ctx.socket(zmq.REQ)
        self.cmd.setsockopt(zmq.LINGER, 0)
        self.cmd.connect(f"tcp://{self.ip}:{CMD_PORT}")

    def _send(self, payload, timeout_ms=10000):
        self.cmd.send_string(json.dumps(payload))
        if self.cmd.poll(timeout_ms) == 0:
            # a REQ socket is stuck after a lost reply: rebuild it
            self.cmd.close(0)
            self._open_cmd()
            raise TimeoutError(f"no reply to {payload.get('cmd')}")
        return json.loads(self.cmd.recv_string())

    def grab(self, led=None, off_after=True, on_ack=None, downscale=None):
        """Return (frame_name, image) from this camera; image is an HxWxC uint8 array.

        The server answers the capture request only once it has read the
        frame from the camera (cam_server.do_capture), so that reply is the
        acknowledgement that the picture exists; the picture itself comes
        over afterwards (about half a second). ``on_ack`` is called at the
        reply, for a caller that needs to know when the scene may move again.

        With `led` (a ring block such as {"lit": 12, "level": 1.0, "rgb":
        [255, 255, 255]}) the capture request carries it: the server lights
        the ring, settles 0.6 s, flushes the stale frames and then captures,
        and the ring is switched off again after the frame (off_after), so
        it is lit for about two seconds per shot.

        With ``downscale`` (an integer above 1) the server shrinks the frame
        by that factor before sending it (cam_server.do_capture, INTER_AREA):
        a frame of the whole sensor is 24 MB raw, a half-size one 6 MB.

        The server sends either [name, png] or [name, meta, raw] where meta
        gives dtype and shape of the raw pixel buffer.
        """
        req_id = int(time.time() * 1000)
        self._send({"cmd": "ping", "id": req_id}, 3000)
        capture = {"cmd": "capture", "cam": self.cam, "id": req_id}
        if led:
            capture["led"] = led
        if downscale and int(downscale) > 1:
            capture["downscale"] = int(downscale)
        ack = self._send(capture)
        if not ack.get("ok"):
            raise RuntimeError(f"capture failed: {ack}")
        if on_ack:
            on_ack()
        name = ack["frame_name"]
        self._send({"cmd": "get_frame", "frame_name": name, "id": req_id})
        deadline = time.time() + self.timeout_s
        img = None
        while time.time() < deadline and img is None:
            if self.pull.poll(1000):
                parts = self.pull.recv_multipart()
                if json.loads(parts[0].decode("utf-8")) != name:
                    continue
                if len(parts) == 3:
                    meta = json.loads(parts[1].decode("utf-8"))
                    img = np.frombuffer(parts[2], dtype=meta["dtype"]).reshape(meta["shape"])
                else:
                    img = cv2.imdecode(np.frombuffer(parts[1], np.uint8), cv2.IMREAD_COLOR)
        self._send({"cmd": "frame_received", "frame_name": name, "id": req_id})
        if led and off_after:
            self.light({"off": True})
        if img is None:
            raise TimeoutError(f"frame {name} never arrived")
        return name, img

    def light(self, led):
        """Set the read ring: {"lit": 12, "level": 1.0, "rgb": [255, 255, 255]} or {"off": True}.

        The Jetson writes to the ring's box over serial and reads nothing
        back, so "ok" means the command was sent, not that the ring lit
        (its power switch is separate). A repeat of the last command is
        skipped server-side, so send off then on after a power cycle.
        """
        ack = self._send({"cmd": "light", "led": led, "id": int(time.time() * 1000)}, 10000)
        if not ack.get("ok"):
            raise RuntimeError(f"light refused: {ack.get('led_error') or ack}")
        return ack.get("led_state")

    def update(self, params):
        """Replace ALL camserver parameters (it reopens both cameras).

        Only for changing camera 1's crop, starting from SymbolicTM's own
        settings (imagingParams_symbolictm.json); sending those again puts
        them back. The "ok" comes before the cameras are reopened and says
        nothing about the result: use set_view() when the view matters.
        """
        ack = self._send({"cmd": "update", "params": params, "id": int(time.time() * 1000)}, 15000)
        if not ack.get("ok"):
            raise RuntimeError(f"update refused: {ack}")
        time.sleep(3.0)  # cameras reopen after the ack
        return ack

    def set_view(self, params, led=None, wait_s=VIEW_WAIT_S, retry_s=VIEW_RETRY_S, say=None, downscale=1):
        """update(params), and proof that it is in force: a frame of the size the parameters ask for.

        Returns {"frame": (name, image), "size": (width, height), "tries"}.
        The frame is asked for twice before the update is sent again (a dead
        puller elsewhere takes every other frame). When no frame comes, or
        it has another size, the update is sent again every ``retry_s``
        seconds until ``wait_s`` have gone by, which covers a server that
        died on the update and is starting again; then WrongView is raised.
        ``say`` is told of each try that failed.
        """
        ds = max(int(downscale or 1), 1)
        w, h = view_size(params, self.cam)
        want = (w // ds, h // ds)    # a frame the server shrank (grab's downscale) is that much smaller
        deadline = time.time() + wait_s
        tries = 0
        while True:
            tries += 1
            why = None
            try:
                self.update(params)
                for _ in range(2):
                    try:
                        name, img = self.grab(led=led, downscale=ds) if ds > 1 else self.grab(led=led)
                    except Exception as e:
                        why = f"no frame after the update ({type(e).__name__}: {str(e)[:120]})"
                        continue
                    got = frame_size(img)
                    if got == want:
                        return {"frame": (name, img), "size": got, "tries": tries}
                    why = (f"the update was answered but the frame is {got[0]}x{got[1]}, "
                           f"not {want[0]}x{want[1]}")
                    break
            except Exception as e:
                why = f"the update was not answered ({type(e).__name__}: {str(e)[:120]})"
            if time.time() + retry_s >= deadline:
                raise WrongView(f"camera {self.cam} does not give the {want[0]}x{want[1]} view after {tries} "
                                f"tries in {wait_s:g} s: {why}")
            if say:
                say(f"camera {self.cam} view not in force at try {tries}: {why}; "
                    f"sending it again in {retry_s:g} s")
            time.sleep(retry_s)

    def close(self):
        self.cmd.close(0)
        self.pull.close(0)


if __name__ == "__main__":  # python jetson_cam.py light off | light on
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == "light" and sys.argv[2] in ("on", "off"):
        _c = JetsonCam(cam=1, timeout_s=10)
        try:
            if sys.argv[2] == "off":
                print(_c.light({"off": True}))
            else:
                _c.light({"off": True})
                print(_c.light({"lit": 12, "level": 1.0, "rgb": [255, 255, 255]}))
        finally:
            _c.close()
    else:
        print("usage: python jetson_cam.py light on|off")
