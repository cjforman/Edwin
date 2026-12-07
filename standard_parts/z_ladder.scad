// z_ladder: five single-layer pads in a row, to find a tool's Z offset by eye.
// Edwin prints each pad at a slightly different height (multitool.z_steps), from too low at pad 0 to
// too high at pad 4; the pad with the best first layer says how far the offset is out.
// Pad 0 has one notch in its edge, pad 1 two, and so on, so they can be told apart off the plate.
// Flat on the bed.
//
// Edwin renders this once per pad (pad = 0 .. 4) so that the slicer knows them as separate objects.

pad = "all";             // "all", or 0 .. 4

pads = 5;
pad_mm = 20;
gap_mm = 14;             // between pads: room for each one's brim
layer1_mm = 0.35;        // one layer, the profile's first
notch_mm = 1.5;

module one(i) {
    translate([i * (pad_mm + gap_mm), 0, 0]) difference() {
        cube([pad_mm, pad_mm, layer1_mm]);
        for (n = [0 : i])
            translate([3 + n * 3, -1, -1]) cube([notch_mm, notch_mm + 1, layer1_mm + 2]);
    }
}

for (i = [0 : pads - 1]) if (pad == "all" || pad == i) one(i);
