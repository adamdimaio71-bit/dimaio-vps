"""
Dimaio Haas Terminal VPS

- This is a G-code generator, not a machine simulator.
- Verify all output on the exact Haas control/model and in a suitable backplotter.
- Confirm work offsets, tool/length offsets, fixtures, stock, cutter data, and safe Z.
- G28, M06, M03/M05, M08/M09, G83, and G84 behavior can depend on machine/control setup.
- This script assumes a 2D VF 2 system for header generation.
- The script does not account for machine-specific variations in G-code interpretation.
-"Its kind of dog shit"-Ben

"""

import math
import os
import re
from pathlib import Path

WCS_OPTIONS = {f"G{54 + i}" for i in range(6)} | {"G154 P1", "G154 P2", "G154 P3"}
MAX_TOOL = 20
MAX_INPUT = 99999.9999

# Coolant per op, because fuck it lets get wet
COOLANT_OPTIONS = {
    "1": ("M08", "FLOOD COOLANT ON"),
    "2": ("M07", "MIST COOLANT ON"),
    "3": ("M09", "COOLANT OFF"),
}

# Four ways to make a hole. Pick the wrong one and you either fuck the drill or
# work-harden the bottom; the machine won't stop you from being an idiot.
DRILL_CYCLES = {
    "1": ("G83", "PECK DRILL, FULL RETRACT", "peck", False),
    "2": ("G73", "HIGH-SPEED PECK / CHIP BREAK", "peck", False),
    "3": ("G81", "STRAIGHT DRILL, NO PECK", "none", False),
    "4": ("G82", "DRILL WITH DWELL AT BOTTOM", "none", True),
}


def clear_screen():
    # Clear-screen commands are cosmetic; ignore failures in unsupported terminals.
    os.system("cls" if os.name == "nt" else "clear")


def parse_float(value, label):
    # The machine does not give a shit what we meant, only what number we sent it.
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a number.")
    if not math.isfinite(number):
        raise ValueError(f"{label} must be finite.")
    # A stray "1e12" used to sail through and come out as a 300-digit fucking
    # coordinate no controller on earth can read. 5.4 digits covers every
    # real input here (12000 RPM is the biggest legit number) and nothing else.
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
    # "Greater than zero" isn't enough: 0.00001 passes that and then prints as
    # Q0.0000. A zero peck or zero feed is an alarm, or worse, a stuck cycle.
    if round(value, decimals) <= 0:
        raise ValueError(f"{label} is too small to program: it would print as zero "
                         f"at {decimals} decimal places.")
    return value


def require_feed(value, label="Feed Rate"):
    # Plunges run at half feed and feeds print to 0.01, so the half has to
    # survive rounding too or the plunge line goes out as F0.00.
    value = require_positive(value, label)
    if round(value / 2, 2) <= 0:
        raise ValueError(f"{label} is too small: plunge moves run at half feed and "
                         "would print as F0.00 (use at least 0.01).")
    return value


# A real stepdown/stepover never needs more than this many passes. Without a
# ceiling, a too-small step (a typo, a stray extra zero, scientific notation)
# drives the pass-count loops below into effectively hanging the generator.
MAX_PASSES = 2000
# Each count can be under MAX_PASSES and the PRODUCT still be a monster: 215
# depth passes x 1365 rings = 293k full circles, a 29 MB program that takes a
# minute to generate. Cap the total too. A real pocket is a few hundred.
MAX_TOTAL_PASSES = 10000


def require_bounded_passes(count, label, limit=MAX_PASSES):
    if count > limit:
        raise ValueError(
            f"{label} would take {count} passes (limit {limit}); "
            "use a larger step or stepover value."
        )
    return count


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
    # Ask every time. Assuming flood on every op is how you drown a job that
    # needed to stay dry, so the operator gets to make the call.
    print("Coolant: [1] Flood M08  [2] Mist M07  [3] Off M09")
    while True:
        raw = input("Select coolant (1-3, default 1): ").strip() or "1"
        if raw in COOLANT_OPTIONS:
            code, label = COOLANT_OPTIONS[raw]
            return f"{code} ({label})\n"
        print("Choose 1, 2, or 3.")


def feeds_speeds_calc():
    # Just does the arithmetic so nobody's doing SFM math in their head and
    # eyeballing a feed. It prints numbers; it doesn't push them into the ops.
    clear_screen()
    print(">> FEEDS & SPEEDS CALCULATOR <<")
    print("Reference only. Confirm against tooling data and machine limits.")
    sfm = read_number("Cutting speed (SFM): ", positive=True)
    dia = read_number("Tool diameter (in): ", positive=True)
    flutes = read_int("Number of flutes: ", 1)
    chip = read_number("Chip load (in/tooth): ", positive=True)
    rpm = (sfm * 12.0) / (math.pi * dia)
    ipm = rpm * flutes * chip
    print(f"\n  RPM  = (SFM x 12) / (pi x dia)  = {rpm:.0f}")
    print(f"  Feed = RPM x flutes x chip load = {ipm:.1f} IPM")
    if rpm > 12000:
        print("  WARNING: RPM exceeds the assumed 12000 limit; reduce SFM or clamp RPM.")
    input("\nPress Enter to return to the menu...")


def validate_program_number(value):
    text = str(value).strip()
    if not re.fullmatch(r"\d{1,5}", text):
        raise ValueError("Program number must contain 1-5 digits.")
    number = int(text)
    if number <= 0:
        raise ValueError("Program number must be greater than zero.")
    return number


def sanitize_comment(comment, max_length=20):
    # Parentheses and control characters can break or alter a controller comment.
    cleaned = re.sub(r"[^A-Za-z0-9 _.-]", "", str(comment)).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return (cleaned or "UNTITLED")[:max_length].upper()


def validate_wcs(wcs):
    value = str(wcs).strip().upper()
    if value not in WCS_OPTIONS:
        raise ValueError(f"Unsupported work offset {value!r}. Allowed: {', '.join(sorted(WCS_OPTIONS))}")
    # Picking the wrong offset is a hell of a way to make the wrong part.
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

