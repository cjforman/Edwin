// peel_pad: TPU printed onto a PLA+ base, with a tab to pull, to feel how TPU holds to PLA face to face.
// The PLA base goes on the bed. The TPU lies on top of it and overhangs one end as a tab; the slicer's
// supports hold the tab up and break away.
//
// Two materials: Edwin renders this once with material = "pla" and once with material = "tpu".

material = "all";        // "all", "pla" or "tpu"

pad_len_mm = 30;
pad_w_mm = 20;
tab_len_mm = 8;          // TPU past the end of the base
layer1_mm = 0.35;
layer_mm = 0.2;
base_layers = 3;
tpu_layers = 3;
base_mm = layer1_mm + (base_layers - 1) * layer_mm;   // 0.75
tpu_mm = tpu_layers * layer_mm;                       // 0.6

module pla() { cube([pad_len_mm, pad_w_mm, base_mm]); }
module tpu() { translate([0, 0, base_mm]) cube([pad_len_mm + tab_len_mm, pad_w_mm, tpu_mm]); }

if (material == "all" || material == "pla") color("orange") pla();
if (material == "all" || material == "tpu") color("dimgray") tpu();
