; tpost1.g
; called after tool 1 has been selected
; 2026-12-13: tpu.cfg is no longer run here: it sets T1 to 220 C and the bed to 55 C, and its other
; lines are now in tpre1.g, which has just run. Heating is the job's, as for T2. The TPU prime and the
; wipe are kept.

; Wait for tool to reach temperature
M116 P1                      ; Wait for Tool 1 temps (nozzle & bed if active)

M106 P4 S0 ; set P4 fan to off.

; Prime a little TPU to clear old material
M83                          ; Relative extrusion
G1 E2.0 F450                   ; Extrude 2mm slowly
G1 E-0.5 F600                ; Small retract to reduce ooze

; do a wipe
G1 X300.0 Y167.4 F10000
G1 X341.5 F5000
G1 X300 F5000
G1 X341.5 F5000
G1 X300 F5000
G1 X341.5 F5000