# Don't give a fuck, so we're assuming this is a VF-2 until the machine proves otherwise.
def validate_rpm(rpm):
    rpm = parse_float(rpm, "RPM")
    if not 1 <= rpm <= 12000:
        raise ValueError("RPM must be between 1 and 12000; confirm the machine/tool limits.")
    return int(rpm)


def generate_header(prog_num, comment, wcs="G54", spindle_speed=1200, tool=1):
    prog_num = validate_program_number(prog_num)
    comment = sanitize_comment(comment)
    wcs = validate_wcs(wcs)
    spindle_speed = validate_rpm(spindle_speed)
    tool = validate_tool(tool)
    return (
        "%\n"
        f"O{prog_num:05d} ({comment})\n"
        # G94 = feed per minute. Every F in here is in/min, so say so instead
        # of trusting whatever mode the last program left the control in.
        "G00 G90 G94 G17 G40 G49 G80 G20 (SAFETY - INCH MODE, FEED PER MIN)\n"
        f"T{tool} M06 (TOOL {tool})\n"
        f"{wcs} (WORK OFFSET)\n"
        f"S{spindle_speed} M03\n"
        f"G00 G43 H{tool:02d} Z1.0 (COOLANT SET PER-OP BELOW)\n"
    )

# This is a generic footholder so it will work in most new gen but some og controls dont like m09 , cause some people use air pumps
def generate_footer():
    return (
        "G00 Z1.0 M09\n"
        "G28 G91 Z0 M05 (VERIFY G28 RETURN BEHAVIOR)\n"
        "G28 X0 Y0\n"
        "G90\n"
        "M30\n"
        "%"
    )


# ---------------------------------------------------------------------------
# Pure builders: take parameters, return G-code. No console I/O. These are
# the single source of truth -- shared by the console wrappers below and by
# the GUI (dimaio_vps_gui.py).
# ---------------------------------------------------------------------------

def build_drilling(cycle_key, z, r, q, dwell, f, points):
    if cycle_key not in DRILL_CYCLES:
        raise ValueError("Choose a drill cycle of 1, 2, 3, or 4.")
    cycle, label, peck_mode, needs_dwell = DRILL_CYCLES[cycle_key]

    z = parse_float(z, "Final Z Depth")
    r = parse_float(r, "R Plane")
    q = require_printable(require_positive(q, "Q Peck"), "Q Peck") if peck_mode == "peck" else None
    dwell = require_nonnegative(dwell, "Dwell") if needs_dwell else None
    f = require_feed(f)
    if z >= r:
        raise ValueError("For this generator, final Z must be below the R plane.")
    if not points:
        raise ValueError("Add at least one hole.")

    body_code = f"(--- DRILL: {cycle} {label} ---)\nG90 G17\n"
    for count, (x_in, y_in) in enumerate(points):
        x = parse_float(x_in, "X")
        y = parse_float(y_in, "Y")
        if count == 0:
            # Facing may have left us at Z0.2; don't rapid across the stock like a dumbass.
            body_code += "G00 Z1.0 (VERIFY SAFE HEIGHT)\n"
            body_code += f"G00 X{x:.4f} Y{y:.4f}\n"
            cycle_line = f"{cycle} Z{z:.4f} R{r:.4f}"
            if q is not None:
                cycle_line += f" Q{q:.4f}"
            if dwell is not None:
                # Haas can't make up its damn mind whether P is seconds or
                # milliseconds; it's a setting, so check it before you trust it.
                cycle_line += f" P{dwell:.3f}"
            cycle_line += f" F{f:.2f}"
            if dwell is not None:
                cycle_line += " (VERIFY DWELL UNITS: SEC VS MS)"
            body_code += cycle_line + "\n"
        else:
            body_code += f"X{x:.4f} Y{y:.4f}\n"
    body_code += "G80\n"
    return body_code


def build_facing(ox, oy, length, width, z, dia, pct, f):
    ox = parse_float(ox, "Origin X offset")
    oy = parse_float(oy, "Origin Y offset")
    length = require_positive(length, "Part Length X")
    width = require_positive(width, "Part Width Y")
    z = parse_float(z, "Z Depth")
    dia = require_positive(dia, "Cutter Diameter")
    pct = require_positive(pct, "Stepover %") / 100.0
    f = require_feed(f)
    if pct > 1:
        raise ValueError("Stepover percentage must not exceed 100%.")
    step = dia * pct
    # Centerline positions ensure the cutter covers the part edges. The
    # approach/overrun is a setup assumption and must be checked for clamps.
    y_min = -oy - dia / 2.0
    y_max = width - oy + dia / 2.0
    pass_count = max(2, math.ceil((y_max - y_min) / step) + 1)
    require_bounded_passes(pass_count, "Facing pass count")
    y_positions = [y_min + i * (y_max - y_min) / (pass_count - 1) for i in range(pass_count)]
    sx = -ox - dia / 2.0 - 0.2
    ex = length - ox + dia / 2.0 + 0.2

    code = f"(--- FACING: {pass_count} PASSES; VERIFY CLAMP CLEARANCE ---)\nG90 G17\nG00 Z1.0\n"
    # Zigzagging saves a pointless trip across the part; this ain't a fucking shuttle service.
    left_to_right = True
    for y in y_positions:
        start_x, end_x = (sx, ex) if left_to_right else (ex, sx)
        code += f"G00 X{start_x:.4f} Y{y:.4f}\n"
        code += f"G01 Z{z:.4f} F{f / 2:.2f}\n"
        code += f"G01 X{end_x:.4f} F{f:.2f}\nG00 Z0.2\n"
        left_to_right = not left_to_right
    return code


