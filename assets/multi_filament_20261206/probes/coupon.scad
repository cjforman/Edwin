// two-material slicing probe: PLA block and TPU block side by side, a dovetail between them
// material = "all" | "pla" | "tpu"
material = "all";
len_mm = 30; wid_mm = 20; tall_mm = 3;
tail_neck_mm = 6; tail_head_mm = 10; tail_depth_mm = 5;

module tail() {
    translate([0, wid_mm / 2, 0]) linear_extrude(tall_mm)
        polygon([[0.01, -tail_neck_mm / 2], [-tail_depth_mm, -tail_head_mm / 2],
                 [-tail_depth_mm, tail_head_mm / 2], [0.01, tail_neck_mm / 2]]);
}
module tpu() { union() { cube([len_mm, wid_mm, tall_mm]); tail(); } }
module pla() { difference() { translate([-len_mm, 0, 0]) cube([len_mm, wid_mm, tall_mm]); tpu(); } }

if (material == "pla") pla();
else if (material == "tpu") tpu();
else { color("orange") pla(); color("grey") tpu(); }
