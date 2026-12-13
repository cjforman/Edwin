# spool_holder timelapse, 2026-12-06: why every frame is 1500x500, and the fix

Written 2026-12-09 by the session asked to find the cause. Nothing committed in Edwin (the owner commits).

## Cause (confirmed from the Jetson's own journal)

The camera server on the Jetson crashed one second after it had answered "ok" to the timelapse's view, and
systemd started it again with its own `imagingParams.json` (SymbolicTM's settings: camera 1 = 1500x500 at
800,400). Edwin took the "ok" as proof and never looked at the size of a frame.

The Jetson's clock is wrong (no RTC battery): its 2021-12-11 15:06:55 is the PC's 2026-12-06 18:59:14, so
add 3 h 52 m 19 s to the time of day (a capture's id is the PC's clock in ms, and the journal stamps the
capture with the Jetson's: id 1796605153790 is 18:59:13.8 on the PC). In PC time, from
`journalctl` on the Jetson (`ssh turing@192.168.56.102`, read only):

| PC time | Jetson journal | what |
|---|---|---|
| 18:59:11 | 15:06:52 | bed check: UPDATE (print view); cameras reopen |
| 18:59:14 | 15:06:55 | capture, `shape: (1200, 1600, 3)` = `bed_before.jpg` |
| 18:59:15 | 15:06:56 | bed check's restore: UPDATE (SymbolicTM's settings); cameras close and reopen |
| 18:59:17 | 15:06:58 | `nvargus-daemon.service: Main process exited, code=killed, status=11/SEGV`; in the camera server: `Failed to create OutputStream`, `(Argus) Error InvalidState`. nvargus-daemon restarted by systemd; the camera server (pid 10928) lives on with a dead Argus client |
| 18:59:47 | 15:07:28 | timelapse.py: UPDATE (print view). The server answers "ok" BEFORE it applies (`cam_server.do_update` sends the ack first), then closes the cameras on the dead client |
| 18:59:48 | 15:07:29 | `camserver.service: Main process exited, code=killed, status=11/SEGV`; `Scheduled restart job, restart counter is at 2` |
| 19:00:20 | 15:08:01 | new server (pid 17659) `Ready`, with `/home/turing/camserver/imagingParams.json` |
| 19:03:37 | | first park: frame 1, 1500x500; ZeroMQ had reconnected without a word. All 433 frames are that size |
| 00:50:09 | 20:57:49 | timelapse's restore UPDATE |

Ruled out: the bed check's restore landing after the timelapse's view (it was 30 s before, and the server is
single-threaded); a SymbolicTM session (no other client in the journal); `cam.update` not being sent (it is in
the journal); the uncommitted changes to `timelapse.py` (run A of the handshake test at 18:48 used the same
code and its 13 frames are 1600x1200).

Restart counter 1 was on 2026-12-05 about 16:32 PC time: three UPDATEs in 30 s, then
`RuntimeError: Failed to open camera sensor-id=1` in the server. Both crashes came on a camera reopen 4 to 5 s
after the one before (two of about 45 such pairs in the journal). Edwin cannot prevent that; it can only
notice.

## Fix (Edwin working tree, uncommitted)

- `jetson_cam.py`: `view_size`, `frame_size`, `WrongView`, `JetsonCam.set_view` (update, then a frame of the
  right size; the update sent again every 5 s for up to 120 s, which covers the server's 31 s restart).
- `timelapse.py`: `ViewKeeper`, `start_view`; `view_check.jpg` and `view_ready.json` in the timelapse folder;
  exit 3 and nothing recorded when the view cannot be had; every frame's `"size"` in `frames.jsonl`; a frame of
  another size is logged `WRONG VIEW`, marked `"wrong_view": true`, left out of the movie, and the view is set
  and checked again (given up after 3 failures in a row).
- `bed.py` `snapshot`: uses `set_view`; raises `WrongView` and writes nothing when the frame is not the view.
- `agent.py`: `timelapse_running` waits for `view_ready.json` (150 s at most) before `M32`; `watch` warns.
- `tests/test_view_guard.py`: 20 tests, with a fake server that replays the crash.
- `README.md`, `.claude/skills/part/SKILL.md`: a paragraph each.

## Sent to the Jetson by this session (2026-12-09)

Over ssh, read only: `hostname`, `date`, `uptime`, `systemctl show/is-active camserver nvargus-daemon`,
`journalctl` (several ranges), `grep MemAvailable /proc/meminfo`. To the camera server: one plain capture
(1500x500); one `bed.py`-style snapshot through the new code = UPDATE (print view), one capture (1600x1200),
UPDATE (SymbolicTM's settings); one more plain capture (1500x500). No restart resulted (`NRestarts=2` before
and after). Nothing was sent to the printer.

## Not done, for the owner or a SymbolicTM session

- The server side (SymbolicTM's `cam_server.py`): `do_update` acks before applying, a failed reopen kills the
  process, and no command reports the parameters in force. A `get_params` reply, or the frame's shape in the
  capture ack, would let a client check without waiting for the picture.
- `MemAvailable` on the Jetson was 621 MB on 2026-12-09 (SymbolicTM's own rule is to restart the camera server
  below 700 MB with `camserver_restart.sh`).
- spool_holder's 433 frames cannot be recovered: they are another part of the sensor.

## Also

- `tests/test_timelapse.py` (the owner's uncommitted file): the fake camera of `_run_park_mode` got a
  `set_view` and gives 1600x1200 frames instead of 160x120, because `timelapse.main` now refuses a camera
  whose frames are not the view. Its assertions are unchanged.
- Evidence kept in `D:\Source\Edwin\assets\timelapse_view_20261206\` (untracked): the Jetson journal for
  the minute of the crash, the list of every UPDATE, crash and restart since the Jetson's boot, the live
  check's bed picture, and a copy of this note. The Jetson's journal starts at its last boot, so it is
  likely gone after a power cycle.
- The machine was at 100 % CPU (Windows Defender, MsMpEng, after a reboot about 20:53 on 2026-12-09) while
  the tests ran, which makes the OpenSCAD and PrusaSlicer tests take minutes.