def build_tapping(rpm, tpi, z, r, points):
    rpm = validate_rpm(rpm)
    tpi = require_positive(tpi, "Threads Per Inch")
    # RPM divided by TPI gives inch-per-minute feed; the math can't save a wrong tap.
    feed = require_printable(rpm / tpi, "Tapping feed (RPM / TPI)")
    z = parse_float(z, "Z Depth")
    r = parse_float(r, "R Plane")
    if z >= r:
        raise ValueError("For this generator, tapping depth must be below the R plane.")
    if not points:
        raise ValueError("Add at least one tap location.")

    body_code = f"(--- TAPPING: VERIFY RIGID-TAPPING CONFIGURATION ---)\nG90 G17 S{rpm} M03\n"
    for count, (x_in, y_in) in enumerate(points):
        x = parse_float(x_in, "X")
        y = parse_float(y_in, "Y")
        if count == 0:
            # Same deal after facing: get the tap up before hauling it across the part.
            body_code += "G00 Z1.0 (VERIFY SAFE HEIGHT)\n"
            body_code += f"G00 X{x:.4f} Y{y:.4f}\n"
            body_code += f"G84 Z{z:.4f} R{r:.4f} F{feed:.4f}\n"
        else:
            body_code += f"X{x:.4f} Y{y:.4f}\n"
    body_code += "G80\n"
    return body_code


def build_circular_pocket(mode, cx, cy, start_z, final_z, max_step, p_dia, t_dia, feed, stepover_pct=None):
    if mode not in {"1", "2"}:
        raise ValueError("Choose mode 1 or 2.")
    cx = parse_float(cx, "Center X")
    cy = parse_float(cy, "Center Y")
    start_z = parse_float(start_z, "Starting Z Surface")
    final_z = parse_float(final_z, "Final Z Floor Depth")
    max_step = require_positive(max_step, "Max Z Stepdown")
    p_dia = require_positive(p_dia, "Pocket Diameter")
    t_dia = require_positive(t_dia, "Tool Diameter")
    feed = require_feed(feed)
    if final_z >= start_z:
        raise ValueError("Final Z must be below the starting surface.")
    rad = (p_dia - t_dia) / 2.0
    if rad <= 0:
        raise ValueError("Tool diameter must be smaller than pocket diameter.")
    total_depth = start_z - final_z
    num_steps = math.ceil(total_depth / max_step)
    require_bounded_passes(num_steps, "Z stepdown count")
    actual_step = total_depth / num_steps
    clearance_z = start_z + 0.1000

    if mode == "2":
        stepover_pct = require_positive(stepover_pct, "Radial stepover %") / 100.0
        if stepover_pct > 0.8:
            raise ValueError("Keep radial stepover at 80% or less for clearing.")
        radial_step = t_dia * stepover_pct
        rings = require_bounded_passes(math.ceil(rad / radial_step), "Radial stepover count")
        require_bounded_passes(num_steps * rings, "Depth passes x rings", MAX_TOTAL_PASSES)
        # Work out from the middle one bite at a time; last ring lands on the
        # wall. Chew the whole radius in one pass and you'll hear about it.
        radii = []
        r_cut = radial_step
        while r_cut < rad:
            radii.append(r_cut)
            r_cut += radial_step
        radii.append(rad)

        code = "(--- CIRCULAR POCKET CLEAR: CONCENTRIC CIRCLES FROM CENTER ---)\nG90 G17\n"
        for index in range(num_steps):
            current_z = max(start_z - actual_step * (index + 1), final_z)
            code += f"(PASS {index + 1} AT Z {current_z:.4f})\n"
            code += f"G00 Z{clearance_z:.4f}\n"
            code += f"G00 X{cx:.4f} Y{cy:.4f}\n"
            code += f"G01 Z{current_z:.4f} F{feed / 2:.2f} (CENTER PLUNGE; VERIFY CENTER-CUTTING TOOL OR PREDRILL)\n"
            for r_cut in radii:
                code += f"G01 X{cx + r_cut:.4f} Y{cy:.4f} F{feed:.2f}\n"
                code += f"G03 X{cx + r_cut:.4f} Y{cy:.4f} I{-r_cut:.4f} J0.0000 F{feed:.2f} (FULL CIRCLE; VERIFY FORMAT)\n"
            code += f"G00 Z{clearance_z:.4f}\n\n"
        code += "G00 Z1.0 (VERIFY SAFE HEIGHT FOR SETUP)\n\n"
        return code

    edge_x = cx + rad
    code = "(--- CIRCULAR CONTOUR MULTI-DEPTH; NOT FULL POCKET CLEARING ---)\nG90 G17\n"
    for index in range(num_steps):
        current_z = max(start_z - actual_step * (index + 1), final_z)
        code += f"(PASS {index + 1} AT Z {current_z:.4f})\n"
        code += f"G00 Z{clearance_z:.4f}\n"
        code += f"G00 X{edge_x:.4f} Y{cy:.4f}\n"
        code += f"G01 Z{current_z:.4f} F{feed / 2:.2f} (VERIFY ENTRY METHOD)\n"
        # Full-circle I/J format is controller- and setting-dependent. Explicit
        # endpoint and J reduce ambiguity, but must be verified on the target Haas.
        code += f"G03 X{edge_x:.4f} Y{cy:.4f} I-{rad:.4f} J0.0000 F{feed:.2f} (VERIFY FULL CIRCLE FORMAT)\n"
        code += f"G00 Z{clearance_z:.4f}\n\n"
    code += "G00 Z1.0 (VERIFY SAFE HEIGHT FOR SETUP)\n\n"
    return code


