; tfree1.g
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


;Purge nozzle
;M98 P"purge.g"

M83                          ; Relative extrusion
G1 E-2 F600                  ; Small retract to prevent stringing

; Set tool to standby temp
G10 P1 R180 S0               ; Nozzle standby = 180C, active = off

;Move In
G53 G1 X75.0 Y100 F50000
G53 G1 X75.0 Y150 F50000
G53 G1 X75.0 Y200 F50000 
G53 G1 X75.0 Y221.3 F5000 ;incremeted closer by 0.3

;Open Coupler
M98 P"0:/macros/Coupler - Unlock"

;fan off
M106 P4 S0

;Move Out
G53 G1 X75.0 Y150 F4000   ; 2026-11-07: slow, like the collect macro, so the gantry has stopped ringing when the camera judges the park

