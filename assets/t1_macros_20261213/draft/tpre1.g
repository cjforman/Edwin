; tpre1.g
; called before tool 1 is selected
; 2026-12-13: as tpre2.g, with T1's dock position. No temperature is set here any more: the job sets
; them. (This macro set the bed to 50 C and T1 to 250 C, then 55 C and 220 C through tpu.cfg, then T1 to
; 220 active and 180 standby, at every pick-up.) TPU's motion settings are kept, at the end.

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
G1 X75.0 Y150 F50000

;Move in
G1 X75.0 Y210 F50000

;Collect
G1 X75.0 Y221.3 F1500 ;incremeted closer by 0.3

;Close Coupler
M98 P"0:/macros/Coupler - Lock"

;Move Out
G1 X75.0 Y150 F4000

; TPU's settings: the lines of tpu.cfg, without its two temperature lines (M104 S220 T1 and M140 S55)
M207 S0.8 F1200 Z0                ; Retract 0.8mm @ 20 mm/s, no Z hop
M572 D1 S0.05                     ; Pressure advance (gentle, tune per filament)
M566 X300 Y300 Z12 E300           ; Jerk (lower E jerk for TPU)
M203 X18000 Y18000 Z600 E3000     ; Max speeds (E = 50 mm/s)
M201 X1000 Y1000 Z100 E300        ; Accelerations (low accel on extruder)
