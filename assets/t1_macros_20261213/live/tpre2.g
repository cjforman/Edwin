; tpre2.g
; called before tool 2 is selected

; Safety code to get to global safe z with Meshes and transforms turned off. in machine coords
M561
G90
; Only when the bed is closer than SafeZ: a tall part would be hit if the bed rose into it
; (2026-10-30: a 179 mm print was crushed at the end-of-print park).
if move.axes[2].machinePosition < global.SafeZ
  G53 G1 Z{global.SafeZ} F1200 ; this is picked to be larger than all tool clearances

;Unlock Coupler
M98 P"0:/macros/Coupler - Unlock"

;Move to location
G1 X212.5 Y150 F50000

;Move in
G1 X212.5 Y210 F50000

;Collect
G1 X212.5 Y221 F2500

;Close Coupler
M98 P"0:/macros/Coupler - Lock"

;Move Out
G1 X212.5 Y150 F4000
