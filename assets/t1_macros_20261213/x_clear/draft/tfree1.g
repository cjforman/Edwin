; tfree1.g
; 2026-12-13: as tfree2.g, with T1's dock position: Y homed with the tool on, the seat slowed, a dwell so
; the dock magnet takes the tool before the coupler opens, a settle, and a creep out of the dock. No
; temperature is set here any more (it set T1's active temperature to 0 and its standby to 180 at every
; drop-off). TPU's retract before the dock is kept.
; 2026-11-07: the free macro now ends at the same Y as the collect macro (Y150), the tool's park,
; so the head stands in one place after a collect and after a dock for the corner camera's check.
; called when tool 1 is freed

;Drop the bed
M561
G90
; Only when the bed is closer than SafeZ: a tall part would be hit if the bed rose into it
; (2026-10-30: a 179 mm print was crushed at the end-of-print park).
if move.axes[2].machinePosition < global.SafeZ
  G53 G1 Z{global.SafeZ} F1200 ; this is picked to be larger than all tool clearances

M83                          ; Relative extrusion
G1 E-2 F600                  ; Small retract to prevent stringing

;Away from the right-hand side before the Y home (2026-12-13): from the wipe position (machine X319.6)
;the home drags T1's fan along the belt. Tried twice by hand from there, to X150, before it was put here
if move.axes[0].machinePosition > 200
  G53 G1 X150 F6000

;Home Y with the tool still on the head (2026-11-07): a stall on the approach leaves the head
;short of the dock and the tool comes away on the coupler; the home re-finds Y first
G28 Y

;Move In
G53 G1 X75.0 Y100 F50000
G53 G1 X75.0 Y150 F50000
G53 G1 X75.0 Y200 F50000
G53 G1 X75.0 Y221.3 F2000   ; seat slowly (was F5000); incremeted closer by 0.3
M400
G4 P750                        ; let the dock magnet take the tool before the coupler opens

;Open Coupler
M98 P"0:/macros/Coupler - Unlock"
G4 P500                        ; settle after the coupler opens

;fan off
M106 P4 S0

;Move Out
G53 G1 X75.0 Y212.3 F300         ; creep out of the dock
G53 G1 X75.0 Y150 F4000   ; 2026-11-07: slow, like the collect macro, so the gantry has stopped ringing when the camera judges the park