def build_rectangular_pocket(mode, cx, cy, z, length, width, t_dia, f, max_step=None, stepover_pct=None):
    if mode not in {"1", "2"}:
        raise ValueError("Choose mode 1 or 2.")
    cx = parse_float(cx, "Center X")
    cy = parse_float(cy, "Center Y")
    z = parse_float(z, "Final Z")
    length = require_positive(length, "Length X")
    width = require_positive(width, "Width Y")
    t_dia = require_positive(t_dia, "Tool Dia")
    f = require_feed(f)
    if z >= 0:
        raise ValueError("Final Z must be below the Z0 surface.")
    hx, hy = (length - t_dia) / 2.0, (width - t_dia) / 2.0
    if hx <= 0 or hy <= 0:
        raise ValueError("Tool diameter must be smaller than both pocket dimensions.")
    x1, x2 = cx - hx, cx + hx
    y1, y2 = cy - hy, cy + hy

    if mode == "2":
        max_step = require_positive(max_step, "Max Z Stepdown")
        stepover_pct = require_positive(stepover_pct, "Stepover %") / 100.0
        if stepover_pct > 0.8:
            raise ValueError("Keep stepover at 80% or less for clearing.")
        step_y = t_dia * stepover_pct
        num_steps = math.ceil((0.0 - z) / max_step)
        require_bounded_passes(num_steps, "Z stepdown count")
        actual_step = (0.0 - z) / num_steps
        # Rows run clamp-to-clamp across the tool-center band so the walls
        # actually get touched; leave a gap and you're hand-filing it later.
        row_count = max(2, math.ceil((y2 - y1) / step_y) + 1)
        require_bounded_passes(row_count, "Row count")
        require_bounded_passes(num_steps * row_count, "Depth passes x rows", MAX_TOTAL_PASSES)
        rows = [y1 + i * (y2 - y1) / (row_count - 1) for i in range(row_count)]

        code = (
            f"(--- RECTANGULAR POCKET CLEAR: {num_steps} DEPTH x {row_count} ROWS ---)\n"
            "(VERIFY ENTRY: STRAIGHT PLUNGE AT CORNER; PREDRILL OR RAMP IF NEEDED)\n"
            "G90 G17\nG00 Z1.0\n"
        )
        for index in range(num_steps):
            current_z = max(0.0 - actual_step * (index + 1), z)
            code += f"(DEPTH PASS {index + 1} AT Z {current_z:.4f})\n"
            code += f"G00 X{x1:.4f} Y{rows[0]:.4f}\n"
            code += f"G01 Z{current_z:.4f} F{f / 2:.2f} (VERIFY ENTRY METHOD)\n"
            # Zigzag so we're cutting both directions instead of deadheading
            # back every row, then one lap round the walls to shave the scallops
            # the raster leaves behind. No sense making two trips for one cut.
            left_to_right = True
            for y in rows:
                start_x, end_x = (x1, x2) if left_to_right else (x2, x1)
                code += f"G01 X{start_x:.4f} Y{y:.4f} F{f:.2f}\n"
                code += f"G01 X{end_x:.4f} F{f:.2f}\n"
                left_to_right = not left_to_right
            code += f"G01 X{x1:.4f} Y{y1:.4f} F{f:.2f} (FINISH LAP)\n"
            code += f"G01 X{x2:.4f} Y{y1:.4f}\nG01 X{x2:.4f} Y{y2:.4f}\n"
            code += f"G01 X{x1:.4f} Y{y2:.4f}\nG01 X{x1:.4f} Y{y1:.4f}\n"
            code += "G00 Z0.1000\n\n"
        code += "G00 Z1.0 (VERIFY SAFE HEIGHT FOR SETUP)\n"
        return code

    points = [(x2, y1), (x2, y2), (x1, y2), (x1, y1)]
    perimeter = 2 * ((x2 - x1) + (y2 - y1))
    ramp_start_z = 0.010

    code = (
        "(--- RECTANGULAR PERIMETER PATH; NOT FULL POCKET CLEARING ---)\n"
        "G90 G17\n"
        f"G00 Z1.0\nG00 X{x1:.4f} Y{y1:.4f}\n"
        f"G00 Z{ramp_start_z:.4f} (RAMP START 0.010 ABOVE Z0)\n"
    )
    # Give the cutter a runway; plunging into the middle is a dumb way to start.
    # One lap gets to depth, then we get the hell out without crossing the pocket.
    previous_x, previous_y = x1, y1
    distance = 0.0
    for x, y in points:
        distance += abs(x - previous_x) + abs(y - previous_y)
        ramp_z = ramp_start_z + (z - ramp_start_z) * distance / perimeter
        code += f"G01 X{x:.4f} Y{y:.4f} Z{ramp_z:.4f} F{f:.2f}\n"
        previous_x, previous_y = x, y
    code += "G00 Z1.0 (RETRACT AT PERIMETER; VERIFY SAFE HEIGHT)\n"
    return code


def build_profile(start_z, final_z, max_step, f, use_comp, comp_side, d, plunge_x, plunge_y, points, closed):
    start_z = parse_float(start_z, "Starting Z Surface")
    final_z = parse_float(final_z, "Final Z Floor Depth")
    max_step = require_positive(max_step, "Max Z Stepdown")
    f = require_feed(f)
    if final_z >= start_z:
        raise ValueError("Final Z must be below the starting surface.")

    # Cutter comp lets the control push the tool off the line by the radius in the
    # D register, so your points can be the actual part edge. Comp off means the
    # points ARE the tool center and you eat the radius yourself.
    comp_code = None
    if use_comp:
        if comp_side not in {"1", "2"}:
            raise ValueError("Choose comp side 1 (G41) or 2 (G42).")
        comp_code = "G41" if comp_side == "1" else "G42"
        d = validate_tool(d)  # same 1..MAX_TOOL register range as a tool number

    plunge_x = parse_float(plunge_x, "Plunge X")
    plunge_y = parse_float(plunge_y, "Plunge Y")

    if len(points) < 2:
        raise ValueError("A profile needs at least two points.")
    points = [(parse_float(x, "X"), parse_float(y, "Y")) for x, y in points]

    total_depth = start_z - final_z
    num_steps = math.ceil(total_depth / max_step)
    require_bounded_passes(num_steps, "Z stepdown count")
    require_bounded_passes(num_steps * len(points), "Depth passes x profile points", MAX_TOTAL_PASSES)
    actual_step = total_depth / num_steps
    clearance_z = start_z + 0.1000
    first_x, first_y = points[0]

    comp_note = (
        f"CUTTER COMP {comp_code} D{d:02d}; POINTS ARE THE PART EDGE"
        if use_comp
        else "TOOL-CENTER PATH; NO CUTTER COMP APPLIED"
    )
    code = (
        f"(--- PROFILE: {len(points)} POINTS x {num_steps} DEPTH PASSES ---)\n"
        f"({comp_note}. VERIFY ON MACHINE.)\n"
        "G90 G17\n"
        f"G00 Z{clearance_z:.4f}\n"
        f"G00 X{plunge_x:.4f} Y{plunge_y:.4f} (SAFE LEAD-IN POSITION)\n"
    )
    for index in range(num_steps):
        current_z = max(start_z - actual_step * (index + 1), final_z)
        code += f"(DEPTH PASS {index + 1} AT Z {current_z:.4f})\n"
        # Over the safe spot, drop to depth, then feed onto the profile. With comp
        # on, this lead-in move is where the control ramps the tool off the line.
        code += f"G00 X{plunge_x:.4f} Y{plunge_y:.4f}\n"
        code += f"G01 Z{current_z:.4f} F{f / 2:.2f} (PLUNGE IN SAFE AREA)\n"
        if use_comp:
            code += f"G01 {comp_code} D{d:02d} X{first_x:.4f} Y{first_y:.4f} F{f:.2f} (COMP ON, LEAD IN)\n"
        else:
            code += f"G01 X{first_x:.4f} Y{first_y:.4f} F{f:.2f} (LEAD IN TO PROFILE)\n"
        for x, y in points[1:]:
            code += f"G01 X{x:.4f} Y{y:.4f} F{f:.2f}\n"
        if closed:
            code += f"G01 X{first_x:.4f} Y{first_y:.4f} F{f:.2f} (CLOSE PROFILE)\n"
        # Retract out first, then cancel comp on the way back to the safe point so
        # the control never drags a comped tool straight through the finished wall.
        code += f"G00 Z{clearance_z:.4f} (RETRACT OUT)\n"
        if use_comp:
            code += f"G00 G40 X{plunge_x:.4f} Y{plunge_y:.4f} (CANCEL COMP, BACK TO SAFE POINT)\n\n"
        else:
            code += f"G00 X{plunge_x:.4f} Y{plunge_y:.4f} (BACK TO SAFE POINT)\n\n"
    code += "G00 Z1.0 (VERIFY SAFE HEIGHT FOR SETUP)\n"
    return code


