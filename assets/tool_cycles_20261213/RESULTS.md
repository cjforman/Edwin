# Tool cycle test, 2026-12-13 evening

Asked for by the owner after T2 fell from its dock that afternoon: pick
each tool up and drop it off ten times, cold, and count the failures. The
owner stopped the test during T1's cycles ("abort the ten tests. T2
picked up and dropped off perfectly"), so T3 and T0 were not run.

| Tool | Cycles run | Pick-ups seen on the head | Drop-offs seen in the dock | Failures |
|---|---|---|---|---|
| T2 | 10 of 10 | 10 | 10 | 0 |
| T1 | 2 of 10 | 2 | 2 | 0 |
| T3 | 0 | | | not run |
| T0 | 0 | | | not run |

How each was judged: one whole-sensor frame of camera 1 after the
pick-up (`toolcheck.judge_frame`, "with_tool" is a pass) and one after
the drop-off (`toolcheck.judge_dropoff`, "in_dock" is a pass), with the
references of that morning. `cycle_test.py` is the script,
`results.jsonl` a line per cycle, `commands.log` every command sent. The
whole frames are in the parts folder (`tool_cycle_test_20261213/`), not
here: the owner is in them.

## T2

Every pick-up read "on the head" at 0.89 to 0.90 (against -0.15 to
-0.17 for "in its dock"), every drop-off "in its dock" at 0.87 to 0.89
(against -0.15 to -0.19). The spread over ten cycles is 0.02, so the
tool sat in the same place every time, on the head and in the dock: no
drift, no tool left proud. A pick-up took 6.1 to 6.4 s and a drop-off
14.7 to 15.3 s. This was after the owner had trapped PTFE tape in the
loose locking pin and with the shims behind the docks. The fall of the
afternoon did not happen again in ten tries, which says the drop-off is
sound as the machine now stands; it does not say which of the pin and
the shim caused the fall.

## T1

The first cycles of T1's new macros (as T2's, no temperatures). Both
pick-ups read "on the head" (dock rectangle vacant at 1.00, head
rectangle 0.88 and 0.84), both drop-offs "in its dock" (0.91, and 0.92
in a look taken after the test was stopped). Before each drop-off the
head was moved to machine X150 (`G53 G1 X150 F6000`), away from the wipe
position, because the owner had seen the drop-off's Y home drag T1's fan
along the belt from there. After the test `tfree1.g` got the same move
itself, when the head is right of machine X200
(`assets/t1_macros_20261213/x_clear/`); that version has not run. A
pick-up took 11.4 s (the wipe), a drop-off 15.7 s. Two
cycles are too few to say anything about how often T1 fails.

Two things seen:

- The cold prime in `tpost1.g` and the retract in `tfree1.g` are refused
  by the firmware ("Tool 1 was not driven because its heater
  temperatures were not high enough"), as expected with no heat.
- T1 still carried a standby temperature of 180 C from the old macros.
  The new macros set nothing, but the firmware puts a dropped tool on
  its standby temperature, so after the first drop-off heater 2 began to
  heat (61 C, then 123 C forty seconds later). `G10 P1 R0 S0` was sent
  to zero it. A job that sets T1's temperatures itself is not affected;
  a pick-up by hand after an old value is.

The bed was at 55 C throughout: it had been set before the test and was
left as it was.

`T1_cycle1_pick_above_drop_below.jpg` is T1's window cut from the two
frames of its first cycle: above, T1 on the head at the end of its wipe
with its dock vacant; below, T1 back in its dock. `t1_standby_off.py` is
what sent `G10 P1 R0 S0`.
