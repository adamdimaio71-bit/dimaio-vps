"""
Dimaio Lathe Terminal VPS -- 2-axis lathe G-code generator (Haas, inch)

- This is a G-code generator, not a machine simulator.
- Verify all output on the exact Haas control/model and in a suitable backplotter.
- Lathe convention here: X is DIAMETER, Z is length along the axis. G18 (XZ) plane.
- Canned cycles use Haas one-line formats: G71 OD roughing, G72 face roughing,
  G73 pattern repeat, G70 finish, G75 grooving, G76 threading, G83 peck drilling.
- The build_* functions are pure (no I/O) and shared by the console app below,
  dimaio_lathe_gui.py and dimaio_vps_gui.py. simulate() walks a whole program
  for the backplots and the cycle-time estimate.
- Run:  python dimaio_lathe_vps.py   (console)

"""

import math
import os
import re
from pathlib import Path

WCS_OPTIONS = {f"G{54 + i}" for i in range(6)} | {"G154 P1", "G154 P2", "G154 P3"}
MAX_TOOL = 12
MAX_OFFSET = 12
MAX_INPUT = 99999.9999
MAX_RPM = 4000

SPINDLE_MODES = {
    "1": ("G96", "CONSTANT SURFACE SPEED (SFM)"),
    "2": ("G97", "DIRECT RPM"),
}

COOLANT_OPTIONS = {
    "1": ("M08", "FLOOD COOLANT ON"),
    "2": ("M09", "COOLANT OFF"),
}


def clear_screen():
    os.system("cls" if os.name == "nt" else "clear")


# --------------------------------------------------------------------------
# Input / validation helpers
# --------------------------------------------------------------------------

def parse_float(value, label):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a number.")
    if not math.isfinite(number):
        raise ValueError(f"{label} must be finite.")
    # Same cap as the mill: a typo'd 1e12 shouldn't come out as a 300-digit word.
    if abs(number) > MAX_INPUT:
        raise ValueError(f"{label} is out of range (limit +/-{MAX_INPUT}).")
    return number


def require_positive(value, label):
    value = parse_float(value, label)
    if value <= 0:
        raise ValueError(f"{label} must be greater than zero.")
    return value


def require_nonnegative(value, label):
    value = parse_float(value, label)
    if value < 0:
        raise ValueError(f"{label} cannot be negative.")
    return value


def require_printable(value, label, decimals=4):
    # Positive but prints as zero is still zero to the control: F0.0000,
    # a G75 I0.0000 peck, or a G71 U0.0000 that never finishes roughing.
    value = require_positive(value, label)
    if round(value, decimals) <= 0:
        raise ValueError(f"{label} is too small to program: it would print as zero "
                         f"at {decimals} decimal places.")
    return value


# A real stepdown never needs more than this many passes. Without a ceiling,
# a too-small step (a typo, a stray extra zero, scientific notation) drives
# the pass-count loop below into effectively hanging the generator.
MAX_PASSES = 2000
# G76 infeed is D*sqrt(k), so passes = (K/D)^2: a first pass 1/20th of the
# thread height is already 400 passes. 200 covers any sane thread.
MAX_THREAD_PASSES = 200
MAX_G73_PASSES = 100


def require_bounded_passes(count, label, limit=MAX_PASSES):
    if count > limit:
        raise ValueError(
            f"{label} would take {count} passes (limit {limit}); "
            "use a larger step value."
        )
    return count


def validate_pass_count(value, label="Number of passes"):
    try:
        n = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a whole number from 1 to {MAX_G73_PASSES}.")
    if not math.isfinite(n) or n != int(n) or not 1 <= n <= MAX_G73_PASSES:
        raise ValueError(f"{label} must be a whole number from 1 to {MAX_G73_PASSES}.")
    return int(n)


def read_number(prompt, *, positive=False, nonnegative=False, allow_zero=True):
    while True:
        raw = input(prompt).strip()
        try:
            value = parse_float(raw, prompt.rstrip(": "))
            if positive and value <= 0:
                raise ValueError("Value must be greater than zero.")
            if nonnegative and value < 0:
                raise ValueError("Value cannot be negative.")
            if not allow_zero and value == 0:
                raise ValueError("Value cannot be zero.")
            return value
        except ValueError as exc:
            print(f"Invalid input: {exc}")


def read_int(prompt, minimum=None, maximum=None):
    while True:
        raw = input(prompt).strip()
        try:
            if not re.fullmatch(r"[+-]?\d+", raw):
                raise ValueError
            value = int(raw)
            if minimum is not None and value < minimum:
                raise ValueError(f"Value must be at least {minimum}.")
            if maximum is not None and value > maximum:
                raise ValueError(f"Value must be no greater than {maximum}.")
            return value
        except ValueError as exc:
            print(f"Invalid integer. {exc}" if str(exc) else "Enter a whole number.")


def read_coordinate(prompt):
    return read_number(prompt)


def choose_coolant():
    print("Coolant: [1] Flood M08  [2] Off M09")
    while True:
        raw = input("Select coolant (1-2, default 1): ").strip() or "1"
        if raw in COOLANT_OPTIONS:
            code, label = COOLANT_OPTIONS[raw]
            return f"{code} ({label})\n"
        print("Choose 1 or 2.")


# --------------------------------------------------------------------------
# Program / tool / spindle validation
# --------------------------------------------------------------------------

def validate_program_number(value):
    text = str(value).strip()
    if not re.fullmatch(r"\d{1,5}", text):
        raise ValueError("Program number must contain 1-5 digits.")
    number = int(text)
    if number <= 0:
        raise ValueError("Program number must be greater than zero.")
    return number


def sanitize_comment(comment, max_length=20):
    cleaned = re.sub(r"[^A-Za-z0-9 _.-]", "", str(comment)).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return (cleaned or "UNTITLED")[:max_length].upper()


def validate_wcs(wcs):
    value = str(wcs).strip().upper()
    if value not in WCS_OPTIONS:
        raise ValueError(f"Unsupported work offset {value!r}. Allowed: {', '.join(sorted(WCS_OPTIONS))}")
    return value


def validate_tool(tool):
    try:
        numeric = float(tool)
    except (TypeError, ValueError):
        raise ValueError(f"Tool number must be between 1 and {MAX_TOOL}.")
    if not math.isfinite(numeric) or numeric != int(numeric):
        raise ValueError(f"Tool number must be a whole number between 1 and {MAX_TOOL}.")
    tool = int(numeric)
    if not 1 <= tool <= MAX_TOOL:
        raise ValueError(f"Tool number must be between 1 and {MAX_TOOL}.")
    return tool


def validate_offset(offset):
    try:
        numeric = float(offset)
    except (TypeError, ValueError):
        raise ValueError(f"Offset register must be between 0 and {MAX_OFFSET}.")
    if not math.isfinite(numeric) or numeric != int(numeric):
        raise ValueError(f"Offset register must be a whole number between 0 and {MAX_OFFSET}.")
    offset = int(numeric)
    if not 0 <= offset <= MAX_OFFSET:
        raise ValueError(f"Offset register must be between 0 and {MAX_OFFSET}.")
    return offset


def format_tool(tool, offset):
    # Lathe tool call is station + offset, e.g. T0101 = turret 1, offset 1.
    return f"T{validate_tool(tool):02d}{validate_offset(offset):02d}"


def validate_rpm(rpm):
    rpm = parse_float(rpm, "RPM")
    if not 1 <= rpm <= MAX_RPM:
        raise ValueError(f"RPM must be between 1 and {MAX_RPM}; confirm the machine/chuck limits.")
    return int(rpm)


def choose_spindle():
    print("Spindle: [1] G96 CSS (SFM)  [2] G97 direct RPM")
    raw = input("Select spindle mode (1-2, default 2): ").strip() or "2"
    if raw not in SPINDLE_MODES:
        raise ValueError("Choose 1 or 2.")
    code, label = SPINDLE_MODES[raw]
    if code == "G96":
        sfm = read_number("Surface speed (SFM): ", positive=True)
        cap = validate_rpm(read_number(f"Max RPM clamp for G50 (<= {MAX_RPM}): ", positive=True))
        return f"G50 S{cap} (MAX RPM CLAMP)\nG96 S{int(sfm)} M03 ({label})\n"
    rpm = validate_rpm(read_number("RPM: ", positive=True))
    return f"G97 S{rpm} M03 ({label})\n"