# ---- Bolt-hole circle ------------------------------------------------------

MAX_BOLT_HOLES = 360


def bolt_circle_points(cx, cy, diameter, count, start_angle=0.0):
    # Evenly spaced holes on a circle, counter-clockwise from +X (standard
    # print convention: hole 1 sits at start_angle). Beats typing 12 sets of
    # trig-by-hand coordinates and fat-fingering hole 7.
    cx = parse_float(cx, "Bolt circle center X")
    cy = parse_float(cy, "Bolt circle center Y")
    diameter = require_positive(diameter, "Bolt circle diameter")
    start = parse_float(start_angle, "Start angle")
    try:
        n = float(count)
    except (TypeError, ValueError):
        raise ValueError(f"Hole count must be a whole number from 1 to {MAX_BOLT_HOLES}.")
    if not math.isfinite(n) or n != int(n) or not 1 <= n <= MAX_BOLT_HOLES:
        raise ValueError(f"Hole count must be a whole number from 1 to {MAX_BOLT_HOLES}.")
    n = int(n)
    r = diameter / 2.0
    points = []
    for i in range(n):
        a = math.radians(start + 360.0 * i / n)
        # +0.0 turns -0.0 into 0.0 so a hole on an axis prints as X0.0000
        points.append((round(cx + r * math.cos(a), 4) + 0.0, round(cy + r * math.sin(a), 4) + 0.0))
    return points


# ---- Cycle-time estimate ---------------------------------------------------
# Assumptions, stated loud because the number is only as good as these:
#   - VF-2 rapids at 1000 in/min on X/Y/Z; rapids move each axis at full
#     speed independently, so a rapid takes as long as its longest axis move.
#   - Feeds are in/min (G94, set in the header).
#   - Canned cycles return to the initial Z between holes (G98, Haas default).
#   - Tool change ~4.2 s chip-to-chip. G28 home moves aren't timed (machine
#     home isn't in the program, so there's no distance to measure).
# Acceleration isn't modeled, so short choppy moves run longer in real life.

RAPID_IPM = 1000.0
TOOL_CHANGE_SEC = 4.2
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


