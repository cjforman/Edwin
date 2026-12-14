# Drop-off guard and the look after a job, 2026-12-13

- `t2_three.jpg`: T2's window, three crops side by side: at 15:59 after
  fit_rings_spool_ring (T2 had fallen from its dock on the job's last
  drop-off); T2 on the head at its park (rehearsal); T2 docked with the
  bare head at its park (13:23).
- `tool_guard_dropoff.jsonl`: the looks taken that day with
  `toolcheck.py look` and `agent.py tool-guard`. The whole frames are in
  the parts folder, `tool_guard/`, not here.
- `after_real.py`, `after_real.txt`: the day's T2 frames judged with the
  rule the look after a job uses (head taken to be at the park): docked
  reads "in_dock" (0.90, -0.20), fallen reads "on_head" (-0.02, 0.60 and
  -0.01, 0.61), which is not "in its dock" and holds the next print.
- `cross2.py`, `t0_check.py`: SymbolicTM's T0 references tried on Edwin's
  judge (15 of 18 of the day's frames "in its dock", none wrong; its own
  other frames mostly "uncertain"), which is why T0 needs its own.