# --------------------------------------------------------------------------
# Header / footer
# --------------------------------------------------------------------------

def generate_header(prog_num, comment, wcs, spindle_block, tool, offset):
    prog_num = validate_program_number(prog_num)
    comment = sanitize_comment(comment)
    wcs = validate_wcs(wcs)
    tool_call = format_tool(tool, offset)
    return (
        "%\n"
        f"O{prog_num:05d} ({comment})\n"
        "G20 (INCH MODE)\n"
        "G18 (XZ PLANE)\n"
        "G40 (TNC CANCEL)\n"
        "G80 (CANCEL CANNED CYCLES)\n"
        # Every feed this generator writes is inches per REV. Left to whatever
        # mode the last program set, an F0.008 under G98 crawls at 0.008 in/min.
        "G99 (FEED PER REV)\n"
        f"{tool_call} (TOOL {tool} OFFSET {offset})\n"
        f"{wcs} (WORK OFFSET)\n"
        f"{spindle_block}"
        "G00 X2.0 Z2.0 (SAFE INDEX; VERIFY CLEARANCE)\n"
    )


def generate_footer():
    return (
        "G97 (CANCEL CSS)\n"
        "M09 (CLEAR; VERIFY CLEARANCE)\n"
        "M05\n"
        "G28 U0 W0 (VERIFY G28 RETURN BEHAVIOR)\n"
        "M30\n"
        "%"
    )


def change_tool_block(tool, offset, spindle_block):
    tool_call = format_tool(tool, offset)
    return (
        "\nM01 (OPTIONAL STOP)\n"
        "G97 (CANCEL CSS BEFORE INDEX)\n"
        "G00 X2.0 Z2.0 (SAFE INDEX; VERIFY CLEARANCE)\n"
        f"{tool_call} (TOOL CHANGE)\n"
        f"{spindle_block}"
    )

# --------------------------------------------------------------------------
# Machining operations.
#   X is DIAMETER, Z is length. Each returns a block of G-code and raises
#   ValueError on bad input.
# --------------------------------------------------------------------------

# ---- Pure builders: take parameters, return G-code. No console I/O. ----
#      These are the single source of truth, shared by the console wrappers
#      below and by the Tkinter GUI (dimaio_lathe_gui.py).

def build_spindle(mode, value, cap=None):
    # mode "G96": value=SFM, cap=max RPM for G50. mode "G97": value=RPM.
    value = parse_float(value, "Spindle value")
    if value <= 0:
        raise ValueError("Spindle value must be greater than zero.")
    if mode == "G96":
        cap = validate_rpm(cap)
        return f"G50 S{cap} (MAX RPM CLAMP)\nG96 S{int(value)} M03 (CONSTANT SURFACE SPEED)\n"
    if mode == "G97":
        rpm = validate_rpm(value)
        return f"G97 S{rpm} M03 (DIRECT RPM)\n"
    raise ValueError("Spindle mode must be G96 or G97.")


def build_drilling(x, z, r, q, f):
    x = require_nonnegative(x, "X")
    z = parse_float(z, "Z")
    r = require_nonnegative(r, "R")
    q = require_printable(q, "Q")
    f = require_printable(f, "Feed rate")
    if z >= r:
        raise ValueError("Final Z must be below the R plane (clearance height).")
    return (
        "(--- CENTERLINE DRILL: G83 PECK ---)\n"
        f"G00 X{x:.4f} Z{r:.4f} (POSITION ABOVE HOLE; VERIFY CLEARANCE)\n"
        f"G83 X{x:.4f} Z{z:.4f} R{r:.4f} Q{q:.4f} F{f:.4f} (VERIFY PECK FORMAT/UNITS)\n"
        "G80 (CANCEL CYCLE)\n"
    )


def build_raw_points(points, f):
    f = require_printable(f, "Feed rate")
    if not points:
        raise ValueError("Raw point mode needs at least one point.")
    pts = [(require_nonnegative(x, "X"), parse_float(z, "Z")) for x, z in points]
    first_x, first_z = pts[0]
    code = "(--- RAW POINT MOVES ---)\n"
    code += f"G00 X{first_x:.4f} Z{first_z:.4f} (RAPID TO FIRST POINT; VERIFY CLEARANCE)\n"
    for x, z in pts[1:]:
        code += f"G01 X{x:.4f} Z{z:.4f} F{f:.4f}\n"
    return code


def _profile_lines(start, segments):
    # segments: list of ("line", x, z) or ("arc", g, r, x, z) where g is "G02"/"G03".
    # Returns the G01/G02/G03 blocks plus every endpoint as (x_diameter, z),
    # the start included, so the cycles can check the profile against their
    # approach point.
    start_x = require_nonnegative(start[0], "Profile start X")
    start_z = parse_float(start[1], "Profile start Z")
    if not segments:
        raise ValueError("A contour needs at least one segment.")
    lines, pts = [], [(start_x, start_z)]
    prev_x, prev_z = start_x, start_z
    for seg in segments:
        if seg[0] == "line":
            x = require_nonnegative(seg[1], "End X")
            z = parse_float(seg[2], "End Z")
            lines.append(f"G01 X{x:.4f} Z{z:.4f}")
        elif seg[0] == "arc":
            g = seg[1]
            if g not in ("G02", "G03"):
                raise ValueError("Arc direction must be G02 or G03.")
            r = require_printable(seg[2], "Radius")
            x = require_nonnegative(seg[3], "End X")
            z = parse_float(seg[4], "End Z")
            # X is a diameter but R is a physical radius in the same plane as
            # Z, so halve the X delta before measuring the chord against it.
            chord = math.hypot(z - prev_z, (x - prev_x) / 2.0)
            if r < chord / 2.0 - 1e-9:
                raise ValueError(
                    f"Arc radius R{r:.4f} is smaller than half the chord distance "
                    f"({chord / 2.0:.4f}) between its endpoints; no such arc exists."
                )
            lines.append(f"{g} X{x:.4f} Z{z:.4f} R{r:.4f} (VERIFY ARC DIRECTION)")
        else:
            raise ValueError(f"Unknown segment type {seg[0]!r}.")
        pts.append((x, z))
        prev_x, prev_z = x, z
    return (start_x, start_z), lines, pts


def _profile_cycle(title, approach, cycle_line, profile):
    # Number the P..Q blocks from N100 in steps of 10, put the one-line cycle
    # in front of them and a G70 finish pass after. cycle_line gets P/Q filled.
    numbered = "".join(f"N{100 + i * 10} {line}\n" for i, line in enumerate(profile))
    p, q = 100, 100 + (len(profile) - 1) * 10
    return (
        f"(--- {title} ---)\nG18\n"
        f"G00 X{approach[0]:.4f} Z{approach[1]:.4f} (APPROACH; VERIFY CLEARANCE)\n"
        f"{cycle_line.format(p=p, q=q)}\n"
        f"{numbered}"
        f"G70 P{p} Q{q} (FINISH PASS)\n"
        "G00 X2.0 Z2.0 (RETRACT; VERIFY CLEARANCE)\n"
    )


def _cycle_common(fin_x, fin_z, f, approach):
    return (require_nonnegative(fin_x, "Finish allowance X"),
            require_nonnegative(fin_z, "Finish allowance Z"),
            require_printable(f, "Feed rate"),
            (require_nonnegative(approach[0], "Approach X"), parse_float(approach[1], "Approach Z")))