def estimate_cycle_time(gcode, rapid_ipm=RAPID_IPM, tool_change_sec=TOOL_CHANGE_SEC):
    """Estimate run time for a mill program. Never raises on any text input --
    hand-edited garbage just produces warnings and a smaller number."""
    x = y = z = 0.0
    motion = None
    feed = None
    absolute = True
    cycle = None
    cyc_z = cyc_r = cyc_q = cyc_p = None
    initial_z = 0.0
    totals = dict(cut_sec=0.0, rapid_sec=0.0, dwell_sec=0.0, cut_in=0.0, rapid_in=0.0)
    tool_changes = 0
    holes = 0
    warnings = set()

    def rapid(dx, dy, dz):
        totals["rapid_in"] += math.sqrt(dx * dx + dy * dy + dz * dz)
        totals["rapid_sec"] += max(abs(dx), abs(dy), abs(dz)) / rapid_ipm * 60.0

    def cut(length):
        totals["cut_in"] += length
        if feed:
            totals["cut_sec"] += length / feed * 60.0
        else:
            warnings.add("Feed move with no F word; its time isn't counted.")

    def do_hole(nx, ny):
        nonlocal x, y, z, holes
        rapid(nx - x, ny - y, 0.0)
        x, y = nx, ny
        depth = cyc_r - cyc_z
        if depth <= 0:
            warnings.add("Canned cycle with Z at or above R; hole skipped.")
            return
        rapid(0.0, 0.0, max(initial_z - cyc_r, 0.0))
        if cycle == 84:
            cut(2.0 * depth)  # rigid tap feeds in and back out at the same F
        else:
            cut(depth)
        if cycle == 83 and cyc_q and cyc_q > 0:
            n = math.ceil(depth / cyc_q)
            # Each extra peck rapids out to R and back down: 2*k*q for k=1..n-1
            # -- closed form, so a hand-typed Q0.00001 can't loop forever.
            extra = cyc_q * n * (n - 1)
            totals["rapid_in"] += extra
            totals["rapid_sec"] += extra / rapid_ipm * 60.0
        elif cycle == 83:
            warnings.add("G83 with no Q peck; timed as a straight drill.")
        if cycle == 82 and cyc_p:
            totals["dwell_sec"] += cyc_p
        rapid(0.0, 0.0, max(initial_z, cyc_r) - cyc_z)
        z = max(initial_z, cyc_r)
        holes += 1

    for raw in str(gcode).splitlines():
        s = _strip_comments(raw).upper()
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
        if not (gs or ms or vals):
            continue
        if 6 in ms:
            tool_changes += 1
        if 90 in gs:
            absolute = True
        if 91 in gs:
            absolute = False
        if 28 in gs:
            continue
        if "F" in vals and vals["F"] > 0:
            feed = vals["F"]
        if 80 in gs:
            cycle = None
        for gv in gs:
            if gv in (0, 1, 2, 3):
                motion = int(gv)

        def target():
            if absolute:
                return vals.get("X", x), vals.get("Y", y), vals.get("Z", z)
            return x + vals.get("X", 0.0), y + vals.get("Y", 0.0), z + vals.get("Z", 0.0)

        new_cycle = next((int(gv) for gv in gs if gv in (73, 81, 82, 83, 84)), None)
        if new_cycle is not None:
            if "Z" not in vals or "R" not in vals:
                warnings.add("Canned cycle missing Z or R; not timed.")
                cycle = None
                continue
            cycle = new_cycle
            cyc_z, cyc_r = vals["Z"], vals["R"]
            cyc_q, cyc_p = vals.get("Q"), vals.get("P")
            initial_z = z
            nx = vals.get("X", x) if absolute else x + vals.get("X", 0.0)
            ny = vals.get("Y", y) if absolute else y + vals.get("Y", 0.0)
            do_hole(nx, ny)
            continue
        if cycle is not None and ("X" in vals or "Y" in vals) and not any(gv in (0, 1, 2, 3) for gv in gs):
            nx, ny, _ = target()
            do_hole(nx, ny)
            continue
        if not any(k in vals for k in ("X", "Y", "Z")):
            continue
        nx, ny, nz = target()
        if motion == 0:
            rapid(nx - x, ny - y, nz - z)
        elif motion == 1:
            cut(math.sqrt((nx - x) ** 2 + (ny - y) ** 2 + (nz - z) ** 2))
        elif motion in (2, 3):
            dz = nz - z
            if "I" in vals or "J" in vals:
                cxa, cya = x + vals.get("I", 0.0), y + vals.get("J", 0.0)
                r = math.hypot(x - cxa, y - cya)
                if abs(nx - x) < 1e-9 and abs(ny - y) < 1e-9:
                    sweep = 2 * math.pi
                else:
                    a0 = math.atan2(y - cya, x - cxa)
                    a1 = math.atan2(ny - cya, nx - cxa)
                    sweep = (a0 - a1) if motion == 2 else (a1 - a0)
                    sweep %= 2 * math.pi
                arc_xy = r * sweep
            elif "R" in vals and vals["R"] != 0:
                r = abs(vals["R"])
                chord = math.hypot(nx - x, ny - y)
                half = min(1.0, chord / (2 * r))
                ang = 2 * math.asin(half)
                if vals["R"] < 0:
                    ang = 2 * math.pi - ang
                arc_xy = r * ang
            else:
                arc_xy = math.hypot(nx - x, ny - y)
                warnings.add("Arc with no I/J/R; timed as a straight line.")
            cut(math.hypot(arc_xy, dz))
        x, y, z = nx, ny, nz

    total = (totals["cut_sec"] + totals["rapid_sec"] + totals["dwell_sec"]
             + tool_changes * tool_change_sec)
    return dict(total_sec=total, tool_changes=tool_changes, holes=holes,
                warnings=sorted(warnings), **totals)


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


def read_bolt_circle():
    print("\nBolt circle (holes evenly spaced, counter-clockwise from +X):")
    cx = read_coordinate("  Center X: ")
    cy = read_coordinate("  Center Y: ")
    dia = read_number("  Bolt circle diameter: ", positive=True)
    count = read_int(f"  Number of holes (1-{MAX_BOLT_HOLES}): ", 1, MAX_BOLT_HOLES)
    start = read_number("  Start angle in degrees (0 = +X): ")
    points = bolt_circle_points(cx, cy, dia, count, start)
    print(f"  Added {len(points)} holes.")
    return points

def get_drilling():
    clear_screen()
    print(">> DRILLING CYCLE <<")
    print(" [1] G83 peck drill (full retract)")
    print(" [2] G73 high-speed peck (chip break)")
    print(" [3] G81 straight drill (no peck)")
    print(" [4] G82 drill with dwell at bottom")
    while True:
        sel = input("Select cycle (1-4, default 1): ").strip() or "1"
        if sel in DRILL_CYCLES:
            break
        print("Choose 1, 2, 3, or 4.")
    _, _, peck_mode, needs_dwell = DRILL_CYCLES[sel]

    z = read_number("Final Z Depth (negative for below Z0): ")
    r = read_number("R Plane: ")
    q = read_number("Q Peck (positive): ", positive=True) if peck_mode == "peck" else None
    dwell = read_number("Dwell at bottom (seconds): ", nonnegative=True) if needs_dwell else None
    f = read_number("Feed Rate (IPM): ", positive=True)

    # Keep asking until "done"; counting holes by hand is busywork enough already.
    points = []
    while True:
        x_in = input(f"Hole #{len(points) + 1} X (or 'bc' for bolt circle, 'done'): ").strip().lower()
        if x_in == "done":
            break
        if x_in == "bc":
            points.extend(read_bolt_circle())
            continue
        x = parse_float(x_in, "X")
        y = read_coordinate("Y Coordinate: ")
        points.append((x, y))
    if not points:
        print("No holes added.")
        return ""
    return build_drilling(sel, z, r, q, dwell, f, points)


def get_facing():
    clear_screen()
    print(">> MULTI-PASS FACING <<")
    ox = read_number("Origin X offset: ")
    oy = read_number("Origin Y offset: ")
    length = read_number("Part Length X: ", positive=True)
    width = read_number("Part Width Y: ", positive=True)
    z = read_number("Z Depth (usually negative): ")
    dia = read_number("Cutter Diameter: ", positive=True)
    pct = read_number("Stepover % (greater than 0 and up to 100): ", positive=True)
    f = read_number("Feed Rate (IPM): ", positive=True)
    return build_facing(ox, oy, length, width, z, dia, pct, f)


