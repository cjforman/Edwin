"""Tests for the second print tool and for jobs in two materials, from the model to the checked G-code.

The ones that need OpenSCAD or PrusaSlicer skip when those are not installed.
Nothing here talks to a printer.

Run from the repo:  python -m pytest tests -q
"""
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import agent  # noqa: E402
import part  # noqa: E402
import prusa  # noqa: E402
import toolchanger  # noqa: E402

needs_openscad = pytest.mark.skipif(not os.path.exists(part.OPENSCAD), reason="OpenSCAD not installed")
needs_prusa = pytest.mark.skipif(not os.path.exists(prusa.PRUSA), reason="PrusaSlicer not installed")

CUBE = "cube([20, 20, 4]);\n"


# ---- what is loaded where ---------------------------------------------------------

def test_tools_json_names_a_preset_for_each_print_tool():
    cfg = agent.tools_config()
    assert set(cfg["tools"]) == {1, 2}
    assert {t["material"] for t in cfg["tools"].values()} == {"tpu", "pla"}
    for tool, t in cfg["tools"].items():
        assert os.path.exists(agent.filament_preset(tool)), t["filament"]
        assert 0 < t["standby"] < toolchanger.MIN_EXTRUDE_TEMP    # a tool at standby cannot push plastic
    assert agent.filament_preset(2).endswith("filament.ini")
    assert agent.filament_preset(1).endswith("filament_tpu.ini")
    assert agent.filament_preset(3).endswith("filament.ini")      # not a print tool: the default


def test_the_tpu_preset_differs_from_the_pla_one_only_where_meant():
    def read(path):
        with open(path, encoding="utf-8") as f:
            return dict(ln.rstrip("\n").split(" = ", 1) for ln in f if " = " in ln)
    pla, tpu = read(agent.filament_preset(2)), read(agent.filament_preset(1))
    assert set(pla) == set(tpu)
    changed = {k for k in pla if pla[k] != tpu[k]}
    assert changed == {"bed_temperature", "first_layer_bed_temperature", "temperature", "first_layer_temperature",
                       "filament_type", "filament_density", "filament_retract_length",
                       "filament_max_volumetric_speed", "min_fan_speed", "max_fan_speed", "bridge_fan_speed",
                       "filament_colour", "filament_vendor"}
    assert tpu["temperature"] == tpu["first_layer_temperature"] == "225" and tpu["filament_type"] == "FLEX"


# ---- O1: TPU alone on T1 ----------------------------------------------------------

@needs_openscad
@needs_prusa
def test_slice_tpu_alone_for_tool_1(tmp_path):
    """Today T1 is not allowed at the parks (its clearance has not been seen): no wall, no parks, and it says so."""
    scad = tmp_path / "cube.scad"
    scad.write_text(CUBE)
    job = str(tmp_path / "cube")
    out = agent.slice_model(str(scad), [], 1, job=job)
    assert out == os.path.join(job, "cube.T1.gcode")
    with open(out, encoding="utf-8") as f:
        text = f.read()
    problems, summary = toolchanger.check(text, 1)
    assert problems == []
    assert summary["tool_temp"] == 225 and summary["frame_parks"] == 0
    assert "M190 S50" in text and "G10 P1 S225 R225" in text
    assert "G10 P2" not in text and "\nT2" not in text
    assert toolchanger.prime_wall_of(text) is None
    est = part.estimate(out, job=job)
    assert est["tool"] == 1 and est["problems"] == [] and est["filament_g_total"] > 0


@needs_openscad
@needs_prusa
def test_slice_tpu_alone_with_the_wall_and_parks_once_t1_is_allowed(tmp_path, monkeypatch):
    """What the same job becomes when T1 is added to FRAME_PARK_TOOLS (after its clearance is seen on the printer)."""
    monkeypatch.setattr(toolchanger, "FRAME_PARK_TOOLS", (1, 2))
    scad = tmp_path / "cube.scad"
    scad.write_text(CUBE)
    job = str(tmp_path / "cube")
    out = agent.slice_model(str(scad), [], 1, job=job)
    with open(out, encoding="utf-8") as f:
        text = f.read()
    problems, summary = toolchanger.check(text, 1)
    assert problems == []
    assert toolchanger.prime_wall_of(text) is not None
    assert summary["frame_parks"] == text.count(";LAYER_CHANGE") > 5
    assert summary["frame_park_at"] == toolchanger.FRAME_BACK_PARK
    assert summary["prime_wall_not_first"] == []