def build_od_contour(doc, fin_x, fin_z, f, approach, start, segments):
    # Haas one-line G71 Type I. The roughing retract isn't programmable on a
    # Haas -- it's Setting 73 -- so there's no retract input here.
    doc = require_printable(doc, "Depth of cut")
    fin_x, fin_z, f, (approach_x, approach_z) = _cycle_common(fin_x, fin_z, f, approach)
    (start_x, start_z), lines, pts = _profile_lines(start, segments)
    max_x = max(x for x, _ in pts)
    max_z = max(z for _, z in pts)
    # An OD roughing profile can never cut outward past its own approach/
    # clearance position -- that would mean machining stock that was never
    # there, i.e. the profile points the wrong way for an OD cut.
    if max_x > approach_x + 1e-6:
        raise ValueError(
            f"Profile reaches X{max_x:.4f}, which is larger than the "
            f"approach X{approach_x:.4f}; an OD roughing profile cannot move "
            "outward past the approach/clearance position."
        )
    # Every G71 pass feeds in -Z from the approach point, so the profile has
    # to sit behind it; a profile out in front means the approach is inside the part.
    if max_z > approach_z + 1e-6:
        raise ValueError(
            f"Profile reaches Z{max_z:.4f}, in front of the approach Z{approach_z:.4f}; "
            "the approach point must be clear of the face."
        )
    min_r = min(x for x, _ in pts) / 2.0
    require_bounded_passes(math.ceil((approach_x / 2.0 - min_r) / doc), "G71 rough pass count")
    # First profile block must be X-only (Type I), then Z onto the start.
    profile = [f"G00 X{start_x:.4f} (X-ONLY START BLOCK)", f"G01 Z{start_z:.4f}"] + lines
    cycle = (f"G71 P{{p}} Q{{q}} U{fin_x:.4f} W{fin_z:.4f} D{doc:.4f} F{f:.4f} "
             "(D=DEPTH OF CUT/PASS, RADIUS; RETRACT = SETTING 73)")
    return _profile_cycle("OD CONTOUR: G71 ROUGHING + G70 FINISH", (approach_x, approach_z), cycle, profile)


def build_face_contour(doc, fin_x, fin_z, f, approach, start, segments):
    # Haas one-line G72 Type I: G71 turned 90 degrees. Passes step down in Z
    # by D and feed in toward center along X until they meet the profile.
    # The profile starts at the OD at its deepest face depth (start_z) and
    # works in toward the center.
    doc = require_printable(doc, "Depth of cut")
    fin_x, fin_z, f, (approach_x, approach_z) = _cycle_common(fin_x, fin_z, f, approach)
    (start_x, start_z), lines, pts = _profile_lines(start, segments)
    max_x = max(x for x, _ in pts)
    max_z = max(z for _, z in pts)
    if max_x > approach_x + 1e-6:
        raise ValueError(
            f"Profile reaches X{max_x:.4f}, outside the approach X{approach_x:.4f}; "
            "G72 passes feed in from the approach diameter, so the profile must stay inside it."
        )
    if max_z > approach_z + 1e-6:
        raise ValueError(
            f"Profile reaches Z{max_z:.4f}, in front of the approach Z{approach_z:.4f}; "
            "a face roughing profile can't stick out past the approach plane."
        )
    min_z = min(z for _, z in pts)
    require_bounded_passes(math.ceil((approach_z - min_z) / doc), "G72 rough pass count")
    # First profile block must be Z-only (Type I), then X onto the start.
    profile = [f"G00 Z{start_z:.4f} (Z-ONLY START BLOCK)", f"G01 X{start_x:.4f}"] + lines
    cycle = (f"G72 P{{p}} Q{{q}} U{fin_x:.4f} W{fin_z:.4f} D{doc:.4f} F{f:.4f} "
             "(D=DEPTH OF CUT/Z STEP; RETRACT = SETTING 73)")
    return _profile_cycle("FACE CONTOUR: G72 ROUGHING + G70 FINISH", (approach_x, approach_z), cycle, profile)


def build_pattern_repeat(passes, i_stock, k_stock, fin_x, fin_z, f, approach, start, segments):
    # Haas one-line G73 for castings/forgings that are already roughly the
    # right shape: every pass follows the whole profile, offset by the
    # remaining stock. I = X stock (radius) and K = Z stock between the first
    # pass and the last; D = number of passes.
    n = validate_pass_count(passes, "Number of passes D")
    i_stock = require_nonnegative(i_stock, "X stock I")
    k_stock = require_nonnegative(k_stock, "Z stock K")
    if round(i_stock, 4) <= 0 and round(k_stock, 4) <= 0:
        raise ValueError("Give the stock to remove in X (I) and/or Z (K); both can't be zero.")
    fin_x, fin_z, f, (approach_x, approach_z) = _cycle_common(fin_x, fin_z, f, approach)
    (start_x, start_z), lines, pts = _profile_lines(start, segments)
    max_x = max(x for x, _ in pts)
    max_z = max(z for _, z in pts)
    # The first pass runs the profile shifted out by the full I/K stock, so
    # the approach point has to clear THAT, not just the finished shape.
    if max_x + 2.0 * i_stock > approach_x + 1e-6:
        raise ValueError(
            f"The first G73 pass runs out to X{max_x + 2.0 * i_stock:.4f} (profile + 2 x I), "
            f"outside the approach X{approach_x:.4f}; move the approach out."
        )
    if max_z + k_stock > approach_z + 1e-6:
        raise ValueError(
            f"The first G73 pass runs out to Z{max_z + k_stock:.4f} (profile + K), "
            f"in front of the approach Z{approach_z:.4f}; move the approach out."
        )
    profile = [f"G00 X{start_x:.4f} Z{start_z:.4f} (PROFILE START)"] + lines
    cycle = (f"G73 P{{p}} Q{{q}} I{i_stock:.4f} K{k_stock:.4f} U{fin_x:.4f} W{fin_z:.4f} "
             f"D{n} F{f:.4f} (D=NUMBER OF PASSES)")
    return _profile_cycle("PATTERN REPEAT: G73 ROUGHING + G70 FINISH", (approach_x, approach_z), cycle, profile)


# Field specs for the three profile cycles, shared by both GUIs so the forms
# and the builders can't drift apart: (key, label, default).
CONTOUR_OPS = {
    "OD contour (G71)": [
        ("doc", "DOC D (radius)", "0.05"), ("fin_x", "Finish X", "0.01"),
        ("fin_z", "Finish Z", "0.005"), ("f", "Feed", "0.008"),
        ("approach_x", "Approach X", ""), ("approach_z", "Approach Z", "0.1"),
        ("start_x", "Start X", ""), ("start_z", "Start Z", "0.0"),
    ],
    "Face contour (G72)": [
        ("doc", "DOC D (Z step)", "0.05"), ("fin_x", "Finish X", "0.01"),
        ("fin_z", "Finish Z", "0.005"), ("f", "Feed", "0.008"),
        ("approach_x", "Approach X", ""), ("approach_z", "Approach Z", "0.1"),
        ("start_x", "Start X", ""), ("start_z", "Start Z (deepest)", ""),
    ],
    "Pattern repeat (G73)": [
        ("passes", "Passes D", "3"), ("i_stock", "X stock I (radius)", "0.1"),
        ("k_stock", "Z stock K", "0.05"), ("fin_x", "Finish X", "0.01"),
        ("fin_z", "Finish Z", "0.005"), ("f", "Feed", "0.008"),
        ("approach_x", "Approach X", ""), ("approach_z", "Approach Z", "0.2"),
        ("start_x", "Start X", ""), ("start_z", "Start Z", "0.0"),
    ],
}


def build_contour(name, v, segments):
    approach, start = (v["approach_x"], v["approach_z"]), (v["start_x"], v["start_z"])
    if name == "OD contour (G71)":
        return build_od_contour(v["doc"], v["fin_x"], v["fin_z"], v["f"], approach, start, segments)
    if name == "Face contour (G72)":
        return build_face_contour(v["doc"], v["fin_x"], v["fin_z"], v["f"], approach, start, segments)
    if name == "Pattern repeat (G73)":
        return build_pattern_repeat(v["passes"], v["i_stock"], v["k_stock"], v["fin_x"], v["fin_z"],
                                    v["f"], approach, start, segments)
    raise ValueError(f"Unknown contour op {name!r}")


