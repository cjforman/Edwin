"""Jobs in two tools on the E3D ToolChanger: T1 prints TPU, T2 prints PLA+.

The one-tool path (toolchanger.prepare, wall_first, frame_parks, check) is
left as it is. A two-tool job is sliced from a 3MF with a three-extruder
profile (prusa.write_project, prusa.multi_profile): the slicer writes each
tool change as two lines, a marker and the T line, and this module does the
rest:

    tower_first     each tool's priming tower to the front of that tool's turn,
                    in every layer after the first (the two-tool wall_first)
    prepare_multi   every tool change written out in full: the count of
                    filament, the wait, the fan, the height map, the bed back
                    up to the layer
    frame_parks     toolchanger's own, at the back left (brush=False)
    check_multi     the two-tool check: nothing goes near the printer without it

The owner's rule, carried over from the priming wall: after every park and
after every tool change, the first plastic lands on the tower of the tool that
is printing. Each tool's tower is recorded at the end of the sliced file, one
mark per tool (tower_mark), as the wall is (toolchanger.PRIME_WALL_MARK).
"""
import re

import prusa
import toolchanger
from toolchanger import _filament, _filament_by_height, _on_wall, _same_filament_by_height, _words

TOWER_MARK = "; edwin_prime_tower ="        # in a sliced file: a tool's tower, its ends and width, bed coordinates
TOOLCHANGE_MARK = prusa.TOOLCHANGE_MARK     # the slicer's first line of every tool change
PREPARED = "; edwin_multi:"                 # on every line prepare_multi adds
Z_STEPS_MARK = "; edwin_z_steps ="
SAFE_Z = 65.0                               # mm: where the tool-change macros leave the bed
MAX_PRINT_Z = SAFE_Z - 5.0                  # a part taller than this would meet the nozzle at a change
Z_FEED = 1200                               # mm/min: the bed back up to the layer
TOL = 1e-6

_MOVES = ("G0", "G1", "G00", "G01")
_MOTION = ("move", "travel", "extrude", "retract", "prime", "z")


# ---- the towers ---------------------------------------------------------------

def tower_mark(tool, wall, width, from_z=0.0):
    """The comment that records ``tool``'s priming tower in a sliced file.

    ``wall`` is (outer end, inner end) in bed coordinates, as toolchanger.prime_wall gives it. ``from_z``:
    the height from which the tower is this tool's own; below it the tower's footprint is a column of the
    other material (TPU on a PLA base), printed by the other tool, and is ordinary plastic.
    """
    (ox, oy), (ix, iy) = wall
    mark = f"{TOWER_MARK} {int(tool)},{ox:.3f},{oy:.3f},{ix:.3f},{iy:.3f},{width:g}"
    return mark + (f",{from_z:g}" if from_z else "")


def towers_of(text):
    """The towers a sliced file says it has: {tool: ((outer end, inner end), width, from_z)}."""
    found = {}
    for line in text.splitlines():
        if not line.startswith(TOWER_MARK):
            continue
        try:
            v = [float(s) for s in line[len(TOWER_MARK):].split(";", 1)[0].split(",")]
        except ValueError:
            continue
        if len(v) in (6, 7):
            found[int(v[0])] = (((v[1], v[2]), (v[3], v[4])), v[5], v[6] if len(v) == 7 else 0.0)
    return found


def _tower_tests(towers):
    """{tool: (is this point on its tower, from_z)}."""
    return {t: (_on_wall((ends, width)), from_z) for t, (ends, width, from_z) in towers.items()}


def _own_at(tests, tool, lz, x, y):
    """Is (x, y) on ``tool``'s own tower at layer height ``lz``? Its own from above its from_z."""
    if tool not in tests or lz is None:
        return False
    on, from_z = tests[tool]
    return lz > from_z + TOL and on(x, y)


def _where(tests, tool, lz, x0, y0, x1, y1):
    """Where a move by ``tool`` at height ``lz`` lays plastic: "own" tower, the "other" tool's tower, or "part"."""
    if _own_at(tests, tool, lz, x0, y0) and _own_at(tests, tool, lz, x1, y1):
        return "own"
    for t in tests:
        if t != tool and (_own_at(tests, t, lz, x0, y0) or _own_at(tests, t, lz, x1, y1)):
            return "other"
    return "part"


# ---- reading the G-code ---------------------------------------------------------

