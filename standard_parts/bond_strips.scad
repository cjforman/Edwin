// bond_strips: three strips side by side, each half PLA+ and half TPU, to pull apart by hand.
// A: a flat joint. B: a T head of PLA in the TPU. C: fingers that overlap, alternating every two layers.
// The underside (z = 0) goes on the bed. The TPU halves print on the plate: a PLA base under them
// would hold every joint together and hide what the joint itself does.
//
// Two materials: Edwin renders this once with material = "pla" and once with material = "tpu".

material = "all";        // "all", "pla" or "tpu"

strip_len_mm = 50;
strip_w_mm = 10;
gap_mm = 5;              // between the strips
layer1_mm = 0.35;        // the profile's first layer
layer_mm = 0.2;
layers = 14;
height_mm = layer1_mm + (layers - 1) * layer_mm;   // 2.95: whole layers

t_neck_w_mm = 3;         // B: the T's neck, across the strip
t_neck_len_mm = 3;
t_head_w_mm = 6;
t_head_len_mm = 2;

finger_len_mm = 3;       // C: how far the materials overlap
finger_layers = 2;       // C: layers per finger

half = strip_len_mm / 2;
t_len = t_neck_len_mm + t_head_len_mm;

module strip_at(i) { translate([0, i * (strip_w_mm + gap_mm), 0]) children(); }

// ---- A: flat ----
module pla_a() { translate([-half, 0, 0]) cube([half, strip_w_mm, height_mm]); }
module tpu_a() { cube([half, strip_w_mm, height_mm]); }

// ---- B: a T of PLA reaching into the TPU ----
module pla_b() {
    pla_a();
    translate([0, (strip_w_mm - t_neck_w_mm) / 2, 0]) cube([t_neck_len_mm, t_neck_w_mm, height_mm]);
    translate([t_neck_len_mm, (strip_w_mm - t_head_w_mm) / 2, 0]) cube([t_head_len_mm, t_head_w_mm, height_mm]);
}
module tpu_b() {
    side_neck = (strip_w_mm - t_neck_w_mm) / 2;
    side_head = (strip_w_mm - t_head_w_mm) / 2;
    for (y = [0, strip_w_mm - side_neck]) translate([0, y, 0]) cube([t_neck_len_mm, side_neck, height_mm]);
    for (y = [0, strip_w_mm - side_head]) translate([t_neck_len_mm, y, 0]) cube([t_head_len_mm, side_head, height_mm]);
    translate([t_len, 0, 0]) cube([half - t_len, strip_w_mm, height_mm]);
}

// ---- C: fingers, alternating every finger_layers layers ----
bands = ceil(layers / finger_layers);
function band_z(k) = k <= 0 ? 0 : min(layer1_mm + (k * finger_layers - 1) * layer_mm, height_mm);   // bottom of finger k
function reach(k) = (k % 2 == 0) ? finger_len_mm / 2 : -finger_len_mm / 2;                            // where PLA ends

module pla_c() {
    for (k = [0 : bands - 1])
        translate([-half, 0, band_z(k)]) cube([half + reach(k), strip_w_mm, band_z(k + 1) - band_z(k)]);
}
module tpu_c() {
    for (k = [0 : bands - 1])
        translate([reach(k), 0, band_z(k)]) cube([half - reach(k), strip_w_mm, band_z(k + 1) - band_z(k)]);
}

module pla() {
    strip_at(0) pla_a();
    strip_at(1) pla_b();
    strip_at(2) pla_c();
}

module tpu() {
    strip_at(0) tpu_a();
    strip_at(1) tpu_b();
    strip_at(2) tpu_c();
}

if (material == "all" || material == "pla") color("orange") pla();
if (material == "all" || material == "tpu") color("dimgray") tpu();