# ---- two materials: names, towers, the per-tool split ------------------------------

STANDARD = os.path.join(os.path.dirname(HERE), "standard_parts")


def test_two_tool_names():
    assert agent.multi_tag({2: {}, 1: {}}) == "T1T2"
    assert part.stem("bond_strips.T1T2.gcode") == "bond_strips"
    assert part.stem("bond_strips.T1T2.multi.ini") == "bond_strips"
    assert part.stem("bond_strips.tpu.stl") == "bond_strips" and part.stem("z_ladder.pad3.stl") == "z_ladder"
    assert agent.TWO_TOOL_FILE.search("a/b/bond_strips.T1T2.gcode")
    assert not agent.TWO_TOOL_FILE.search("cube.T2.gcode")


def test_the_standard_parts_follow_the_material_convention(tmp_path):
    for name in ("bond_strips", "peel_pad", "tool_vernier"):
        assert agent.is_multi(os.path.join(STANDARD, name + ".scad")), name
    assert not agent.is_multi(os.path.join(STANDARD, "z_ladder.scad"))
    one = tmp_path / "cube.scad"
    one.write_text(CUBE)
    assert not agent.is_multi(str(one)) and not agent.is_multi(str(tmp_path / "missing.scad"))


def test_tower_walls_stand_clear_of_the_part_and_on_the_bed():
    lo, hi = (125.0, 80.0), (175.0, 120.0)
    walls = agent.tower_walls(lo, hi, 2)
    assert walls and len(walls) == 2
    one = toolchanger.prime_wall(lo, hi)
    for (ox, oy), (ix, iy) in walls:
        assert abs(((ox - ix) ** 2 + (oy - iy) ** 2) ** 0.5 - toolchanger.PRIME_WALL_LEN) < 1e-6
        for x, y in ((ox, oy), (ix, iy)):
            gap = (max(lo[0] - x, 0, x - hi[0]) ** 2 + max(lo[1] - y, 0, y - hi[1]) ** 2) ** 0.5
            assert gap >= toolchanger.PRIME_WALL_GAP - 1e-6
            assert toolchanger.BED_X[0] < x < toolchanger.BED_X[1] and toolchanger.BED_Y[0] < y < toolchanger.BED_Y[1]
    (a, _), (b, _) = walls
    assert abs(((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5 - agent.TOWER_PITCH) < 1e-6
    # parallel to the one-tool wall, either side of its line
    ux, uy = one[0][0] - one[1][0], one[0][1] - one[1][1]
    for (ox, oy), (ix, iy) in walls:
        assert abs((ox - ix) * uy - (oy - iy) * ux) < 1e-6
    assert agent.tower_walls((2.0, 2.0), (298.0, 198.0), 2) is None    # a part that fills the bed: no room


def test_a_tower_of_a_material_that_starts_above_the_plate_stands_on_the_other():
    wall = ((100.0, 150.0), (110.0, 140.0))
    own = agent.tower_volumes(1, wall, 2.49, 0.0, 3.0, 1)
    assert [(n, e) for n, e, _, _ in own] == [("tower_T1_foot", 2), ("tower_T1", 2)]
    lifted = agent.tower_volumes(1, wall, 2.49, 0.75, 1.35, 2)
    assert [(n, e) for n, e, _, _ in lifted] == [("tower_T1_foot", 3), ("tower_T1_column", 3), ("tower_T1", 2)]
    zs = {n: (min(v[2] for v in verts), max(v[2] for v in verts)) for n, _, verts, _ in lifted}
    assert zs == {"tower_T1_foot": (0.0, 0.75), "tower_T1_column": (0.0, 0.75), "tower_T1": (0.75, 1.35)}


def test_only_tool_leaves_one_tools_plastic():
    text = "T-1\nT2\nG92 E0\nG1 X1 Y1 E1 F1200\nT1\nG92 E0\nG1 X2 Y2 E0.5\nG1 E-0.3\nT-1\n"
    assert "G1 X1 Y1 E1 F1200" in part.only_tool(text, 2) and "G1 X2 Y2\n" in part.only_tool(text, 2)
    assert "G1 X1 Y1 F1200" in part.only_tool(text, 1) and "G1 X2 Y2 E0.5" in part.only_tool(text, 1)


def test_a_two_tool_job_is_refused_for_upload_and_print_before_anything_connects(tmp_path, monkeypatch):
    import duet

    def never(*a, **k):
        raise AssertionError("a connection was opened")
    monkeypatch.setattr(duet, "Duet", never)
    g = tmp_path / "strips" / "strips.T1T2.gcode"
    g.parent.mkdir()
    g.write_text("T-1\n")
    for action in ("upload", "print"):
        with pytest.raises(SystemExit) as e:
            agent.main(["192.0.2.1", action, str(g), "--yes", "--job-dir", str(tmp_path / "strips")])
        assert e.value.code == 2


# ---- O2, O5, O6: the standard parts, end to end -------------------------------------

def _slice_multi(name, tmp_path):
    import multitool
    job = str(tmp_path / name)
    out = agent.slice_multi(os.path.join(STANDARD, name + ".scad"), job=job)
    assert out == os.path.join(job, name + ".T1T2.gcode")
    with open(out, encoding="utf-8") as f:
        text = f.read()
    tools = agent.tools_config()["tools"]
    problems, summary = multitool.check_multi(text, tools)
    assert problems == []
    bad, turns = multitool.tower_first_report(text)
    assert bad == [] and turns == summary["turns"] > 0
    assert summary["frame_parks"] == text.count(";LAYER_CHANGE")
    assert set(multitool.towers_of(text)) == {1, 2}
    return out, text, summary


def _first_layer_with(text, tool):
    layer = 0
    for line in text.splitlines():
        if line.startswith(";LAYER_CHANGE"):
            layer += 1
        elif line.split(";", 1)[0].strip() == f"T{tool}":
            return layer
    return None


@needs_openscad
@needs_prusa
def test_bond_strips_end_to_end(tmp_path):
    import multitool
    out, text, summary = _slice_multi("bond_strips", tmp_path)
    layers = text.count(";LAYER_CHANGE")
    assert layers == 14
    assert summary["tool_changes"] == int(text.split("; total toolchanges = ")[1].split("\n")[0])
    assert 10 <= summary["tool_changes"] <= layers          # one a layer, both materials from the plate up
    assert summary[1]["temp"] == 225 and summary[2]["temp"] == 220
    assert all(t[2] == 0.0 for t in multitool.towers_of(text).values())
    assert summary["first_tool"] == 2                        # PLA goes down first: the skirt and brim are PLA
    skirt = text.index(";TYPE:Skirt/Brim")
    assert text.index("\nT2\n") < skirt < text.index("\nT1\n")
    est = part.estimate(out, job=os.path.dirname(out))
    assert est["problems"] == [] and est["tools"] == [1, 2]
    assert est["filament_g_by_tool"]["1"] > 0.5 and est["filament_g_by_tool"]["2"] > 0.5
    assert est["change_s"] == round(summary["tool_changes"] * agent.TOOL_CHANGE_S)
    assert est["time_s"] > part.parse_time(est["time_text"]) + est["change_s"]
    line = part.describe(est)
    assert "T1 tpu" in line and "T2 pla" in line and "tool changes" in line


@needs_openscad
@needs_prusa
def test_peel_pad_keeps_tpu_off_the_plate_and_t1_in_its_dock_until_needed(tmp_path):
    import multitool
    out, text, summary = _slice_multi("peel_pad", tmp_path)
    towers = multitool.towers_of(text)
    assert towers[1][2] == pytest.approx(0.75) and towers[2][2] == 0.0
    assert _first_layer_with(text, 2) in (0, 1)
    assert _first_layer_with(text, 1) == 4                    # three layers of PLA base first
    assert summary["tool_changes"] <= 4


@needs_openscad
@needs_prusa
def test_tool_vernier_end_to_end(tmp_path):
    out, text, summary = _slice_multi("tool_vernier", tmp_path)
    assert _first_layer_with(text, 1) == 3                    # two layers of PLA base first
    assert summary["tool_changes"] <= 3


@needs_openscad
@needs_prusa
def test_z_ladder_prints_each_pad_at_its_own_height(tmp_path):
    job = str(tmp_path / "z_ladder")
    out = agent.slice_z_ladder(os.path.join(STANDARD, "z_ladder.scad"), 2, 0.05, job=job)
    assert out == os.path.join(job, "z_ladder.T2.gcode")
    with open(out, encoding="utf-8") as f:
        text = f.read()
    assert toolchanger.check(text, 2)[0] == []
    assert text.count(";LAYER_CHANGE") == 1
    for z in ("0.25", "0.3", "0.35", "0.4", "0.45"):
        assert any(ln.split(";")[0].split()[:2] == ["G1", f"Z{z}"] or ln.split(";")[0].split()[:2] == ["G1", f"Z{z[1:]}"]
                   for ln in text.splitlines()), z
    assert "; edwin_z_steps = " in text


# ---- which material goes down first -----------------------------------------------

PLAIN = {1: {"standby": 150}, 2: {"standby": 150}}
PLA_FIRST = {1: {"standby": 150}, 2: {"standby": 150, "first": True}}


def test_the_tool_marked_first_takes_the_lower_extruder():
    assert prusa.multi_order(PLAIN) == [1, 2] and prusa.multi_order(PLA_FIRST) == [2, 1]
    assert [prusa.multi_extruder(PLAIN, t) for t in (1, 2)] == [2, 3]
    assert [prusa.multi_extruder(PLA_FIRST, t) for t in (1, 2)] == [3, 2]
    assert prusa.multi_order(agent.tools_config()["tools"]) == [2, 1]      # PLA first on the plate
    plain = prusa.multi_toolchanger_gcode(PLAIN, 55)
    first = prusa.multi_toolchanger_gcode(PLA_FIRST, 55)
    assert " next=[next_extruder] " in plain["toolchange_gcode"]
    assert " slot=[next_extruder] " in first["toolchange_gcode"]
    for g in (plain, first):
        assert "\\nT[next_extruder]\\n" in g["toolchange_gcode"]             # or the slicer adds a T line of its own
    assert "G10 P1 S{first_layer_temperature[1]} R150" in plain["start_gcode"]
    assert "G10 P1 S{first_layer_temperature[2]} R150" in first["start_gcode"]
    assert "G10 P2 S{first_layer_temperature[1]} R150" in first["start_gcode"]


def test_the_slicers_extruder_numbers_become_tool_numbers():
    sliced = ("G28\n; edwin_toolchange slot=1 layer=-1 z=0\nT1\nG1 X1 Y1 E1\n"
              "; edwin_toolchange slot=2 layer=0 z=0.35\n; Filament gcode\nT2 ; change\nG1 X2 Y2 E2\n")
    real = prusa.multi_real_tools(sliced, PLA_FIRST)
    assert real == ("G28\n; edwin_toolchange next=2 layer=-1 z=0\nT2\nG1 X1 Y1 E1\n"
                    "; edwin_toolchange next=1 layer=0 z=0.35\n; Filament gcode\nT1 ; change\nG1 X2 Y2 E2\n")
    assert prusa.multi_real_tools(real, PLA_FIRST) == real                  # nothing left to renumber
    assert prusa.multi_real_tools("; edwin_toolchange next=1 layer=0 z=0.35\nT1\n", PLAIN).count("T1") == 1
    with pytest.raises(ValueError):
        prusa.multi_real_tools("; edwin_toolchange slot=0 layer=0 z=0.35\nT0\n", PLA_FIRST)   # the camera's slot
    with pytest.raises(ValueError):
        prusa.multi_real_tools("; edwin_toolchange slot=1 layer=0 z=0.35\nG1 X1\n", PLA_FIRST)


def test_the_rehearsal_file_changes_tools_and_prints_nothing(tmp_path):
    import multitool
    out, summary = part.rehearsal("rehearse", job=str(tmp_path / "rehearse"))
    assert out.endswith("rehearse.T1T2.gcode")
    with open(out, encoding="utf-8") as f:
        text = f.read()
    tools = agent.tools_config()["tools"]
    assert multitool.check_multi(text, tools, rehearsal=True)[0] == []
    assert multitool.check_multi(text, tools)[0] != []                      # as a print it is refused: no plastic
    assert summary["tool_changes"] == 6 and summary["frame_parks"] == 7
    assert "G10 P1 S225 R150" in text and "G10 P2 S220 R150" in text and "M190 S55" in text
    codes = [ln.split(";", 1)[0].strip() for ln in text.splitlines()]
    assert not any(c.split()[0] in ("G0", "G1") and " E" in c for c in codes if c)
    assert [c for c in codes if c in ("T1", "T2")] == ["T2", "T1", "T2", "T1", "T2", "T1", "T2"]