def _scan(lines):
    """What each line is, and the state before it, as wall_first reads a file, with the tool on the carriage.

    Returns (codes, kind, words, state, relative E seen, {tool: (retract length, its feed rate)}); state[i] is
    (x, y, e, retracted, feed, z, tool) before line i, and state has one entry more, after the last line.
    """
    codes = [ln.split(";", 1)[0].strip() for ln in lines]
    state, kind, words = [], [], []
    x = y = e = feed = zc = tool = None
    retracted, abs_xy, abs_e, relative_seen = False, True, True, False
    retract = {}
    for code in codes:
        state.append((x, y, e, retracted, feed, zc, tool))
        k, w = "", {}
        if code:
            cmd = code.split()[0]
            w = _words(code[len(cmd):])
            if re.fullmatch(r"T-?\d+", cmd):
                k, tool = "tool", int(cmd[1:])
            elif cmd == "G90":
                abs_xy = True
            elif cmd == "G91":
                abs_xy, k = False, "rel"
            elif cmd == "M82":
                abs_e = True
            elif cmd == "M83":
                abs_e, relative_seen, k = False, True, "rel"
            elif cmd == "G92" and "E" in w:
                e, k = w["E"], "g92"
            elif cmd in _MOVES:
                k = "move"
                feed = w.get("F", feed)
                moves = "X" in w or "Y" in w
                if abs_xy:
                    x, y, zc = w.get("X", x), w.get("Y", y), w.get("Z", zc)
                if "Z" in w:
                    k = "z"
                if "E" in w:
                    de = w["E"] if not abs_e else (w["E"] - e if e is not None else 0.0)
                    if abs_e:
                        e = w["E"]
                    if moves:
                        k = "extrude" if de > 0 else k
                    elif "Z" not in w and de < 0:
                        k, retracted = "retract", True
                        if tool not in retract or (retract[tool][2] is False and "F" in w):
                            retract[tool] = (-de, feed, "F" in w)
                    elif "Z" not in w and de > 0:
                        k, retracted = "prime", False
                elif moves and k != "z":
                    k = "travel"
        kind.append(k)
        words.append(w)
    state.append((x, y, e, retracted, feed, zc, tool))
    return codes, kind, words, state, relative_seen, {t: (r, f) for t, (r, f, _) in retract.items()}


def turns(text):
    """Where the first plastic of every tool's turn lands, in every layer after the first.

    A turn starts at a ``;LAYER_CHANGE`` (the tool that finished the layer below carries on) or at a
    ``T<n>`` line. Its first plastic, as in toolchanger.prime_wall_first, is the first move that pushes
    filament out: an extruding move, or a prime made standing still. A list of dicts, one a turn that lays
    any plastic: layer (1 is the first), tool, start ("layer" or "tool"), line (0-based index of the first
    plastic), at ((x0, y0), (x1, y1): the move's two ends; the same point for a prime), z (the layer's
    height there) and on_tower (both ends on the tool's own tower).
    """
    lines = text.splitlines()
    _, kind, _, state, _, _ = _scan(lines)
    tests = _tower_tests(towers_of(text))
    found, layer, cur = [], 0, None
    for i, line in enumerate(lines):
        if line.startswith(";LAYER_CHANGE"):
            layer += 1
            tool = state[i][6]
            cur = {"layer": layer, "tool": tool, "start": "layer"} if tool is not None and tool >= 0 else None
            continue
        if kind[i] == "tool":
            tool = state[i + 1][6]
            cur = {"layer": layer, "tool": tool, "start": "tool"} if tool >= 0 and layer >= 1 else None
            continue
        if cur is not None and kind[i] in ("extrude", "prime"):
            (x0, y0), (x1, y1), lz = state[i][:2], state[i + 1][:2], state[i][5]
            if kind[i] == "prime":
                x1, y1 = x0, y0
            cur.update(line=i, at=((x0, y0), (x1, y1)), z=lz,
                       on_tower=_own_at(tests, cur["tool"], lz, x0, y0) and _own_at(tests, cur["tool"], lz, x1, y1))
            if layer >= 2:
                found.append(cur)
            cur = None
    return found


def tower_first_report(text):
    """(turns whose first plastic is not on that tool's own tower, as (layer, tool), how many turns looked at).

    A turn of a tool with no tower mark counts as bad.
    """
    ts = turns(text)
    return [(t["layer"], t["tool"]) for t in ts if not t["on_tower"]], len(ts)


# ---- the towers first -----------------------------------------------------------

