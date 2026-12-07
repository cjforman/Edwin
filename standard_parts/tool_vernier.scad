// tool_vernier: reads the X and Y offset between the two print tools to 0.1 mm.
// On a thin PLA+ base, T2 prints a comb of teeth 2.0 mm apart and T1 prints a comb 2.1 mm apart facing
// it, tip to tip. The pair of teeth that line up, counted from the long middle teeth, is the offset in
// tenths of a millimetre: towards the +X end of the X pair (the +Y end of the Y pair) means T1 prints
// that much towards -X (-Y) of where it should. One pair of combs reads X, the other reads Y.
// The base goes on the bed; no TPU touches the plate.
//
// Two materials: Edwin renders this once with material = "pla" and once with material = "tpu".

material = "all";        // "all", "pla" or "tpu"

teeth_each_side = 10;    // reads +/- 1.0 mm
pitch_pla_mm = 2.0;
pitch_tpu_mm = 2.1;
tooth_w_mm = 0.9;        // two lines
tooth_len_mm = 6;
mark_mm = 3;             // the mark behind the middle tooth; every fifth tooth gets half of it
tip_gap_mm = 0.4;        // between the tips of facing teeth
spine_mm = 3;
layer1_mm = 0.35;
layer_mm = 0.2;
base_layers = 2;
comb_layers = 2;
base_mm = layer1_mm + (base_layers - 1) * layer_mm;   // 0.55
comb_mm = comb_layers * layer_mm;                     // 0.4
margin_mm = 3;

span = teeth_each_side * pitch_tpu_mm + tooth_w_mm / 2;               // half the comb's length
reach = tooth_len_mm + spine_mm + mark_mm;                             // a comb, tip to back
pair_w = 2 * span + 2 * margin_mm;
pair_d = 2 * reach + tip_gap_mm + 2 * margin_mm;

// a comb along X with its tips on y = 0, its body towards +y
module comb(pitch) {
    for (i = [-teeth_each_side : teeth_each_side])
        translate([i * pitch - tooth_w_mm / 2, 0, 0]) cube([tooth_w_mm, tooth_len_mm, comb_mm]);
    translate([-span, tooth_len_mm, 0]) cube([2 * span, spine_mm, comb_mm]);
    for (i = [-teeth_each_side : 5 : teeth_each_side])   // a mark behind every fifth tooth, a long one behind the middle
        translate([i * pitch - tooth_w_mm / 2, tooth_len_mm + spine_mm, 0])
            cube([tooth_w_mm, i == 0 ? mark_mm : mark_mm / 2, comb_mm]);
}

module pair_pla() { translate([0, tip_gap_mm / 2, base_mm]) comb(pitch_pla_mm); }
module pair_tpu() { translate([0, -tip_gap_mm / 2, base_mm]) mirror([0, 1, 0]) comb(pitch_tpu_mm); }
module pair_base() { translate([-pair_w / 2, -pair_d / 2, 0]) cube([pair_w, pair_d, base_mm]); }

// the X pair as drawn; the Y pair is the same turned a quarter turn, beside it
module place_y() { translate([pair_w / 2 + pair_d / 2 + 2 + margin_mm, 0, 0]) rotate([0, 0, 90]) children(); }

module pla() {
    pair_base(); pair_pla();
    place_y() { pair_base(); pair_pla(); }
}
module tpu() {
    pair_tpu();
    place_y() pair_tpu();
}

if (material == "all" || material == "pla") color("orange") pla();
if (material == "all" || material == "tpu") color("dimgray") tpu();