def build_facing(od, z_start, z_final, step, center_x, f):
    od = require_positive(od, "Stock OD")
    z_start = parse_float(z_start, "Z start")
    z_final = parse_float(z_final, "Z final")
    step = require_positive(step, "Z stepdown")
    center_x = require_nonnegative(center_x, "Center X")
    f = require_printable(f, "Feed rate")
    if z_final >= z_start:
        raise ValueError("Z final must be below the starting face.")

    approach_x = od + 0.1
    total = z_start - z_final
    num_steps = math.ceil(total / step)
    require_bounded_passes(num_steps, "Z stepdown count")
    actual = total / num_steps

    code = "(--- FACING ---)\nG18\n"
    code += f"G00 X{approach_x:.4f} Z{z_start:.4f} (APPROACH; VERIFY CLEARANCE)\n"
    for i in range(num_steps):
        z = max(z_start - actual * (i + 1), z_final)
        code += f"(PASS {i + 1} AT Z {z:.4f})\n"
        code += f"G00 X{approach_x:.4f} Z{z:.4f}\n"
        code += f"G01 X{center_x:.4f} F{f:.4f} (FACE IN TO CENTER)\n"
        code += f"G00 Z{z + 0.05:.4f} (LIFT OFF FACE)\n"
    code += "G00 X2.0 Z2.0 (RETRACT; VERIFY CLEARANCE)\n"
    return code


def build_grooving(z, x_od, x_bottom, peck, f):
    z = parse_float(z, "Groove Z")
    x_od = require_positive(x_od, "Start X")
    x_bottom = require_nonnegative(x_bottom, "Groove bottom X")
    peck = require_printable(peck, "Peck depth")
    f = require_printable(f, "Feed rate")
    if x_bottom >= x_od:
        raise ValueError("Groove bottom diameter must be smaller than the OD.")
    return (
        "(--- GROOVING: G75 ---)\nG18\n"
        f"G00 X{x_od + 0.1:.4f} Z{z:.4f} (APPROACH; VERIFY CLEARANCE)\n"
        f"G00 X{x_od:.4f}\n"
        # Haas G75: I = X-axis peck per advance (positive, radius). K is the Z
        # shift between multiple grooves -- putting the peck in K (as this used
        # to) means NO pecking at all: one full-depth plunge.
        f"G75 X{x_bottom:.4f} I{peck:.4f} F{f:.4f} (PECK GROOVE; VERIFY G75 FORMAT)\n"
        "G00 X2.0 Z2.0 (RETRACT; VERIFY CLEARANCE)\n"
    )


def build_threading(z_end, major_x, depth, first, tpi, z_start):
    z_end = parse_float(z_end, "Thread end Z")
    major_x = require_positive(major_x, "Major diameter")
    depth = require_positive(depth, "Thread depth")
    first = require_positive(first, "First pass depth")
    tpi = require_positive(tpi, "TPI")
    z_start = parse_float(z_start, "Thread start Z")
    if z_end >= z_start:
        raise ValueError("Thread end Z must be below the start Z.")
    if first > depth:
        raise ValueError("First pass depth cannot exceed the total thread depth.")
    # K and D print to 4 places; a first pass under 0.00005 would go out as
    # D0.0000 (and first <= depth, so that covers K too).
    first = require_printable(first, "First pass depth")
    # Haas P1 infeed takes pass k at D*sqrt(k), so the pass count is (K/D)^2.
    require_bounded_passes(math.ceil((depth / first) ** 2), "G76 thread pass count", MAX_THREAD_PASSES)
    pitch = 1.0 / tpi
    if round(pitch, 4) <= 0:
        raise ValueError("TPI is too high: the computed thread pitch rounds to zero.")
    minor_x = major_x - 2.0 * depth
    if minor_x <= 0:
        raise ValueError("Thread depth exceeds the major diameter; the minor diameter would be negative.")
    return (
        "(--- THREADING: G76 ---)\nG18\n"
        f"G00 X{major_x + 0.1:.4f} Z{z_start:.4f} (APPROACH; VERIFY CLEARANCE)\n"
        # Haas one-line G76: X = minor (root) diameter, Z = thread end,
        # K = thread height (radius), D = first pass depth, F = lead,
        # A60 = 60-degree flank infeed for standard UN/metric threads.
        f"G76 X{minor_x:.4f} Z{z_end:.4f} K{depth:.4f} D{first:.4f} F{pitch:.4f} A60 "
        "(K=THREAD HEIGHT, D=FIRST PASS, A60 FLANK INFEED)\n"
        "G00 X2.0 Z2.0 (RETRACT; VERIFY CLEARANCE)\n"
    )


def build_parting(z, x_od, x_final, f):
    z = parse_float(z, "Part-off Z")
    x_od = require_positive(x_od, "Stock OD")
    x_final = require_nonnegative(x_final, "Final X")
    f = require_printable(f, "Feed rate")
    if x_final >= x_od:
        raise ValueError("Part-off diameter must be smaller than the OD.")
    return (
        "(--- PARTING / CUTOFF ---)\nG18\n"
        "(VERIFY SPINDLE SPEED CAP: G96 WILL RUN AWAY AS X NEARS CENTER)\n"
        f"G00 X{x_od + 0.1:.4f} Z{z:.4f} (APPROACH; VERIFY CLEARANCE)\n"
        f"G00 X{x_od:.4f}\n"
        f"G01 X{x_final:.4f} F{f:.4f} (PART OFF)\n"
        "G00 X2.0 Z2.0 (RETRACT; VERIFY CLEARANCE)\n"
    )


# ---- Toolpath simulation: backplots + cycle-time estimate -----------------
# One interpreter for a whole lathe program, shared by both GUIs' backplots and
# the cycle-time estimate, so the picture and the time can't disagree. It walks
# the program block by block, tracks the modal state the control does (motion,
# F, G96/G97/G50 spindle, G98/G99 feed mode, T words) and expands the Haas
# one-line canned cycles (G70-G73, G75, G76, G83) into the passes the control
# actually makes. Moves are (kind, z0, r0, z1, r1): kind is "rapid", "feed" or
# "arc", and r is a RADIUS (program X is a diameter).
#
# Timing assumptions, stated loud because the number is only as good as these:
#   - G99 feed-per-rev (the header sets it) unless the program says G98. Feed
#     moves are integrated in small steps so G96 RPM tracks the diameter, up
#     to the G50 clamp.
#   - Rapids ~1000 in/min, each axis independently (set LATHE_RAPID_IPM to
#     your machine). X is diameter, so a radial rapid moves dX/2.
#   - G71/G72 retract 0.05 at 45 degrees after each pass (Haas Setting 73, a
#     machine setting, not in the program); a G71/G72 with no D uses 0.1
#     (Setting 72). The infeed between passes follows the P block (G00 = rapid).
#   - G76 single-edge constant-amount infeed (P1): pass k at D*sqrt(k).
#   - Turret index ~1 s per T word. G28/G53 home moves aren't timed.
# Acceleration, spindle ramp-up and chip-breaking retracts aren't modeled.

LATHE_RAPID_IPM = 1000.0
INDEX_SEC = 1.0
SETTING_73_RETRACT = 0.05
SETTING_72_DOC = 0.1
_CSS_STEPS = 32
_ARC_STEPS = 24
_MAX_SIM_PASSES = 2000
_EST_WORD = re.compile(r"([A-Z])\s*([+-]?\d*\.?\d+)")


def _strip_comments(line):
    # Linear scan, not regex: a line of unmatched '(' drives a regex quadratic.
    out = []
    depth = 0
    for ch in line:
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth > 0:
                depth -= 1
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def _parse_line(s):
    gs, ms, vals = [], [], {}
    for letter, num in _EST_WORD.findall(s):
        try:
            v = float(num)
        except ValueError:
            continue
        if not math.isfinite(v):
            continue
        if letter == "G":
            gs.append(round(v, 1))
        elif letter == "M":
            ms.append(round(v, 1))
        else:
            vals[letter] = v
    return gs, ms, vals