def tower_first(text):
    """Return the G-code with each tool's tower printed first in each of its turns, every layer after the first.

    The two-tool sibling of toolchanger.wall_first, and as strict. The slicer prints the towers LAST in
    each tool's turn (probes of 2026-12-06: the first plastic after 13 of 13 layer changes and 13 of 13
    tool changes landed on the part). This puts that right in the file as sliced, before prepare_multi and
    before the parks. A file without tower marks, or with parks in it already, comes back unchanged.

    A layer, from the Z move after ``;LAYER_CHANGE`` to the next ``;LAYER_CHANGE``, is cut at its tool
    changes (the ``; edwin_toolchange`` marker and the ``T`` line, which stay where they are with what
    lies between them, the fan for the next tool included) into turns, and each turn at the slicer's
    retracts into blocks. The slicer writes absolute E, ``G92 E0`` after every retract, and (with
    prusa.multi_profile's tool-change retract) every prime the filament's own, so a block that starts with
    a travel and a prime and ends with a retract stands on its own: the blocks that print only on the
    turn's own tower go to the front, the rest keep their order. Made good, as in wall_first:

    - a layer the slicer started without a retract gets one, before its Z move, and the block that
      carried on from the layer below is given what it took for granted (travel back, prime, the
      slicer's count of filament, the feed rate);
    - the last block of a layer, when moved, keeps its retract: the one the slicer wrote after the next
      ``;LAYER_CHANGE`` (with the ``G92`` before it) is moved with it, or one is written;
    - a travel that leads a moved block gets the feed rate it ran at;
    - fan lines at the end of a turn, which set up the next layer, stay at the end.

    Plastic on a tower's footprint below that tower's from_z (towers_of) is part, not tower.

    ValueError, naming the layer, when a turn that needs it cannot be put right: relative E or relative
    moves, a block on the other tool's tower, a block on the tower and the part without a retract
    between, a retract without ``G92 E0``, plastic at more than one height, a turn that starts or a tool
    change made unretracted. The result is checked: the same filament in the same number of extruding
    moves, the same filament at every height, nothing extruded while retracted, no prime or retract
    longer than the slicer's own, the same T lines in the same order, and tower_first_report clean.
    """
    towers = towers_of(text)
    if not towers or toolchanger.frame_park_count(text):
        return text
    tests = _tower_tests(towers)
    lines = text.splitlines()
    n = len(lines)
    codes, kind, words, state, relative_seen, rlen = _scan(lines)
    lc = [i for i, ln in enumerate(lines) if ln.startswith(";LAYER_CHANGE")]
    extruding = [i for i in range(n) if kind[i] == "extrude"]
    if len(lc) < 2 or not extruding:
        return text
    zs = [next((i for i in range(a, b) if kind[i] == "z"), None) for a, b in zip(lc, lc[1:] + [n])]
    end = extruding[-1] + 1    # the last layer runs on through its closing retract, to the end G-code
    while end < n and (not codes[end] or kind[end] in ("retract", "g92", "travel")
                       or codes[end].split()[0] in ("M106", "M107")):
        end += 1

    def after(j):
        return state[j + 1][0], state[j + 1][1]

    def fmt(v):
        return f"{v:.5f}"

    out = lines[:lc[1]]
    drop = set()        # lines moved elsewhere: the retract the slicer wrote after a ;LAYER_CHANGE
    forced = False      # the layer below now ends retracted where the slicer left it unretracted
    changed = []
    for k in range(1, len(lc)):
        z = zs[k]
        b1 = lc[k + 1] if k + 1 < len(lc) else end
        if z is None or z + 1 > b1:
            if forced:
                raise ValueError(f"layer {k + 1}: no Z move after its ;LAYER_CHANGE")
            out.extend(lines[j] for j in range(lc[k], b1) if j not in drop)
            continue
        lz = state[z + 1][5]
        where = f"layer {k + 1} (Z{words[z].get('Z', 0):g})"
        # the turns: (first line, end of its blocks, tool, where the next turn starts)
        segs, start, tool = [], z + 1, state[z + 1][6]
        for t in (j for j in range(z + 1, b1) if kind[j] == "tool"):
            last = max((j for j in range(start, t) if kind[j] in _MOTION or kind[j] == "g92"), default=start - 1)
            segs.append((start, last + 1, tool, t + 1))
            start, tool = t + 1, state[t + 1][6]
        segs.append((start, b1, tool, b1))

        was_forced, forced = forced, False
        layer_out, pre_z = [], []
        for si, (b0, e0, tool, nxt) in enumerate(segs):
            first_seg, last_seg = si == 0, si == len(segs) - 1
            sx, sy, se, start_retracted, sfeed = state[b0][:5]
            units, cur = [], []
            j = b0
            while j < e0:
                cur.append(j)
                if kind[j] == "retract":
                    if j + 1 < e0 and kind[j + 1] == "g92":
                        cur.append(j + 1)
                        j += 1
                    units.append(cur)
                    cur = []
                j += 1
            final = cur if any(kind[j] == "extrude" for j in cur) else None    # the block with no retract of its own
            post = [] if final else cur
            while final and not kind[final[-1]]:    # what the slicer set for what comes next (the fan) stays at the end
                post.insert(0, final.pop())
            seq = units + ([final] if final else [])

            def unit_kind(u):
                on = [_where(tests, tool, lz, state[j][0], state[j][1], *after(j)) for j in u if kind[j] == "extrude"]
                if not on:
                    return "none"
                if "other" in on:
                    return "other"
                return "tower" if all(o == "own" for o in on) else "part" if "own" not in on else "mixed"

            kinds = [unit_kind(u) for u in seq]
            turn = f"{where}, T{tool}'s turn"
            if tool is None or tool < 0:
                if any(kd != "none" for kd in kinds):
                    raise ValueError(f"{where}: plastic laid down with no tool on the carriage")
                layer_out += [lines[j] for j in range(b0, nxt)]
                continue
            if "other" in kinds:
                raise ValueError(f"{turn}: a block prints on the other tool's tower")
            first = next((kd for kd in kinds if kd != "none"), None)
            # carried on unretracted from the layer below: right only if it was already on this tower, and the
            # layer below was not made to end retracted; a turn after a tool change must start retracted
            carried_ok = first_seg and not was_forced and _own_at(tests, tool, lz, sx, sy)
            need = first is not None and (first != "tower" or (not start_retracted and not carried_ok))
            if not need:
                if first_seg and was_forced and first is not None:
                    raise ValueError(f"{where}: left retracted by the layer below, and not put right")
                layer_out += [lines[j] for j in range(b0, nxt)]
                continue
            if relative_seen:
                raise ValueError(f"{turn} does not start on its tower, and the file uses relative E (M83)")
            if "mixed" in kinds:
                raise ValueError(f"{turn}: the slicer prints on the tower and the part without a retract between")
            if any(kind[j] == "rel" for j in range(b0, e0)):
                raise ValueError(f"{turn} does not start on its tower, and switches to relative moves inside it")
            if lz is None or any(kind[j] == "extrude" and ("Z" in words[j] or state[j][5] is None
                                                           or abs(state[j][5] - lz) > TOL) for j in range(b0, e0)):
                raise ValueError(f"{turn} does not start on its tower, and prints at more than one height "
                                 "(a Z move while extruding, or plastic laid down off the layer's height)")
            # a block that prints must end with the count of filament set back to 0, so that it stands on its
            # own; a retract that prints nothing may not (a tool's first turn starts with one, PrusaSlicer 2.9.2)
            if tool not in rlen or any(kind[u[-1]] != "g92" for u, kd in zip(units, kinds) if kd != "none"):
                raise ValueError(f"{turn}: a retract without G92 E0 after it: the blocks cannot be moved")
            if not start_retracted and not first_seg:
                raise ValueError(f"{turn}: the slicer changed tool without a retract: the blocks cannot be moved")
            r_len, r_feed = rlen[tool]
            r_feed = r_feed or 1200
            hop = max((words[j]["Z"] for j in range(b0, e0) if kind[j] == "z"), default=lz)
            lifted = hop > lz + TOL

            pre = []
            while seq and seq[0] and kind[seq[0][0]] not in _MOTION:
                pre.append(seq[0].pop(0))
            body = {}
            for idx, u in enumerate(seq):
                got = [lines[j] for j in u]
                if idx == 0 and not start_retracted:
                    if kinds[0] == "none":    # it only retracted and left: the layer starts retracted now
                        got = [lines[j] for j in u if kind[j] not in ("retract", "g92")]
                    else:
                        if sx is None or sy is None or se is None:
                            raise ValueError(f"{turn}: no known place to carry on from")
                        f0 = f"{sfeed:g}" if sfeed else f"{toolchanger.FRAME_FEED}"
                        back = [f"G1 X{sx:g} Y{sy:g} F{f0} ; edwin: back to where the layer below ended"]
                        if lifted:
                            back = ([f"G1 Z{hop:g} F{f0} ; edwin: lift for the travel, as the slicer does"] + back
                                    + [f"G1 Z{lz:g} F{f0} ; edwin: down to the layer"])
                        got = back + [f"G1 E{fmt(r_len)} F{r_feed:g} ; edwin: prime there",
                                      f"G92 E{fmt(se)} ; edwin: the slicer's count of filament as it was",
                                      f"G1 F{f0} ; edwin: the feed rate as it was"] + got
                else:
                    lead = next((p for p, j in enumerate(u) if kind[j] in ("travel", "extrude", "move", "z")), None)
                    if lead is not None and kind[u[lead]] in ("travel", "z") and "F" not in words[u[lead]] \
                            and state[u[lead]][4]:
                        head, _, comment = got[lead].partition(";")
                        got[lead] = f"{head.rstrip()} F{state[u[lead]][4]:g}" + (f" ;{comment}" if comment else "")
                body[idx] = got
            lead_none = 0
            while lead_none < len(kinds) and kinds[lead_none] == "none":
                lead_none += 1
            order = (list(range(lead_none)) + [i for i in range(lead_none, len(kinds)) if kinds[i] == "tower"]
                     + [i for i in range(lead_none, len(kinds)) if kinds[i] != "tower"])
            final_moved = final is not None and order[-1] != len(seq) - 1
            if final_moved:    # the block without a retract is no longer last
                if not last_seg:
                    raise ValueError(f"{turn}: the slicer changed tool without a retract: the blocks cannot be moved")
                head_next = range(lc[k + 1], zs[k + 1]) if k + 1 < len(lc) and zs[k + 1] is not None else range(0)
                rj = next((j for j in head_next if kind[j] == "retract"), None)
                if rj is not None:
                    if rj + 1 >= n or kind[rj + 1] != "g92":
                        raise ValueError(f"{turn}: a retract without G92 E0 after it: the blocks cannot be moved")
                    moved = [j for j in head_next if j < rj and kind[j] == "g92"] + [rj, rj + 1]
                    body[len(seq) - 1] += [lines[j] for j in moved]
                    drop.update(moved)
                else:
                    body[len(seq) - 1] += [f"G1 E{fmt(state[e0][2] - r_len)} F{r_feed:g} ; edwin: retract, the "
                                           "tower's block was moved to the start of the turn", "G92 E0"]
                    forced = k + 1 < len(lc)
            if first_seg and not start_retracted and not was_forced:
                pre_z = [f"G1 E{fmt(se - r_len)} F{r_feed:g} ; edwin: retract, the layer starts on the tower",
                         "G92 E0"]
            layer_out += [lines[j] for j in pre]
            # the slicer's count of filament where each block starts: a block placed where the count differs
            # (after a retract that set no G92) is given it back
            back_case = first_seg and not start_retracted
            e_now = 0.0 if back_case else state[pre[-1] + 1 if pre else b0][2]
            for idx in order:
                u = seq[idx]
                if not u:
                    continue
                start_e = 0.0 if back_case and idx == 0 else state[u[0]][2]
                if e_now is not None and start_e is not None and abs(start_e - e_now) > 1e-9:
                    layer_out.append(f"G92 E{fmt(start_e)} ; edwin: the slicer's count of filament for this block")
                layer_out += body[idx]
                if back_case and idx == 0 and kinds[0] == "none":
                    e_now = 0.0    # its retract was dropped: the count is the one the layer started with
                elif final_moved and idx == len(seq) - 1:
                    e_now = 0.0    # its retract, and the G92 E0 after it, came with it
                else:
                    e_now = state[u[-1] + 1][2]
            if not final_moved and e_now is not None and state[e0][2] is not None \
                    and abs(e_now - state[e0][2]) > 1e-9:
                layer_out.append(f"G92 E{fmt(state[e0][2])} ; edwin: the slicer's count of filament as it was")
            layer_out += [lines[j] for j in post] + [lines[j] for j in range(e0, nxt)]
            changed.append((k + 1, tool))
        out.extend(lines[j] for j in range(lc[k], z) if j not in drop)
        out.extend(pre_z)
        out.append(lines[z])
        out.extend(layer_out)
    out.extend(lines[end:])
    new = "\n".join(out) + "\n"
    if not changed:
        return text
    _verify(text, new, max(r for r, _ in rlen.values()) if rlen else 0.0)
    return new