def get_tapping():
    clear_screen()
    print(">> RIGID TAPPING (G84) <<")
    rpm = validate_rpm(read_number("RPM: ", positive=True))
    tpi = read_number("Threads Per Inch (TPI): ", positive=True)
    z = read_number("Z Depth (negative for below Z0): ")
    r = read_number("R Plane: ")

    points = []
    while True:
        x_in = input(f"Tap #{len(points) + 1} X (or 'bc' for bolt circle, 'done'): ").strip().lower()
        if x_in == "done":
            break
        if x_in == "bc":
            points.extend(read_bolt_circle())
            continue
        x = parse_float(x_in, "X")
        y = read_coordinate("Y Coordinate: ")
        points.append((x, y))
    if not points:
        print("No tap locations added.")
        return ""
    return build_tapping(rpm, tpi, z, r, points)


def get_circular_pocket():
    clear_screen()
    print(">> CIRCULAR POCKET <<")
    print(" [1] Contour only (single circular path per depth)")
    print(" [2] Clear pocket (concentric circles from center out)")
    mode = input("Select mode (1-2, default 1): ").strip() or "1"
    if mode not in {"1", "2"}:
        raise ValueError("Choose 1 or 2.")
    cx = read_number("Center X: ")
    cy = read_number("Center Y: ")
    start_z = read_number("Starting Z Surface (e.g. 0.0): ")
    final_z = read_number("Final Z Floor Depth (below surface): ")
    max_step = read_number("Max Z Stepdown Amount (positive): ", positive=True)
    p_dia = read_number("Pocket Diameter: ", positive=True)
    t_dia = read_number("Tool Diameter: ", positive=True)
    feed = read_number("Feed Rate (IPM): ", positive=True)
    stepover_pct = None
    if mode == "2":
        stepover_pct = read_number("Radial stepover % of tool dia (0-80): ", positive=True)
    return build_circular_pocket(mode, cx, cy, start_z, final_z, max_step, p_dia, t_dia, feed, stepover_pct)


def get_rectangular_pocket():
    clear_screen()
    print(">> RECTANGULAR POCKET <<")
    print(" [1] Perimeter path only (ramped single lap)")
    print(" [2] Clear pocket (back-and-forth raster, multi-depth)")
    mode = input("Select mode (1-2, default 1): ").strip() or "1"
    if mode not in {"1", "2"}:
        raise ValueError("Choose 1 or 2.")
    cx = read_number("Center X: ")
    cy = read_number("Center Y: ")
    z = read_number("Final Z (below Z0 surface): ")
    length = read_number("Length X: ", positive=True)
    width = read_number("Width Y: ", positive=True)
    t_dia = read_number("Tool Dia: ", positive=True)
    f = read_number("Feed Rate: ", positive=True)
    max_step = stepover_pct = None
    if mode == "2":
        max_step = read_number("Max Z Stepdown Amount (positive): ", positive=True)
        stepover_pct = read_number("Stepover % of tool dia (0-80): ", positive=True)
    return build_rectangular_pocket(mode, cx, cy, z, length, width, t_dia, f, max_step, stepover_pct)


def get_profile():
    clear_screen()
    print(">> PROFILE / CONTOUR (MULTI-DEPTH) <<")
    print("Enter the points you want the cutter to follow (the finished edge).")
    start_z = read_number("Starting Z Surface (e.g. 0.0): ")
    final_z = read_number("Final Z Floor Depth (below surface): ")
    max_step = read_number("Max Z Stepdown Amount (positive): ", positive=True)
    f = read_number("Feed Rate (IPM): ", positive=True)

    # Cutter comp lets the control push the tool off the line by the radius in the
    # D register, so your points can be the actual part edge. Comp off means the
    # points ARE the tool center and you eat the radius yourself.
    use_comp = input("Use cutter comp (G41/G42)? (y/n): ").strip().lower() == "y"
    comp_side = None
    d = None
    if use_comp:
        comp_side = input("Comp side: [1] G41 left  [2] G42 right (default 1): ").strip() or "1"
        d = read_int("D offset register (1-20): ", 1, MAX_TOOL)

    # Plunge somewhere clear of the finished wall; punching the Z move straight
    # into the profile leaves a dimple right where the part is supposed to be nice.
    print("\nSafe lead-in / plunge point (clear of the part):")
    plunge_x = read_number("Plunge X: ")
    plunge_y = read_number("Plunge Y: ")

    print("\nProfile points. Type 'done' when finished.")
    points = []
    while True:
        x_in = input(f"Point #{len(points) + 1} X (or 'done'): ").strip().lower()
        if x_in == "done":
            break
        x = parse_float(x_in, "X")
        y = read_coordinate("Y Coordinate: ")
        points.append((x, y))

    closed = input("Closed profile (return to first point)? (y/n): ").strip().lower() == "y"
    return build_profile(start_z, final_z, max_step, f, use_comp, comp_side, d,
                         plunge_x, plunge_y, points, closed)


def change_tool_block(tool, rpm):
    tool = validate_tool(tool)
    rpm = validate_rpm(rpm)
    return (
        "\nM01 (OPTIONAL STOP)\n"
        f"T{tool} M06 (TOOL CHANGE)\n"
        f"S{rpm} M03\n"
        f"G00 G43 H{tool:02d} Z1.0 (COOLANT SET PER-OP BELOW)\n"
    )


def safe_save(program_text, prog_num):
    filename = Path(f"O{validate_program_number(prog_num):05d}.nc")
    if filename.exists():
        # Overwriting someone's program without asking is a real shitty surprise.
        answer = input(f"{filename} already exists. Overwrite? (y/n): ").strip().lower()
        if answer != "y":
            print("Save cancelled.")
            return False
    filename.write_text(program_text, encoding="ascii", newline="\n")
    print(f"Saved: {filename.resolve()}")
    return True