def _arc_points(z0, r0, z1, r1, radius, cw, steps=_ARC_STEPS):
    # R-format arc in the (Z, radius) plane; positive R means the shorter arc.
    # Of the two possible centers keep the one whose sweep in the requested
    # direction is smallest. A too-short R gets clamped up to half the chord so
    # a fat-fingered hand edit still draws SOMETHING instead of blowing up.
    dz, dr = z1 - z0, r1 - r0
    chord = math.hypot(dz, dr)
    if chord < 1e-9:
        return [(z1, r1)]
    radius = max(abs(radius), chord / 2.0)
    mz, mr = (z0 + z1) / 2.0, (r0 + r1) / 2.0
    h = math.sqrt(max(radius * radius - (chord / 2.0) ** 2, 0.0))
    uz, ur = -dr / chord, dz / chord
    best = None
    for s in (1.0, -1.0):
        cz, cr = mz + s * h * uz, mr + s * h * ur
        a0 = math.atan2(r0 - cr, z0 - cz)
        sweep = math.atan2(r1 - cr, z1 - cz) - a0
        if cw:
            while sweep > 1e-12:
                sweep -= 2 * math.pi
        else:
            while sweep < -1e-12:
                sweep += 2 * math.pi
        if best is None or abs(sweep) < abs(best[2]):
            best = (cz, cr, sweep, a0)
    cz, cr, sweep, a0 = best
    return [(cz + radius * math.cos(a0 + sweep * i / steps),
             cr + radius * math.sin(a0 + sweep * i / steps)) for i in range(1, steps + 1)]


class _LatheSim:
    def __init__(self, rapid_ipm, timing):
        self.rapid_ipm = rapid_ipm
        self.timing = timing
        self.x = self.z = 0.0          # x is a DIAMETER, same as the program
        self.motion = None
        self.feed = None
        self.per_rev = True
        self.css = False
        self.sfm = self.rpm = self.clamp = None
        self.moves = []
        self.warnings = set()
        self.cut_sec = self.rapid_sec = self.cut_in = self.rapid_in = 0.0

    def rpm_at(self, d):
        if self.css:
            if not self.sfm:
                return None
            cap = self.clamp if self.clamp else MAX_RPM
            if not self.clamp:
                self.warnings.add(f"G96 with no G50 clamp; assumed the {MAX_RPM} RPM limit.")
            natural = self.sfm * 12.0 / (math.pi * d) if d > 1e-9 else float("inf")
            return min(natural, cap)
        return self.rpm

    def bounded(self, count, what):
        # Pass counts come from hand-editable text, so they can be absurd or inf.
        if not math.isfinite(count) or count > _MAX_SIM_PASSES:
            self.warnings.add(f"{what} would take an absurd number of passes; "
                              f"only {_MAX_SIM_PASSES} simulated.")
            return _MAX_SIM_PASSES
        return max(int(math.ceil(count)), 0)

    def rapid(self, z0, r0, z1, r1):
        self.moves.append(("rapid", z0, r0, z1, r1))
        if self.timing:
            dr, dz = r1 - r0, z1 - z0
            self.rapid_in += math.hypot(dr, dz)
            self.rapid_sec += max(abs(dr), abs(dz)) / self.rapid_ipm * 60.0

    def rapid_unplotted(self, dist):
        # Peck retracts: real time and distance, but drawing every peck is noise.
        if self.timing:
            self.rapid_in += dist
            self.rapid_sec += dist / self.rapid_ipm * 60.0

    def cut(self, z0, r0, z1, r1, kind="feed", f=None, per_rev=None):
        self.moves.append((kind, z0, r0, z1, r1))
        if not self.timing:
            return
        length = math.hypot(r1 - r0, z1 - z0)
        f = self.feed if f is None else f
        per_rev = self.per_rev if per_rev is None else per_rev
        self.cut_in += length
        if not f:
            self.warnings.add("Feed move with no F word; its time isn't counted.")
            return
        if not per_rev:
            self.cut_sec += length / f * 60.0
            return
        # Per-rev feed: time depends on RPM, which under G96 depends on the
        # diameter, so integrate along the move instead of timing one point.
        steps = _CSS_STEPS if self.css and abs(r1 - r0) > 1e-9 else 1
        seg, t = length / steps, 0.0
        for i in range(steps):
            rpm = self.rpm_at(2.0 * abs(r0 + (r1 - r0) * (i + 0.5) / steps))
            if not rpm:
                self.warnings.add("Feed move with no spindle speed set; its time isn't counted.")
                return
            t += seg / (f * rpm)
        self.cut_sec += t * 60.0

    def arc(self, z0, r0, z1, r1, radius, cw):
        pz, pr = z0, r0
        for nz, nr in _arc_points(z0, r0, z1, r1, radius, cw):
            self.cut(pz, pr, nz, nr, kind="arc")
            pz, pr = nz, nr


def _find_profile(parsed, after, p_n, q_n):
    # The N-numbered P..Q blocks, searched forward from the cycle line (that's
    # where this generator puts them). None if either end isn't there.
    first = next((j for j in range(after + 1, len(parsed)) if parsed[j][2].get("N") == p_n), None)
    if first is None:
        return None
    last = next((j for j in range(first, len(parsed)) if parsed[j][2].get("N") == q_n), None)
    return None if last is None else range(first, last + 1)


def _walk_profile(parsed, idxs, start, motion):
    # P..Q blocks as legs (motion, z0, r0, z1, r1, arc) walked from `start`;
    # arc is (R, clockwise) for a G02/G03 carrying an R word.
    cz, cr = start
    legs = []
    for j in idxs:
        gs, _, vals = parsed[j]
        for gv in gs:
            if gv in (0, 1, 2, 3):
                motion = int(gv)
        if not any(k in vals for k in ("X", "Z", "U", "W")):
            continue
        nz = vals["Z"] if "Z" in vals else cz + vals.get("W", 0.0)
        nr = vals["X"] / 2.0 if "X" in vals else cr + vals.get("U", 0.0) / 2.0
        arc = (vals["R"], motion == 2) if motion in (2, 3) and vals.get("R") else None
        legs.append((1 if motion is None else motion, cz, cr, nz, nr, arc))
        cz, cr = nz, nr
    return legs


def _shift(legs, dz, dr):
    return [(m, z0 + dz, r0 + dr, z1 + dz, r1 + dr, a) for m, z0, r0, z1, r1, a in legs]


def _poly(legs):
    # The profile as a (z, r) polyline from the end of the first leg on, arcs
    # tessellated -- what the roughing passes are checked against.
    pts = []
    for _, z0, r0, z1, r1, a in legs:
        if a:
            pts.extend(_arc_points(z0, r0, z1, r1, *a))
        else:
            pts.append((z1, r1))
    return pts


def _follow(sim, legs, from_pos):
    # Drive the profile; the first leg starts from wherever the tool already is.
    pz, pr = from_pos
    for m, _, _, z1, r1, a in legs:
        if m == 0:
            sim.rapid(pz, pr, z1, r1)
        elif a:
            sim.arc(pz, pr, z1, r1, *a)
        else:
            sim.cut(pz, pr, z1, r1)
        pz, pr = z1, r1
    return pz, pr


def _crossing(pts, level, by_radius):
    # G71 (by_radius): the Z where a pass at radius `level` runs into the
    # profile -- the first spot, scanning from the start, where the wall rises
    # above the pass. G72: the radius where a pass at Z `level` runs into it.
    # No crossing means the pass runs the whole length.
    for (za, ra), (zb, rb) in zip(pts, pts[1:]):
        a, b = (ra, rb) if by_radius else (za, zb)
        if b > level + 1e-9 and a <= level + 1e-9:
            t = (level - a) / (b - a) if abs(b - a) > 1e-9 else 0.0
            return za + t * (zb - za) if by_radius else ra + t * (rb - ra)
    return min(p[0] for p in pts) if by_radius else min(p[1] for p in pts)