def _tool_lines(text):
    return [c.split()[0] for c in (ln.split(";", 1)[0].strip() for ln in text.splitlines())
            if c and re.fullmatch(r"T-?\d+", c.split()[0])]


def _verify(text, new, r_len):
    """Raise ValueError unless the re-ordered file lays down what the slicer's did, the towers first."""
    before, after_ = _filament(text), _filament(new)
    if abs(before[0] - after_[0]) > 1e-3 or before[1] != after_[1]:
        raise ValueError(f"re-ordering changed the filament laid down ({before[0]:.3f} mm in {before[1]} moves "
                         f"to {after_[0]:.3f} mm in {after_[1]})")
    if after_[2]:
        raise ValueError("re-ordering left the file wrong: " + "; ".join(after_[2][:3]))
    if after_[3] > max(before[3], r_len) + 1e-6:
        raise ValueError(f"re-ordering left a retract or prime of {after_[3]:.3f} mm, more than the slicer's")
    if not _same_filament_by_height(_filament_by_height(text), _filament_by_height(new)):
        raise ValueError("re-ordering changed the height at which some filament is laid down")
    if _tool_lines(text) != _tool_lines(new):
        raise ValueError("re-ordering changed the tool changes")
    bad, total = tower_first_report(new)
    if bad:
        raise ValueError(f"{len(bad)} of {total} turns still do not start on their tool's tower "
                         f"(layer, tool: {bad[:10]})")