def preflight_summary(prog_num, comment, wcs, tool, rpm, operations):
    issues = []
    warnings = []

    if not str(comment or "").strip():
        issues.append("Program comment is blank.")
    if not operations:
        warnings.append("No machining operations were added; program will only contain header/footer.")
    if tool < 1 or tool > MAX_TOOL:
        issues.append(f"Initial tool {tool} is outside the allowed range 1-{MAX_TOOL}.")
    if rpm < 1 or rpm > 12000:
        issues.append("Initial RPM is outside the validated Haas range of 1-12000.")
    if wcs not in WCS_OPTIONS:
        issues.append(f"Selected work offset {wcs!r} is invalid.")

    op_count = len(operations)
    has_drill = any(any(c in op for c in ("G81", "G82", "G83", "G73")) for op in operations)
    has_tap = any("G84" in op for op in operations)
    has_facing = any("FACING" in op.upper() for op in operations)
    has_circular = any("CIRCULAR" in op.upper() for op in operations)
    has_rect = any("RECTANGULAR" in op.upper() for op in operations)
    has_profile = any("PROFILE" in op.upper() for op in operations)

    if has_drill and not any("G80" in op for op in operations):
        warnings.append("At least one drilling operation was added without an explicit G80 finish block.")
    if has_tap:
        warnings.append("Rigid tapping requires the controller to be configured for synchronized tapping; verify spindle/tooling before running.")
    if has_facing:
        warnings.append("Facing operations depend on clamp clearance and stock edges; verify the approach path before machining.")
    if has_circular or has_rect:
        warnings.append("Pocket/perimeter routines are contour-only helpers and may not clear full stock; verify cutter engagement and final depth.")
    if has_profile:
        warnings.append("Profile: if cutter comp (G41/G42) is used, confirm the D register holds the correct radius and the lead-in point gives room to ramp comp on; if comp is off, points are tool-center. Verify the safe lead-in point clears all clamps.")

    print("\n=== PRE-FLIGHT CHECKS ===")
    print(f"Program: O{validate_program_number(prog_num):05d}")
    print(f"Comment: {sanitize_comment(comment) if comment else 'UNTITLED'}")
    print(f"WCS: {wcs}")
    print(f"Tool: T{tool}")
    print(f"RPM: {rpm}")
    print(f"Operations: {op_count}")
    print(f"Drill: {has_drill}  Tap: {has_tap}  Facing: {has_facing}")
    print(f"Circular: {has_circular}  Rectangular: {has_rect}  Profile: {has_profile}")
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


def run_vps():
    clear_screen()
    print("(-------------------------------)")
    print("(--- MARCKOV TERMINAL VPS ---)")
    print("(-------------------------------)")

    while True:
        try:
            prog_num = validate_program_number(input("Program Number (1-5 digits): "))
            break
        except ValueError as exc:
            print(f"Invalid program number: {exc}")

    comment = input("Comment/Name: ")
    tool = read_int("Initial Tool (1-20): ", 1, MAX_TOOL)
    while True:
        try:
            rpm = validate_rpm(read_number("Initial RPM: ", positive=True))
            break
        except ValueError as exc:
            print(f"Invalid RPM: {exc}")
    while True:
        raw_wcs = input("Offset [G54-G59, G154 P1-P3] (default G54): ").strip() or "G54"
        try:
            wcs = validate_wcs(raw_wcs)
            break
        except ValueError as exc:
            print(exc)

    header_gcode = generate_header(prog_num, comment, wcs, rpm, tool)
    operations = []
    active_tool, active_rpm = tool, rpm

    while True:
        clear_screen()
        print("--- OPERATION MENU ---")
        print(" [1] Drilling")
        print(" [2] Facing")
        print(" [3] Tapping")
        print(" [4] Circular pocket")
        print(" [5] Rectangular pocket")
        print(" [8] Profile / contour (multi-depth)")
        print(" [7] Feeds & speeds calculator")
        print(" [6] Generate Code")
        choice = input("\nSelect (1-8): ").strip()
        if choice == "6":
            break
        if choice == "7":
            feeds_speeds_calc()
            continue
        if choice not in {"1", "2", "3", "4", "5", "8"}:
            print("Choose a number from 1 to 8.")
            input("Press Enter to continue...")
            continue

        pending_tool_change = ""
        proposed_tool, proposed_rpm = active_tool, active_rpm
        if input(f"Use current tool T{active_tool} at {active_rpm} RPM? (y/n): ").strip().lower() != "y":
            proposed_tool = read_int("New Tool # (1-20): ", 1, MAX_TOOL)
            while True:
                try:
                    proposed_rpm = validate_rpm(read_number("New RPM: ", positive=True))
                    break
                except ValueError as exc:
                    print(f"Invalid RPM: {exc}")
            pending_tool_change = change_tool_block(proposed_tool, proposed_rpm)

        try:
            if choice == "1":
                op = get_drilling()
            elif choice == "2":
                op = get_facing()
            elif choice == "3":
                op = get_tapping()
            elif choice == "4":
                op = get_circular_pocket()
            elif choice == "5":
                op = get_rectangular_pocket()
            else:
                op = get_profile()
            if not op:
                input("Press Enter to return to the menu...")
                continue
            coolant_code = choose_coolant()
            operations.append(pending_tool_change + coolant_code + op)
            # Commit tool state only after the operation has been generated and queued.
            # A failed operation doesn't get to pretend we changed tools.
            active_tool, active_rpm = proposed_tool, proposed_rpm
        except (ValueError, OverflowError) as exc:
            print(f"\nOperation was not added: {exc}")
            input("Press Enter to return to the menu...")

    final_gcode = header_gcode + "".join(operations) + generate_footer()
    if not preflight_summary(prog_num, comment, wcs, tool, rpm, operations):
        print("\nGeneration stopped. Correct the preflight issues before continuing.")
        return

    print(f"\n{cycle_time_summary(final_gcode)}")
    print(f"(Estimate only: assumes {RAPID_IPM:.0f} IPM rapids, {TOOL_CHANGE_SEC}s tool changes, "
          "no acceleration.)")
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