def _rough_g71_g72(sim, legs, start, doc, fin_u, fin_w, by_radius):
    # G71 (by_radius) steps the pass radius down by D; G72 steps the pass Z.
    # Each pass cuts until it meets the profile (plus finish allowance),
    # retracts at 45 degrees by Setting 73 and comes back; then one last pass
    # follows the whole profile. The control returns to the start point.
    az, ar = start
    rough = _shift(legs, fin_w, fin_u / 2.0)
    pts = _poly(rough)
    span = (ar - min(r for _, r in pts) if by_radius else az - min(z for z, _ in pts)) - 1e-6
    passes = sim.bounded(span / doc, "G71/G72") - 1 if span > 0 else 0
    infeed = sim.rapid if legs[0][0] == 0 else sim.cut
    back = SETTING_73_RETRACT
    pz, pr = az, ar
    for k in range(1, passes + 1):
        if by_radius:
            level = ar - k * doc
            zc = _crossing(pts, level, True)
            infeed(pz, pr, az, level)
            sim.cut(az, level, zc, level)
            out_z = min(zc + back, az)
            sim.rapid(zc, level, out_z, level + back)
            sim.rapid(out_z, level + back, az, level + back)
            pz, pr = az, level + back
        else:
            level = az - k * doc
            rc = _crossing(pts, level, False)
            infeed(pz, pr, level, ar)
            sim.cut(level, ar, level, rc)
            out_r = min(rc + back, ar)
            sim.rapid(level, rc, level + back, out_r)
            sim.rapid(level + back, out_r, level + back, ar)
            pz, pr = level + back, ar
    ez, er = _follow(sim, rough, (pz, pr))
    sim.rapid(ez, er, az, ar)


def _rough_g73(sim, legs, start, passes, i_stock, k_stock, fin_u, fin_w):
    # Every pass runs the whole profile, offset by the stock still left: the
    # first at the full I/K, the last at zero (plus finish allowance).
    az, ar = start
    pos = start
    for j in range(passes):
        frac = (passes - 1 - j) / (passes - 1) if passes > 1 else 0.0
        ez, er = _follow(sim, _shift(legs, k_stock * frac + fin_w, i_stock * frac + fin_u / 2.0), pos)
        sim.rapid(ez, er, az, ar)
        pos = start


def _thread_g76(sim, vals):
    # Haas one-line G76: X = root diameter, Z = end, K = thread height,
    # D = first pass, F = lead. P1 infeed: pass k cuts to D*sqrt(k).
    k_h, d1, lead = vals.get("K", 0.0), vals.get("D", 0.0), vals.get("F", 0.0)
    if k_h <= 0 or d1 <= 0 or lead <= 0:
        sim.warnings.add("G76 missing K (height), D (first pass) or F (lead); not simulated.")
        return
    zs, rs = sim.z, sim.x / 2.0
    zend = vals["Z"]
    major = vals["X"] / 2.0 + k_h
    ratio = k_h / d1
    for k in range(1, sim.bounded(ratio * ratio, "G76") + 1):
        level = major - min(d1 * math.sqrt(k), k_h)
        sim.rapid(zs, rs, zs, level)
        sim.cut(zs, level, zend, level, f=lead, per_rev=True)
        sim.rapid(zend, level, zend, rs)
        sim.rapid(zend, rs, zs, rs)


def simulate(gcode, rapid_ipm=LATHE_RAPID_IPM, index_sec=INDEX_SEC, timing=True):
    """Walk a whole lathe program. Returns the backplot moves plus the time
    totals. Never raises on any text input -- hand-edited garbage just gives
    warnings and fewer moves."""
    lines = [_strip_comments(raw).upper() for raw in str(gcode).splitlines()]
    parsed = [_parse_line(s) for s in lines]
    sim = _LatheSim(rapid_ipm, timing)
    tool_changes = 0
    skip = set()
    profiles = {}   # (P, Q) -> legs, so a G70 can re-run what a G71/72/73 used

    for i, (gs, ms, vals) in enumerate(parsed):
        if i in skip or not (gs or ms or vals):
            continue
        if re.search(r"\bT\s*\d{2,4}", lines[i]):
            tool_changes += 1
        if 98 in gs:
            sim.per_rev = False
        if 99 in gs:
            sim.per_rev = True
        if 50 in gs:
            if "S" in vals:
                sim.clamp = vals["S"]
            continue
        if 97 in gs:
            if "S" in vals:
                sim.rpm = vals["S"]
            elif sim.css:
                sim.rpm = sim.rpm_at(abs(sim.x))   # G97 alone holds the speed it's at
            sim.css = False
        elif 96 in gs:
            sim.css = True
            if "S" in vals:
                sim.sfm = vals["S"]
        elif "S" in vals:
            if sim.css:
                sim.sfm = vals["S"]
            else:
                sim.rpm = vals["S"]
        if 28 in gs or 53 in gs:
            continue
        if "F" in vals and vals["F"] > 0 and 76 not in gs:
            sim.feed = vals["F"]
        for gv in gs:
            if gv in (0, 1, 2, 3):
                sim.motion = int(gv)
        here = (sim.z, sim.x / 2.0)

        cycle = next((int(gv) for gv in gs if gv in (70, 71, 72, 73)), None)
        if cycle is not None:
            if "P" not in vals:
                sim.warnings.add(f"G{cycle} without P/Q (Haas one-line format); not simulated.")
                continue
            p_n, q_n = vals["P"], vals.get("Q", vals["P"])
            idxs = _find_profile(parsed, i, p_n, q_n)
            if idxs is not None:
                skip.update(idxs)   # the control skips P..Q after the cycle
            legs = profiles.get((p_n, q_n)) if cycle == 70 else None
            if legs is None and idxs is not None:
                legs = _walk_profile(parsed, idxs, here, sim.motion)
            if not legs:
                sim.warnings.add(f"G{cycle} P{p_n:g} Q{q_n:g}: profile blocks not found; not simulated.")
                continue
            if cycle != 70:
                profiles[(p_n, q_n)] = legs
            fin_u, fin_w = vals.get("U", 0.0), vals.get("W", 0.0)
            if cycle == 70:
                ez, er = _follow(sim, legs, here)
                sim.rapid(ez, er, *here)
            elif cycle == 73:
                passes = sim.bounded(max(vals.get("D", 1.0), 1.0), "G73")
                _rough_g73(sim, legs, here, passes, vals.get("I", 0.0), vals.get("K", 0.0), fin_u, fin_w)
            else:
                doc = vals.get("D", 0.0)
                if doc <= 0:
                    sim.warnings.add(f"G{cycle} with no D; assumed Setting 72 = {SETTING_72_DOC}.")
                    doc = SETTING_72_DOC
                _rough_g71_g72(sim, legs, here, doc, fin_u, fin_w, by_radius=(cycle == 71))
            sim.z, sim.x = here[0], here[1] * 2.0
            continue

        if 76 in gs:
            if "X" in vals and "Z" in vals:
                _thread_g76(sim, vals)
            else:
                sim.warnings.add("G76 without X/Z (Haas one-line format); not simulated.")
            continue
        if 74 in gs:
            sim.warnings.add("G74 isn't simulated.")
            continue
        if 75 in gs and "X" in vals:            # groove: plunge to the bottom and back
            bottom = vals["X"] / 2.0
            sim.cut(here[0], here[1], here[0], bottom)
            sim.rapid(here[0], bottom, *here)
            continue
        if 83 in gs and "Z" in vals:            # centerline peck drill
            hr = vals.get("X", sim.x) / 2.0
            r_plane = vals.get("R", sim.z)
            depth = r_plane - vals["Z"]
            if depth <= 0:
                sim.warnings.add("G83 with Z at or above R; not simulated.")
                continue
            sim.rapid(here[0], here[1], r_plane, hr)
            sim.cut(r_plane, hr, vals["Z"], hr)
            q = vals.get("Q", 0.0)
            if q > 0:
                # Each extra peck rapids out to R and back: 2*k*q for
                # k=1..n-1, closed form so a hand-typed Q0.00001 can't loop.
                ratio = depth / q
                pecks = math.ceil(ratio) if ratio < 1e7 else 1e7
                sim.rapid_unplotted(q * pecks * (pecks - 1))
            sim.rapid(vals["Z"], hr, r_plane, hr)
            sim.x, sim.z = hr * 2.0, r_plane
            continue

        if not any(k in vals for k in ("X", "Z", "U", "W")):
            continue
        nz = vals["Z"] if "Z" in vals else sim.z + vals.get("W", 0.0)
        nx = vals["X"] if "X" in vals else sim.x + vals.get("U", 0.0)
        if sim.motion == 0:
            sim.rapid(here[0], here[1], nz, nx / 2.0)
        elif sim.motion == 1:
            sim.cut(here[0], here[1], nz, nx / 2.0)
        elif sim.motion in (2, 3):
            if vals.get("R"):
                sim.arc(here[0], here[1], nz, nx / 2.0, vals["R"], sim.motion == 2)
            else:
                sim.warnings.add("Arc with no R; drawn and timed as a straight line.")
                sim.cut(here[0], here[1], nz, nx / 2.0)
        sim.x, sim.z = nx, nz

    total = sim.cut_sec + sim.rapid_sec + tool_changes * index_sec
    return dict(moves=sim.moves, total_sec=total, cut_sec=sim.cut_sec, rapid_sec=sim.rapid_sec,
                cut_in=sim.cut_in, rapid_in=sim.rapid_in, tool_changes=tool_changes,
                warnings=sorted(sim.warnings))