# ---- the tool changes written out ---------------------------------------------------

def _change_lines(tool, fan, first=False):
    """What follows a T line in a job in two tools, each line saying why."""
    lines = [f"G92 E0 {PREPARED} the tool-change macros moved the filament",
             f"M116 P{tool} {PREPARED} wait for T{tool} only",
             f"{fan} {PREPARED} this filament's fan: nothing carries it over to the new tool"]
    if first:
        lines += [ln if ";" in ln else f"{ln} {PREPARED} the brush wipe, as a one-tool job starts"
                  for ln in toolchanger.brush_wipe()]
    return lines + [toolchanger.MESH_LOAD]


def _z_line(z):
    return f"G1 Z{round(z, 4):g} F{Z_FEED} {PREPARED} the bed back up to the layer (the macros left it at SafeZ)"


def prepare_multi(text, tools):
    """Return the G-code with every tool change written out in full.

    After every ``T<n>`` line that follows a ``; edwin_toolchange`` marker (n in ``tools``): ``G92 E0``
    (the macros moved the filament), ``M116 P<n>`` (wait for this tool only), the fan for this filament
    (the last ``M106``/``M107`` the slicer wrote before the T line: it writes the new filament's just
    before it, where it lands on the tool that is leaving, and RepRapFirmware carries no fan setting to
    the next tool), and ``G29 S1`` (the macros clear the height map). The first pick-up of the file also
    gets the brush wipe, before ``G29 S1``, as a one-tool job does. Then the slicer's own travel, and
    before its prime a Z move to the layer's height: the macros leave the bed down at SafeZ and the
    slicer writes no Z after a tool change. A file already prepared comes back unchanged.
    """
    if PREPARED in text:
        return text
    tools = {int(t) for t in tools}
    lines = text.splitlines()
    codes, kind, _, state, _, _ = _scan(lines)
    add_after, add_before = {}, {}
    marked, first, fan, z_comment = False, True, None, None
    zc = []    # the last ;Z: comment before each line
    for i, line in enumerate(lines):
        if line.startswith(";Z:"):
            try:
                z_comment = float(line[3:])
            except ValueError:
                pass
        zc.append(z_comment)
    for i, code in enumerate(codes):
        if lines[i].startswith(TOOLCHANGE_MARK):
            marked = True
        cmd = code.split()[0] if code else ""
        if cmd in ("M106", "M107"):
            fan = code
        if kind[i] != "tool":
            continue
        t = state[i + 1][6]
        if marked and t in tools:
            add_after[i] = _change_lines(t, fan or "M107", first)
            first = False
            p = next((j for j in range(i + 1, len(lines)) if kind[j] in ("prime", "extrude", "tool")), None)
            if p is not None and kind[p] != "tool":
                z = state[p][5] if state[p][5] is not None else zc[p]
                if z is None:
                    raise ValueError(f"line {p + 1}: no layer height known for T{t}'s first plastic")
                add_before[p] = [_z_line(z)]
        marked = False
    out = []
    for i, line in enumerate(lines):
        out += add_before.get(i, [])
        out.append(line)
        out += add_after.get(i, [])
    return "\n".join(out) + "\n"


