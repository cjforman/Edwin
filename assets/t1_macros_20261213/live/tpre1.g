; tpre1.g
; called before tool 1 is selected

; get the temperatures warming up
M140 T1 S50 ; set bed temp
M104 T1 S250 ; set extruder temp

; safety turn of mesh and move to globalSafeZ
M561
G90
; Only when the bed is closer than SafeZ: a tall part would be hit if the bed rose into it
; (2026-10-30: a 179 mm print was crushed at the end-of-print park).
if move.axes[2].machinePosition < global.SafeZ
  G53 G1 Z{global.SafeZ} F1200 ; this is picked to be larger than all tool clearances

;Unlock Coupler
M98 P"0:/macros/Coupler - Unlock"

;Move to location
G1 X75.0 Y150 F50000

;Move in
G1 X75.0 Y210 F50000

;Collect
G1 X75.0 Y221.3 F1500 ;incremeted closer by 0.3

;Close Coupler
M98 P"0:/macros/Coupler - Lock"

;Move Out
G1 X75.0 Y150 F4000

; Load TPU material profile
M98 P"0:/sys/tpu.cfg"

; Heat tool to standby or active temp
G10 P1 S220 R180            ; Set Tool 1 active=220C standby=180C