def parse_toolpath(gcode):
    """Backplot moves (kind, z0, r0, z1, r1) for a lathe program; r is a radius."""
    return simulate(gcode, timing=False)["moves"]


def estimate_cycle_time(gcode, rapid_ipm=LATHE_RAPID_IPM, index_sec=INDEX_SEC):
    """Estimate run time for a lathe program. Never raises on any text input."""
    est = simulate(gcode, rapid_ipm, index_sec)
    del est["moves"]
    return est


def format_duration(seconds):
    if not math.isfinite(seconds) or seconds > 359999:
        return ">99:59:59"
    total = int(round(max(seconds, 0.0)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def cycle_time_summary(gcode):
    est = estimate_cycle_time(gcode)
    return (f"Est. cycle {format_duration(est['total_sec'])}  "
            f"(cutting {format_duration(est['cut_sec'])}, rapids {format_duration(est['rapid_sec'])}, "
            f"{est['tool_changes']} tool change{'s' if est['tool_changes'] != 1 else ''})")


# ---- Console wrappers: prompt the operator, then call the builders. ----

def get_drilling():
    clear_screen()
    print(">> DRILL CYCLE (CENTERLINE PECK) <<")
    print("Centerline drilling sits on X0. Z is the final depth; Q is the peck advance.")
    x = read_number("X (diameter, 0 for centerline): ", nonnegative=True)
    z = read_coordinate("Z (final depth): ")
    r = read_number("R (retract/clearance height): ", nonnegative=True)
    q = read_number("Q (peck depth per advance): ", positive=True)
    f = read_number("Feed rate (in/rev -- program sets G99): ", positive=True)
    return build_drilling(x, z, r, q, f)


def get_raw_points():
    clear_screen()
    print(">> RAW POINT MODE <<")
    print("Enter points to feed through with G01. X is DIAMETER, Z is length.")
    f = read_number("Feed rate (in/rev -- program sets G99): ", positive=True)
    points = []
    while True:
        x_in = input(f"Point #{len(points) + 1} X (diameter, or 'done'): ").strip().lower()
        if x_in == "done":
            break
        x = parse_float(x_in, "X")
        z = read_coordinate("  Z (length): ")
        points.append((x, z))
    return build_raw_points(points, f)


def read_segments():
    print("A straight segment is just an endpoint. A radius segment is G02/G03 + R + endpoint.")
    segments = []
    while True:
        kind = input(f"Segment #{len(segments) + 1}: [L]ine, [A]rc, or 'done': ").strip().lower()
        if kind == "done":
            break
        if kind in ("l", "line"):
            x = read_number("  End X (diameter): ", nonnegative=True)
            z = read_coordinate("  End Z: ")
            segments.append(("line", x, z))
        elif kind in ("a", "arc"):
            d = input("  Direction: [2] G02 CW  [3] G03 CCW: ").strip()
            if d not in ("2", "3"):
                print("  Choose 2 or 3.")
                continue
            g = "G02" if d == "2" else "G03"
            r = read_number("  Radius R: ", positive=True)
            x = read_number("  End X (diameter): ", nonnegative=True)
            z = read_coordinate("  End Z: ")
            segments.append(("arc", g, r, x, z))
        else:
            print("  Enter L, A, or 'done'.")
    return segments


def read_finish_and_approach():
    fin_x = read_number("Finish allowance in X (diameter): ", nonnegative=True)
    fin_z = read_number("Finish allowance in Z: ", nonnegative=True)
    f = read_number("Roughing Feed Rate (in/rev -- program sets G99): ", positive=True)
    approach_x = read_number("Approach X (outside the stock, diameter): ", nonnegative=True)
    approach_z = read_coordinate("Approach Z (clear of the face): ")
    return fin_x, fin_z, f, (approach_x, approach_z)


def get_od_contour():
    clear_screen()
    print(">> OD CONTOUR (G71 ROUGHING + G70 FINISH) <<")
    print("X is DIAMETER, Z is length. Passes step in X by D and cut along -Z.")
    print("Retract between passes is Haas Setting 73 (set it on the machine).")
    doc = read_number("Depth of cut per pass D (radius value): ", positive=True)
    fin_x, fin_z, f, approach = read_finish_and_approach()
    start_x = read_number("Profile start X (diameter, near the face): ", nonnegative=True)
    start_z = read_coordinate("Profile start Z: ")
    return build_od_contour(doc, fin_x, fin_z, f, approach, (start_x, start_z), read_segments())


def get_face_contour():
    clear_screen()
    print(">> FACE CONTOUR (G72 ROUGHING + G70 FINISH) <<")
    print("Passes step in Z by D and cut in toward center along X. The profile starts")
    print("at the OD at its deepest face depth and works in toward the center.")
    doc = read_number("Depth of cut per Z step D: ", positive=True)
    fin_x, fin_z, f, approach = read_finish_and_approach()
    start_z = read_coordinate("Profile start Z (deepest face depth, at the OD): ")
    start_x = read_number("Profile start X (diameter where that first face cut ends): ", nonnegative=True)
    return build_face_contour(doc, fin_x, fin_z, f, approach, (start_x, start_z), read_segments())


def get_pattern_repeat():
    clear_screen()
    print(">> PATTERN REPEAT (G73 ROUGHING + G70 FINISH) <<")
    print("For castings/forgings already close to shape: every pass follows the")
    print("whole profile, offset by the stock left (I in X, K in Z).")
    passes = read_int(f"Number of passes D (1-{MAX_G73_PASSES}): ", 1, MAX_G73_PASSES)
    i_stock = read_number("X stock to remove I (radius, first pass to last): ", nonnegative=True)
    k_stock = read_number("Z stock to remove K (first pass to last): ", nonnegative=True)
    fin_x, fin_z, f, approach = read_finish_and_approach()
    start_x = read_number("Profile start X (diameter): ", nonnegative=True)
    start_z = read_coordinate("Profile start Z: ")
    return build_pattern_repeat(passes, i_stock, k_stock, fin_x, fin_z, f, approach,
                                (start_x, start_z), read_segments())


def get_facing():
    clear_screen()
    print(">> FACING <<")
    print("Faces from OD toward center in Z stepdowns. X is DIAMETER.")
    od = read_number("Stock OD (diameter): ", positive=True)
    z_start = read_coordinate("Z start (stock face, e.g. 0.05): ")
    z_final = read_coordinate("Z final (finished face): ")
    step = read_number("Z stepdown per pass (positive): ", positive=True)
    center_x = read_number("Cut to X diameter (0 to face past center): ", nonnegative=True)
    f = read_number("Feed rate (in/rev -- program sets G99): ", positive=True)
    return build_facing(od, z_start, z_final, step, center_x, f)


def get_grooving():
    clear_screen()
    print(">> GROOVING (G75) <<")
    print("Single OD groove with pecking. X is DIAMETER.")
    z = read_coordinate("Groove Z position: ")
    x_od = read_number("Start X (OD, diameter): ", positive=True)
    x_bottom = read_number("Groove bottom X (diameter): ", nonnegative=True)
    peck = read_number("Peck depth per advance (radius value): ", positive=True)
    f = read_number("Feed rate (in/rev -- program sets G99): ", positive=True)
    return build_grooving(z, x_od, x_bottom, peck, f)


def get_threading():
    clear_screen()
    print(">> THREADING (G76) <<")
    print("Single-point OD thread. X is DIAMETER. Depth is radial from major to minor.")
    z_end = read_coordinate("Thread end Z (bottom of thread): ")
    major_x = read_number("Major diameter X: ", positive=True)
    depth = read_number("Thread depth (radial, major->minor): ", positive=True)
    first = read_number("First pass depth (radial): ", positive=True)
    tpi = read_number("Threads Per Inch (TPI): ", positive=True)
    z_start = read_coordinate("Thread start Z (clear of face): ")
    return build_threading(z_end, major_x, depth, first, tpi, z_start)


def get_parting():
    clear_screen()
    print(">> PARTING / CUTOFF <<")
    print("Parts the OD off at a Z. Feed to past-center to clear the part.")
    z = read_coordinate("Part-off Z position: ")
    x_od = read_number("Stock OD (diameter): ", positive=True)
    x_final = read_number("Cut to X diameter (0 to part fully off): ", nonnegative=True)
    f = read_number("Feed rate (in/rev -- program sets G99): ", positive=True)
    return build_parting(z, x_od, x_final, f)


def preflight_summary(prog_num, comment, wcs, tool, offset, operations):
    issues = []
    warnings = []

    if not str(comment or "").strip():
        issues.append("Program comment is blank.")
    if not operations:
        warnings.append("No machining operations were added; program will only contain header/footer.")
    if tool < 1 or tool > MAX_TOOL:
        issues.append(f"Tool {tool} is outside the allowed range 1-{MAX_TOOL}.")
    if offset < 0 or offset > MAX_OFFSET:
        issues.append(f"Offset {offset} is outside the allowed range 0-{MAX_OFFSET}.")
    if wcs not in WCS_OPTIONS:
        issues.append(f"Selected work offset {wcs!r} is invalid.")

    op_count = len(operations)
    has_contour = any("G71" in op for op in operations)
    has_face = any("G72" in op for op in operations)
    has_pattern = any("G73" in op for op in operations)
    has_groove = any("G75" in op for op in operations)
    has_thread = any("G76" in op for op in operations)
    has_drill = any("G83" in op and "CENTERLINE" in op.upper() for op in operations)
    has_parting = any("PARTING" in op.upper() for op in operations)
    has_facing = any("FACING" in op.upper() for op in operations)

    if has_thread:
        warnings.append("Threading (G76) parameters (lead angle, infeed method) are controller-specific; verify against the target machine before running.")
    if has_groove:
        warnings.append("Grooving assumes a square OD grooving tool; verify insert width against the programmed geometry.")
    if has_parting:
        warnings.append("Parting cuts fully through stock; verify a catcher/sub-spindle or that the part is clear to drop.")
    if has_contour or has_face:
        warnings.append("G71/G72 roughing: retract is Setting 73 and a missing D falls back to "
                        "Setting 72 -- check both on the machine. Type I profiles can't dip back "
                        "(no undercuts); use G73 for those. Verify clearance to the chuck/tailstock.")
    if has_pattern:
        warnings.append("G73 pattern repeat: I/K must match the actual casting/forging stock, "
                        "or the first passes cut air (too big) or bury the tool (too small).")

    print("\n=== PRE-FLIGHT CHECKS ===")
    print(f"Program: O{validate_program_number(prog_num):05d}")
    print(f"Comment: {sanitize_comment(comment) if comment else 'UNTITLED'}")
    print(f"WCS: {wcs}")
    print(f"Tool/Offset: T{tool:02d}{offset:02d}")
    print(f"Operations: {op_count}")
    print(f"G71: {has_contour}  G72: {has_face}  G73: {has_pattern}  Groove: {has_groove}  "
          f"Thread: {has_thread}  Drill: {has_drill}  Parting: {has_parting}  Facing: {has_facing}")
    if issues:
        print("\nISSUES:")
        for item in issues:
            print(f" - {item}")
    if warnings:
        print("\nWARNINGS:")
        for item in warnings:
            print(f" - {item}")
    if not issues:
        print("\nAll critical preflight checks passed.")
    else:
        print("\nCritical preflight issues remain.")

    return not issues


# --------------------------------------------------------------------------
# Save
# --------------------------------------------------------------------------

def safe_save(program_text, prog_num):
    filename = Path(f"O{validate_program_number(prog_num):05d}.nc")
    if filename.exists():
        answer = input(f"{filename} already exists. Overwrite? (y/n): ").strip().lower()
        if answer != "y":
            print("Save cancelled.")
            return False
    filename.write_text(program_text, encoding="ascii", newline="\n")
    print(f"Saved: {filename.resolve()}")
    return True


# --------------------------------------------------------------------------
# Main loop
# --------------------------------------------------------------------------

def run_vps():
    clear_screen()
    print("(-------------------------------)")
    print("(--- DIMAIO LATHE TERMINAL VPS ---)")
    print("(-------------------------------)")

    while True:
        try:
            prog_num = validate_program_number(input("Program Number (1-5 digits): "))
            break
        except ValueError as exc:
            print(f"Invalid program number: {exc}")

    comment = input("Comment/Name: ")
    tool = read_int(f"Initial Tool (1-{MAX_TOOL}): ", 1, MAX_TOOL)
    offset = read_int(f"Initial Offset (0-{MAX_OFFSET}): ", 0, MAX_OFFSET)
    while True:
        raw_wcs = input("Offset [G54-G59, G154 P1-P3] (default G54): ").strip() or "G54"
        try:
            wcs = validate_wcs(raw_wcs)
            break
        except ValueError as exc:
            print(exc)
    while True:
        try:
            spindle_block = choose_spindle()
            break
        except ValueError as exc:
            print(f"Invalid spindle setup: {exc}")

    header_gcode = generate_header(prog_num, comment, wcs, spindle_block, tool, offset)
    operations = []

    while True:
        clear_screen()
        print("--- OPERATION MENU ---")
        print(" [1] OD contour (G71)")
        print(" [2] Raw point moves")
        print(" [3] Drill cycle (centerline peck)")
        print(" [4] Facing")
        print(" [5] Grooving (G75)")
        print(" [7] Threading (G76)")
        print(" [8] Parting / cutoff")
        print(" [9] Face contour (G72)")
        print(" [10] Pattern repeat (G73)")
        print(" [6] Generate Code")
        choice = input("\nSelect: ").strip()
        if choice == "6":
            break
        if choice not in {"1", "2", "3", "4", "5", "7", "8", "9", "10"}:
            print("Choose 1-5 or 7-10, or 6 to generate.")
            input("Press Enter to continue...")
            continue
        try:
            if choice == "1":
                op = get_od_contour()
            elif choice == "9":
                op = get_face_contour()
            elif choice == "10":
                op = get_pattern_repeat()
            elif choice == "2":
                op = get_raw_points()
            elif choice == "3":
                op = get_drilling()
            elif choice == "4":
                op = get_facing()
            elif choice == "5":
                op = get_grooving()
            elif choice == "7":
                op = get_threading()
            else:
                op = get_parting()
            coolant_code = choose_coolant()
            operations.append(coolant_code + op)
        except (ValueError, OverflowError) as exc:
            print(f"\nOperation was not added: {exc}")
            input("Press Enter to return to the menu...")

    final_gcode = header_gcode + "".join(operations) + generate_footer()
    if not preflight_summary(prog_num, comment, wcs, tool, offset, operations):
        print("\nGeneration stopped. Correct the preflight issues before continuing.")
        return

    print(f"\n{cycle_time_summary(final_gcode)}")
    print(f"(Estimate only: per-rev feeds timed at each diameter's RPM incl. G96/G50, "
          f"{LATHE_RAPID_IPM:.0f} IPM rapids, {INDEX_SEC}s turret index, no acceleration.)")
    print("\nVERIFY IN A BACKPLOTTER AND ON THE TARGET MACHINE BEFORE RUNNING.")
    if input("Proceed with final generation and display? (y/n): ").strip().lower() != "y":
        print("Program generation cancelled.")
        return

    clear_screen()
    print("==================== GENERATED G-CODE ====================")
    print(final_gcode)
    print("==========================================================")
    print("VERIFY IN A BACKPLOTTER AND ON THE TARGET MACHINE BEFORE RUNNING.")
    if input("Save to NC file? (y/n): ").strip().lower() == "y":
        try:
            safe_save(final_gcode, prog_num)
        except (OSError, UnicodeError) as exc:
            print(f"Save failed: {exc}")


if __name__ == "__main__":
    run_vps()