# ---- the check ---------------------------------------------------------------------

def check_multi(text, tools, rehearsal=False):
    """Return (problems, summary) for a job in two tools; no problems means it may be printed.

    The two-tool sibling of toolchanger.check. ``rehearsal``: a job that prints nothing (rehearsal()); it
    must have no extruding moves, and the tower and print-area rules do not apply.
    """
    tools = {int(t) for t in tools}
    tests = _tower_tests(towers_of(text))
    problems = []
    first = None
    current = last_tool_cmd = None
    heated, standby = {}, {}
    at_park_off = None      # the heaters as they were at the last T-1
    x = y = z = None
    absolute, abs_e, e = True, True, None
    lo, hi = [float("inf")] * 3, [float("-inf")] * 3
    moves = {t: 0 for t in tools}
    temp = {t: None for t in tools}
    started = False
    parks, park_at, after_park = 0, None, False
    layer_z, layers = None, 0
    picks, first_tool = 0, None
    need = None             # after a T<n>: what has been seen before its first plastic
    told = set()

    def settle(n):
        missing = [name for key, name in (("g92", "G92 E0"), ("m116", f"M116 P{need['tool']}"),
                                          ("mesh", "G29 S1"), ("fan", "M106 or M107")) if not need[key]]
        if need["z"] is None:
            missing.append("a Z move back to the layer")
        elif layer_z is not None and abs(need["z"] - layer_z) > 0.001:
            missing.append(f"a Z move to the layer's {layer_z:g} (it goes to {need['z']:g})")
        if missing:
            problems.append(f"line {need['line']}: T{need['tool']} is picked up without "
                            + ", ".join(missing) + f" before line {n}")

    for n, line in enumerate(text.splitlines(), 1):
        if line.startswith(";Z:"):
            try:
                layer_z = float(line[3:])
            except ValueError:
                pass
        if line.startswith(";LAYER_CHANGE"):
            layers += 1
        code = line.split(";", 1)[0].strip()
        if not code:
            continue
        if first is None:
            first = code
        cmd = code.split()[0]
        w = _words(code[len(cmd):])
        if re.fullmatch(r"T-?\d+", cmd):
            if need:
                settle(n)
            current = last_tool_cmd = int(cmd[1:])
            need = None
            if current >= 0:
                if current not in tools:
                    problems.append(f"line {n}: selects T{current}, which this job does not use")
                picks += 1
                first_tool = current if first_tool is None else first_tool
                need = {"tool": current, "line": n, "g92": False, "m116": False, "mesh": False, "fan": False,
                        "z": None}
            else:
                at_park_off = (dict(heated), dict(standby))
        elif cmd == "G10":
            if "P" not in w:
                if "S" in w or "R" in w:
                    problems.append(f"line {n}: G10 without P applies to whichever tool is current")
                continue
            p = int(w["P"])
            if p not in tools and (w.get("S", 0) > 0 or w.get("R", 0) > 0):
                problems.append(f"line {n}: heats T{p}, which this job never uses")
            if started and (w.get("S", 0) != 0 or w.get("R", 0) != 0):
                problems.append(f"line {n}: changes T{p}'s temperatures during the print "
                                "(the job sets them once, at the start)")
            if "S" in w:
                heated[p] = w["S"]
            if "R" in w:
                standby[p] = w["R"]
        elif cmd == "M568":
            p = int(w.get("P", -1))
            if p not in tools:
                problems.append(f"line {n}: M568 for T{p}, which this job never uses")
            if started and ("S" in w or "R" in w):
                problems.append(f"line {n}: changes T{p}'s temperatures during the print")
        elif cmd in ("M140", "M190"):
            if started and not (cmd == "M140" and w.get("S") == 0):
                problems.append(f"line {n}: {cmd} sets the bed during the print (the job sets it once, at the start)")
        elif cmd in ("M201", "M203", "M566"):
            problems.append(f"line {n}: {cmd} changes the machine's limits (a job does not bounce settings)")
        elif cmd == "M83":
            abs_e = False
            problems.append(f"line {n}: relative extrusion (M83): the towers and the G92 E0 after each T need absolute")
        elif cmd == "M82":
            abs_e = True
        elif cmd == "M116":
            if need and int(w.get("P", -1)) == need["tool"]:
                need["m116"] = True
        elif cmd == "G29":
            if need and w.get("S") == 1:
                need["mesh"] = True
        elif cmd in ("M106", "M107"):
            if need:
                need["fan"] = True
        elif cmd == "G92":
            if "E" in w:
                e = w["E"]
                if need and w["E"] == 0:
                    need["g92"] = True
        elif cmd in ("M104", "M109") and "T" not in w:
            problems.append(f"line {n}: {cmd} without T applies to whichever tool is current")
        elif cmd in ("G2", "G3", "G02", "G03"):
            problems.append(f"line {n}: arc move, not expected from this profile")
        elif cmd == "G90":
            absolute = True
        elif cmd == "G91":
            absolute = False
        elif cmd == "G53":
            if toolchanger._is_frame_park(cmd, w):
                parks, park_at, after_park = parks + 1, (w["X"], w["Y"]), True
        elif cmd in _MOVES:
            x0, y0 = x, y
            if absolute:
                x, y, z = w.get("X", x), w.get("Y", y), w.get("Z", z)
                if "Z" in w and need:
                    need["z"] = w["Z"]
            if "E" not in w:
                continue
            de = w["E"] if not abs_e else (w["E"] - e if e is not None else 0.0)
            if abs_e:
                e = w["E"]
            if de <= 0:
                continue
            xy = "X" in w or "Y" in w
            if need:
                settle(n)
                need = None
            if after_park:
                after_park = False
                a, b = ((x0, y0), (x, y)) if xy else ((x, y), (x, y))
                if not rehearsal and layers >= 2 and not (_own_at(tests, current, layer_z, *a)
                                                          and _own_at(tests, current, layer_z, *b)):
                    problems.append(f"line {n}: the first plastic after a park is not on T{current}'s tower")
            if not xy:
                continue
            started = True
            if current not in tools:
                if ("tool", current) not in told:    # once for each tool, not at every move
                    told.add(("tool", current))
                    problems.append(f"line {n}: extrudes with T{current} on the carriage")
                continue
            moves[current] += 1
            temp[current] = heated.get(current) if temp[current] is None else temp[current]
            if heated.get(current, 0) < toolchanger.MIN_EXTRUDE_TEMP and ("cold", current) not in told:
                told.add(("cold", current))
                problems.append(f"line {n}: extrudes before T{current} is set to "
                                f"{toolchanger.MIN_EXTRUDE_TEMP:g}C or more")
            for i, v in enumerate((x, y, z)):
                if v is not None:
                    lo[i], hi[i] = min(lo[i], v), max(hi[i], v)
    if need:
        settle("the end")
    if first != "T-1":
        problems.append(f"first command is '{first}', expected 'T-1' (drop off the camera)")
    if last_tool_cmd != -1:
        problems.append("job does not end by parking the tool (T-1)")
    elif at_park_off is not None:
        on = [t for t in sorted(tools) if at_park_off[0].get(t, 0) != 0 or at_park_off[1].get(t, 0) != 0]
        if on:
            problems.append(f"the heaters of {', '.join(f'T{t}' for t in on)} are not set to 0 before the last T-1")
    total = sum(moves.values())
    if rehearsal:
        if total:
            problems.append(f"a rehearsal with {total} extruding moves: it must print nothing")
    elif total == 0:
        problems.append("no extruding moves")
    else:
        if lo[0] < toolchanger.BED_X[0] or hi[0] > toolchanger.BED_X[1] \
                or lo[1] < toolchanger.BED_Y[0] or hi[1] > toolchanger.BED_Y[1]:
            problems.append(f"print area X {lo[0]:.1f}..{hi[0]:.1f} Y {lo[1]:.1f}..{hi[1]:.1f} leaves the bed")
        if hi[2] > MAX_PRINT_Z:
            problems.append(f"print height {hi[2]:.1f} mm exceeds {MAX_PRINT_Z:g} mm: the macros take the bed to "
                            f"SafeZ ({SAFE_Z:g} mm) at every tool change, and this leaves 5 mm")
        bad, looked = tower_first_report(text)
        if bad:
            problems.append(f"{len(bad)} of {looked} turns do not put their first plastic on the printing tool's "
                            f"tower (layer, tool: {', '.join(f'{la} T{t}' for la, t in bad[:12])}"
                            f"{', ...' if len(bad) > 12 else ''})")
    signals = toolchanger.frame_signal_count(text)
    if parks and signals < parks:
        problems.append(f"{parks - signals} of the {parks} timelapse parks do not tell timelapse.py that the head "
                        "has arrived")
    if parks and layers and parks != layers:
        problems.append(f"{parks} timelapse parks for {layers} layers: there must be one a layer")
    summary = {t: {"extruding_moves": moves[t], "temp": temp[t]} for t in sorted(tools)}
    summary.update({
        "tool_changes": max(picks - 1, 0),
        "turns": 0 if rehearsal else len(turns(text)),
        "x": (lo[0], hi[0]), "y": (lo[1], hi[1]), "z": (lo[2], hi[2]),
        "frame_parks": parks,
        "frame_park_at": park_at,
        "towers": towers_of(text),
        "first_tool": first_tool,
    })
    return problems, summary


# ---- a rehearsal, Z steps, the whole chain -------------------------------------------------

def rehearsal(tools, temps, changes=3, z=20.0, bed=None):
    """A job that prints nothing: the start, ``changes`` tool changes each way, a park and a frame after each.

    ``temps`` is ``{tool: C}``, the standbys come from ``tools``. Each change is written out as
    prepare_multi writes it, then the bed comes up to ``z`` and the head parks at the back left for a
    frame, exactly as frame_parks parks it, with nothing extruded. ``bed``: a bed temperature, or None for
    none. The first tool picked up is the one a real job starts with (prusa.multi_order). It passes
    check_multi(text, tools, rehearsal=True).
    """
    ts = prusa.multi_order(tools)
    start = prusa.multi_toolchanger_gcode(tools, bed or 0)["start_gcode"].replace("\\n", "\n").splitlines()
    for t in ts:
        start = [ln.replace(f"{{first_layer_temperature[{prusa.multi_extruder(tools, t) - 1}]}}", f"{temps[t]:g}") for ln in start]
    if bed is None:
        start = [ln for ln in start if not ln.startswith("M190")]
    out = start + ["G21 ; millimetres", "G90 ; absolute coordinates", "M82 ; absolute extrusion", "G92 E0"]
    order = [ts[0]] + [ts[(i + 1) % len(ts)] for i in range(2 * changes)]
    for i, t in enumerate(order):
        out += [f"{TOOLCHANGE_MARK} next={t} layer=-1 z={z:g}", f"T{t}"]
        out += _change_lines(t, "M107", first=i == 0)
        out.append(_z_line(z))
        out += [f"G53 G1 X{toolchanger.FRAME_BACK_PARK[0]:g} Y{toolchanger.FRAME_BACK_PARK[1]:g} "
                f"F{toolchanger.FRAME_FEED} ; timelapse: park at the back left, out of the picture",
                "M400 ; timelapse: wait until it is there"]
        out += toolchanger.frame_signal_code(first=i == 0)
        out += toolchanger.frame_wait_code()
        out += toolchanger.frame_left_code()
    out += prusa.multi_toolchanger_gcode(tools, bed or 0)["end_gcode"].replace("\\n", "\n").splitlines()
    return "\n".join(out) + "\n"


def z_steps(text, steps):
    """Return a single-layer file with each named object printed ``steps[name]`` mm higher (negative: lower).

    The file must be sliced with object labels (``; printing object <name> id:..``). After each such
    line, once the slicer's travel to the object is done, before its prime (or its first extruding move,
    where the slicer primed before the label), the nozzle goes to the layer's height plus the step, and
    after ``; stop printing object <name>`` back to the layer's height. ValueError for a file of more
    than one layer.
    """
    lines = text.splitlines()
    if sum(ln.startswith(";LAYER_CHANGE") for ln in lines) > 1:
        raise ValueError("z_steps is for single-layer jobs: this file has more than one ;LAYER_CHANGE")
    _, kind, _, state, _, _ = _scan(lines)
    out, pending, raised, layer_z = [], None, None, None
    for i, line in enumerate(lines):
        if line.startswith(";Z:"):
            try:
                layer_z = float(line[3:])
            except ValueError:
                pass
        m = re.match(r"; (printing|stop printing) object (\S+)", line)
        if pending is not None and kind[i] in ("prime", "extrude"):
            lz = state[i][5] if state[i][5] is not None else layer_z
            if lz is None:
                raise ValueError(f"line {i + 1}: no layer height known for {pending}")
            out.append(f"G1 Z{round(lz + steps[pending], 4):g} ; edwin_z_steps: {pending} "
                       f"{steps[pending]:+g} mm from the layer")
            raised, pending = (pending, lz), None
        out.append(line)
        if m and m.group(2) in steps:
            if m.group(1) == "printing":
                pending = m.group(2)
            else:
                pending = None
                if raised and raised[0] == m.group(2):
                    out.append(f"G1 Z{round(raised[1], 4):g} ; edwin_z_steps: back to the layer")
                    raised = None
    out.append(f"{Z_STEPS_MARK} " + ",".join(f"{k}:{v:g}" for k, v in steps.items()))
    return "\n".join(out) + "\n"


def finish(text, tools):
    """The whole chain for a sliced file in two tools that carries its tower marks: towers first, the
    changes written out, a park a layer at the back left, and the check. ValueError listing the problems."""
    if not towers_of(text):
        raise ValueError("no priming tower marks in the file (tower_mark)")
    out = tower_first(text)
    out = prepare_multi(out, tools)
    out = toolchanger.frame_parks(out, brush=False)
    problems, _ = check_multi(out, tools)
    if problems:
        raise ValueError("the job in two tools fails its check: " + "; ".join(problems))
    return out
