"""Tests for the bolt-circle pattern and cycle-time estimate features."""
import builtins
import contextlib
import io
import math
import random
import re
import time
from _common import check, expect_valueerror, find, finish, shown
import tkinter as tk
import dimaio_haas_vps as mill
import dimaio_vps_gui as g


def close(a, b, tol=1e-6, what=""):
    assert abs(a - b) <= tol, f"{what} expected {b}, got {a}"


# =================== bolt circle (core) ===================
def t_bc_six():
    pts = mill.bolt_circle_points(0, 0, 2.0, 6, 0)
    assert len(pts) == 6
    want = [(round(math.cos(math.radians(60 * i)), 4) + 0.0, round(math.sin(math.radians(60 * i)), 4) + 0.0) for i in range(6)]
    assert pts == want, pts
    assert pts[0] == (1.0, 0.0) and pts[3] == (-1.0, 0.0)
check("BOLT CIRCLE: 6 holes on 2.0 dia, CCW from +X", t_bc_six)


def t_bc_offset_rotated():
    pts = mill.bolt_circle_points(3.0, -1.5, 4.0, 4, 45)
    for (px, py), ang in zip(pts, (45, 135, 225, 315)):
        close(px, round(3.0 + 2.0 * math.cos(math.radians(ang)), 4), what="x")
        close(py, round(-1.5 + 2.0 * math.sin(math.radians(ang)), 4), what="y")
        close(math.hypot(px - 3.0, py + 1.5), 2.0, tol=1e-4, what="radius")
check("BOLT CIRCLE: offset center + 45 deg start, every hole on the radius", t_bc_offset_rotated)


def t_bc_no_negative_zero():
    for px, py in mill.bolt_circle_points(0, 0, 2.0, 4, 0):
        for v in (px, py):
            assert math.copysign(1, v) == 1 or v != 0, "negative zero leaked"
    code = mill.build_drilling("1", -0.5, 0.1, 0.1, None, 5, mill.bolt_circle_points(0, 0, 2.0, 4, 0))
    assert "-0.0000" not in code, "negative zero printed in G-code"
check("BOLT CIRCLE: holes on an axis print as 0.0000, never -0.0000", t_bc_no_negative_zero)

for bad, why in ((("0", "0", "0", 6, 0), "zero dia"), (("0", "0", "-2", 6, 0), "negative dia"),
                 (("0", "0", "2", 0, 0), "zero holes"), (("0", "0", "2", 2.5, 0), "fractional count"),
                 (("0", "0", "2", 361, 0), "too many holes"), (("0", "0", "2", "abc", 0), "text count"),
                 (("0", "0", "2", None, 0), "None count"), (("0", "0", "2", float("inf"), 0), "inf count"),
                 (("x", "0", "2", 6, 0), "bad center"), (("0", "0", "2", 6, "nan"), "nan angle"),
                 (("0", "0", "1e12", 6, 0), "absurd dia")):
    check(f"BOLT CIRCLE: rejects {why}", lambda b=bad: expect_valueerror(mill.bolt_circle_points, *b))

check("BOLT CIRCLE: 360 holes accepted, single hole accepted", lambda: (
    len(mill.bolt_circle_points(0, 0, 10, 360)) == 360 and len(mill.bolt_circle_points(1, 1, 1, 1)) == 1) or
    (_ for _ in ()).throw(AssertionError()))


def t_bc_into_tapping():
    pts = mill.bolt_circle_points(0, 0, 3.0, 8, 22.5)
    code = mill.build_tapping(600, 20, -0.6, 0.1, pts)
    assert code.count("G84") == 1 and len(re.findall(r"^X[-\d.]+ Y[-\d.]+$", code, re.M)) == 7
check("BOLT CIRCLE: 8 holes feed straight into a G84 tapping cycle", t_bc_into_tapping)


# =================== cycle-time estimate (core) ===================
def est(text, **kw):
    return mill.estimate_cycle_time(text, **kw)


def t_feed():
    e = est("G90\nG01 X10 F10")
    close(e["cut_in"], 10); close(e["cut_sec"], 60)
check("ESTIMATE: 10 in feed at 10 IPM = 60 s", t_feed)


def t_rapid_max_axis():
    e = est("G90\nG00 X10 Y5 Z-2")
    close(e["rapid_sec"], 10 / 1000 * 60, what="rapid uses longest axis")
    close(e["rapid_in"], math.sqrt(100 + 25 + 4))
check("ESTIMATE: rapid time follows the longest axis (non-interpolated)", t_rapid_max_axis)


def t_full_circle():
    e = est("G90\nG00 X1 Y0\nG03 X1 Y0 I-1 J0 F6.283185307")
    close(e["cut_in"], 2 * math.pi, 1e-6); close(e["cut_sec"], 60, 1e-3)
check("ESTIMATE: full-circle G03 = 2*pi*r", t_full_circle)


def t_arc_directions():
    ccw = est("G90\nG00 X1 Y0\nG03 X0 Y1 I-1 J0 F1")
    cw = est("G90\nG00 X1 Y0\nG02 X0 Y1 I-1 J0 F1")
    close(ccw["cut_in"], math.pi / 2, 1e-9, "G03 quarter")
    close(cw["cut_in"], 3 * math.pi / 2, 1e-9, "G02 three-quarter")
check("ESTIMATE: G02 vs G03 sweep the correct way round", t_arc_directions)


def t_r_arc_and_helix():
    e = est("G90\nG00 X0 Y0\nG02 X2 Y0 R1 F1")
    close(e["cut_in"], math.pi, 1e-9, "R semicircle")
    h = est("G90\nG00 X1 Y0 Z0\nG03 X1 Y0 Z-1 I-1 J0 F1")
    close(h["cut_in"], math.hypot(2 * math.pi, 1), 1e-9, "helix")
check("ESTIMATE: R-format arcs and helical Z are measured", t_r_arc_and_helix)


def t_g83_math():
    e = est("G90\nG00 Z1.0\nG83 Z-1.0 R0.1 Q0.5 F10\nG80")
    # feed 1.1 in @10 IPM = 6.6 s; rapids: 1.0 approach (Z0 -> Z1) + 0.9 down to R
    # + q*n*(n-1) = 0.5*3*2 = 3.0 peck retracts + 2.0 final retract = 6.9 in
    close(e["cut_sec"], 6.6, 1e-9, "G83 feed")
    close(e["rapid_in"], 6.9, 1e-9, "G83 rapid distance")
    assert e["holes"] == 1
check("ESTIMATE: G83 peck math matches hand calc (6.6 s feed, 5.9 in rapid)", t_g83_math)


def t_g84_and_dwell():
    tap = est("G90\nG00 Z1.0\nG84 Z-0.5 R0.1 F30\nG80")
    close(tap["cut_in"], 1.2, 1e-9, "tap in+out"); close(tap["cut_sec"], 2.4, 1e-9)
    dw = est("G90\nG00 Z1.0\nG82 Z-0.5 R0.1 P2.0 F10\nX1 Y1\nG80")
    close(dw["dwell_sec"], 4.0, 1e-9, "two holes x 2 s dwell")
    assert dw["holes"] == 2
check("ESTIMATE: G84 feeds in and out; G82 dwell counted per hole", t_g84_and_dwell)


def t_tool_changes_and_g28():
    e = est("T1 M06\nG90 G00 X5 Y0\nG28 G91 Z0 M05\nG28 X0 Y0\nG90\nT2 M06\nG01 X6 F60")
    assert e["tool_changes"] == 2
    close(e["cut_in"], 1.0, 1e-9, "G28 lines must not move the tracked position")
    close(e["total_sec"], e["cut_sec"] + e["rapid_sec"] + 2 * mill.TOOL_CHANGE_SEC, 1e-9)
check("ESTIMATE: tool changes timed, G28/G91 home moves don't corrupt position", t_tool_changes_and_g28)


def t_incremental():
    e = est("G91\nG01 X1 F60\nX1\nX1\nG90\nG01 X0")
    close(e["cut_in"], 6.0, 1e-9)
check("ESTIMATE: G91 incremental moves accumulate correctly", t_incremental)


def t_warnings():
    e = est("G01 X5")
    assert e["cut_sec"] == 0 and any("no F" in w for w in e["warnings"])
    e2 = est("G83 X1 Y1 F10")
    assert any("missing Z or R" in w for w in e2["warnings"])
check("ESTIMATE: missing F / malformed cycle -> warning, not a crash", t_warnings)


def t_real_program():
    pts = mill.bolt_circle_points(0, 0, 2.0, 6)
    prog = (mill.generate_header(1, "T", "G54", 3000, 1)
            + mill.build_facing(0, 0, 4, 2, -0.05, 1, 50, 20)
            + mill.change_tool_block(2, 2500)
            + mill.build_drilling("1", -0.5, 0.1, 0.1, None, 5, pts)
            + mill.build_circular_pocket("2", 0, 0, 0, -0.3, 0.1, 1.5, 0.25, 15, 40)
            + mill.generate_footer())
    e = est(prog)
    assert e["holes"] == 6 and e["tool_changes"] == 2 and not e["warnings"], e
    assert 30 < e["total_sec"] < 3600, e["total_sec"]
    s = mill.cycle_time_summary(prog)
    assert s.startswith("Est. cycle ") and "2 tool changes" in s
check("ESTIMATE: full generated program -> sane total, 6 holes, 2 tool changes, no warnings", t_real_program)


def t_format():
    assert mill.format_duration(0) == "0:00"
    assert mill.format_duration(59.4) == "0:59"
    assert mill.format_duration(61) == "1:01"
    assert mill.format_duration(3725) == "1:02:05"
    assert mill.format_duration(float("inf")) == ">99:59:59"
    assert mill.format_duration(1e30) == ">99:59:59"
    assert mill.format_duration(-5) == "0:00"
check("ESTIMATE: duration formatting incl. absurd values", t_format)


def t_never_raises():
    rng = random.Random(7)
    toks = ["G00", "G01", "G02", "G03", "G28", "G80", "G81", "G82", "G83", "G84", "G73", "G90", "G91",
            "M06", "X", "Y", "Z", "I", "J", "R", "Q", "P", "F", "(", ")", "X" + "9" * 400, "F0", "Q0",
            "R-1", "I0", "J0", "-", "."]
    for _ in range(4000):
        text = "\n".join(" ".join(
            (t + str(round(rng.uniform(-9, 9), rng.randint(0, 4))) if t in "XYZIJRQPF" and rng.random() < .8 else t)
            for t in rng.choices(toks, k=rng.randint(0, 8))) for _ in range(rng.randint(1, 30)))
        e = est(text)
        assert math.isfinite(e["total_sec"]) or e["total_sec"] == float("inf"), text
        mill.format_duration(e["total_sec"])
    est("G83 Z-1 R0.1 Q0.0000001 F10")  # tiny Q: closed form, no loop
check("ESTIMATE: 4000 random garbage programs never raise (incl. tiny-Q peck)", t_never_raises)


# =================== console integration ===================
def run_console(inputs):
    it = iter(inputs)
    orig = builtins.input
    builtins.input = lambda prompt="": next(it)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            mill.run_vps()
    finally:
        builtins.input = orig
    assert not list(it), "unused scripted input"
    return buf.getvalue()


def t_console_bc():
    out = run_console(["7", "BC", "1", "3000", "G54",
                       "1", "y", "1", "-0.5", "0.1", "0.1", "10",
                       "bc", "0", "0", "2.0", "6", "0",
                       "5", "5",
                       "done", "1",
                       "6", "y", "n"])
    assert "Added 6 holes." in out
    body = out.split("GENERATED G-CODE")[1]
    assert "G83" in body and "X1.0000 Y0.0000" in body and "X5.0000 Y5.0000" in body
    assert body.count("\nX") >= 6, "expected bolt holes + manual hole as continuation lines"
check("CONSOLE: 'bc' adds a 6-hole bolt circle, manual holes still work after it", t_console_bc)


def t_console_estimate():
    out = run_console(["8", "EST", "1", "3000", "G54",
                       "2", "y", "0", "0", "4.0", "2.0", "-0.05", "1.0", "50", "20", "1",
                       "6", "y", "n"])
    m = re.search(r"Est\. cycle (\d+:\d\d)", out)
    assert m and m.group(1) != "0:00", "no cycle estimate printed in preflight"
    assert out.index("Est. cycle") < out.index("GENERATED G-CODE"), "estimate should show before generation"
check("CONSOLE: preflight shows a nonzero cycle-time estimate", t_console_estimate)


# =================== GUI integration ===================
root = tk.Tk()
g.App(root)
root.update()
mill_tab = find(root, lambda w: isinstance(w, g.MillTab))[0]
lathe_tab = find(root, lambda w: isinstance(w, g.LatheTab))[0]


def t_gui_bc_drilling():
    mill_tab.v_op.set("Drilling"); root.update()
    mill_tab._bc_vars["cx"].set("1"); mill_tab._bc_vars["cy"].set("1")
    mill_tab._bc_vars["dia"].set("2"); mill_tab._bc_vars["count"].set("5"); mill_tab._bc_vars["start"].set("90")
    mill_tab._add_bolt_circle(); root.update()
    assert len(mill_tab.points) == 5 and mill_tab.pt_list.size() == 5
    assert mill_tab.points[0] == (1.0, 2.0), mill_tab.points[0]
    before = len(mill_tab.op_gcode)
    shown.clear(); mill_tab._add_op(); root.update()
    assert len(mill_tab.op_gcode) == before + 1, shown
    assert "G83" in mill_tab.op_gcode[-1]
check("GUI: bolt circle fills the hole list and the drilling op builds", t_gui_bc_drilling)


def t_gui_bc_bad():
    mill_tab.v_op.set("Tapping"); root.update()
    mill_tab._bc_vars["count"].set("2.5")
    shown.clear(); mill_tab._add_bolt_circle(); root.update()
    assert shown and shown[-1][0] == "error" and mill_tab.points == [], "bad count must add nothing"
check("GUI: bad bolt-circle input shows an error and adds no holes", t_gui_bc_bad)


def t_gui_bc_only_where_it_makes_sense():
    for op, should in (("Drilling", True), ("Tapping", True), ("Facing", False), ("Profile / Contour", False)):
        mill_tab.v_op.set(op); root.update()
        has = bool(find(mill_tab.form, lambda w: isinstance(w, tk.Widget) and getattr(w, "cget", None)
                        and w.winfo_class() == "TButton" and "bolt circle" in str(w.cget("text"))))
        assert has == should, f"{op}: bolt circle button present={has}"
check("GUI: bolt-circle editor only on Drilling and Tapping", t_gui_bc_only_where_it_makes_sense)


def t_gui_estimate_live():
    mill_tab._clear_all(); root.update()
    base = mill_tab.estimate_label.cget("text")
    assert base.startswith("Est. cycle"), base
    mill_tab.v_op.set("Facing"); root.update()
    mill_tab._add_op(); root.update()
    after_add = mill_tab.estimate_label.cget("text")
    assert after_add != base, "estimate didn't change after adding an op"
    calls = []
    orig = mill_tab.estimate_text
    mill_tab.estimate_text = lambda t: (calls.append(1), orig(t))[1]
    try:
        mill_tab.preview.focus_force(); root.update()
        for ch in "\nG01 X100 F1\n" + " " * 8:   # 20 keystrokes in quick succession
            mill_tab.preview.insert("end", ch)
            mill_tab.preview.event_generate("<KeyRelease>", keysym="a")
            root.update()
        t0 = time.perf_counter()
        while time.perf_counter() - t0 < 1.5 and not calls:
            root.update(); time.sleep(0.02)
    finally:
        mill_tab.estimate_text = orig
    edited = mill_tab.estimate_label.cget("text")
    assert edited != after_add and "1:" in edited, f"hand edit not reflected: {edited}"
    assert len(calls) == 1, f"debounce failed: {len(calls)} recomputes for 20 keystrokes"
check("GUI: estimate updates on add-op immediately, and once after a burst of typing", t_gui_estimate_live)


def t_gui_lathe_live():
    nb = lathe_tab.nametowidget(lathe_tab.winfo_parent())
    nb.select(lathe_tab); root.update()
    lathe_tab._clear_all(); root.update()
    base = lathe_tab.estimate_label.cget("text")
    assert base.startswith("Est. cycle"), f"lathe tab has no estimate: {base!r}"
    lathe_tab.v_op.set("Facing"); root.update()
    for k, v in dict(od="2.0", z_start="0.05", z_final="0.0", step="0.02", center_x="0.0", f="0.005").items():
        lathe_tab.field_vars[k].set(v)
    lathe_tab._add_op(); root.update()
    assert lathe_tab.estimate_label.cget("text") != base, "lathe estimate didn't change after adding an op"
check("GUI: lathe tab shows a live estimate that updates when ops are added", t_gui_lathe_live)

root.destroy()

# =================== lathe cycle-time estimate (core) ===================
import dimaio_lathe_vps as lathe  # noqa: E402
import dimaio_lathe_gui as lg  # noqa: E402


def lest(text):
    return lathe.estimate_cycle_time(text)


def t_l_g97():
    e = lest("G97 S1000 M03\nG00 X1.0 Z0.1\nG01 Z-0.9 F0.01")
    close(e["cut_in"], 1.0); close(e["cut_sec"], 6.0, 1e-9, "1 in @ 0.01 IPR x 1000 RPM")
    close(e["rapid_sec"], 0.5 / 1000 * 60, 1e-9, "radial rapid is dX/2")
check("LATHE ESTIMATE: G97 per-rev feed = F x RPM (6.0 s); radial rapid uses dX/2", t_l_g97)


def t_l_g98():
    e = lest("G98\nG97 S1000\nG01 X0 Z-1 F5")
    close(e["cut_sec"], 12.0, 1e-9, "G98 per-minute")
check("LATHE ESTIMATE: G98 feed-per-minute ignores RPM", t_l_g98)


def t_l_css_facing():
    e = lest("G50 S3000\nG96 S300 M03\nG00 X2.0 Z0\nG01 X0 F0.005")
    k = 300 * 12 / math.pi
    dc = k / 3000
    want = ((2.0 ** 2 - dc ** 2) / (4 * 0.005 * k) + (dc / 2) / (0.005 * 3000)) * 60
    assert abs(e["cut_sec"] - want) / want < 0.01, f"CSS facing {e['cut_sec']:.3f}s vs analytic {want:.3f}s"
    assert abs(want - 10.854) < 0.01
    at_start_rpm = 1.0 / (0.005 * k / 2.0) * 60   # whole cut at the Ø2.0 RPM: ~20.9 s
    at_clamp = 1.0 / (0.005 * 3000) * 60           # whole cut at the clamp: 4.0 s
    assert at_clamp + 3 < e["cut_sec"] < at_start_rpm - 3, "CSS not actually integrated over diameter"
check("LATHE ESTIMATE: G96 facing to center matches the closed-form 10.85 s (clamp honored)", t_l_css_facing)


def t_l_no_clamp_warn():
    e = lest("G96 S300 M03\nG00 X2 Z0\nG01 X0 F0.005")
    assert any("no G50 clamp" in w for w in e["warnings"]), e["warnings"]
check("LATHE ESTIMATE: G96 with no G50 clamp warns and assumes the machine limit", t_l_no_clamp_warn)


SPINDLE = "G97 S1000 M03\n"


def t_l_threading():
    code = SPINDLE + lathe.build_threading(-1.0, 0.5, 0.02, 0.005, 13, 0.1)
    e = lest(code)
    passes = 16  # Haas P1 infeed: pass k at D*sqrt(k) -> (K/D)^2 = (0.02/0.005)^2
    want = passes * 1.1 / (0.0769 * 1000) * 60
    close(e["cut_sec"], want, 1e-6, "G76 passes x Z length / (lead x RPM)")
    close(e["cut_in"], passes * 1.1, 1e-9)
check("LATHE ESTIMATE: Haas one-line G76 = 16 passes ((K/D)^2) at lead x RPM", t_l_threading)


def t_l_g71():
    code = SPINDLE + lathe.build_od_contour(0.1, 0, 0, 0.01, (2.0, 0.1), (1.0, 0.0), [("line", 1.0, -1.0)])
    e = lest(code)
    # Rough levels R0.9/0.8/0.7/0.6 (R0.5 IS the profile), each cutting Z0.1 -> Z-1.0 = 1.1 in;
    # infeed is rapid (G00 P block). Then the profile pass 0.1 + 1.0 = 1.1 and the G70 finish
    # 1.1 more: 4 x 1.1 + 1.1 + 1.1 = 6.6 in @ 0.01 IPR x 1000 RPM = 10 IPM -> 39.6 s.
    close(e["cut_in"], 6.6, 1e-9, "G71+G70 cut length")
    close(e["cut_sec"], 39.6, 1e-9, "G71+G70 time")
    assert not e["warnings"], e["warnings"]
check("LATHE ESTIMATE: Haas G71 roughing + G70 finish match hand calc (6.6 in, 39.6 s)", t_l_g71)


def t_l_g72():
    code = SPINDLE + lathe.build_face_contour(0.1, 0, 0, 0.01, (2.1, 0.1), (1.0, -0.3),
                                              [("line", 1.0, 0.0), ("line", 0.0, 0.0)])
    e = lest(code)
    # Face profile: Z-only to Z-0.3 at the OD, in to X1.0, shoulder up to Z0, face to center.
    # Z levels 0.0 / -0.1 / -0.2: the Z0 pass faces the boss top all the way to center
    # (1.05 in); the two below stop at the R0.5 shoulder (0.55 in each) = 2.15 in.
    # Profile pass 0.55 + 0.3 + 0.5 = 1.35, G70 finish 1.35: 4.85 in @ 10 IPM -> 29.1 s.
    close(e["cut_in"], 4.85, 1e-9, "G72+G70 cut length")
    close(e["cut_sec"], 29.1, 1e-9, "G72+G70 time")
    assert not e["warnings"], e["warnings"]
check("LATHE ESTIMATE: Haas G72 face roughing + G70 finish match hand calc (4.85 in, 29.1 s)", t_l_g72)


def t_l_g73():
    code = SPINDLE + lathe.build_pattern_repeat(3, 0.1, 0.0, 0, 0, 0.01, (2.5, 0.1), (1.0, 0.0),
                                                [("line", 1.0, -1.0), ("line", 2.0, -1.0)])
    e = lest(code)
    # 3 passes at radial offsets 0.10 / 0.05 / 0.00, each running the profile (1.0 along Z
    # + 0.5 up the shoulder = 1.5 in), + G70 finish 1.5: 6.0 in @ 10 IPM -> 36.0 s.
    close(e["cut_in"], 6.0, 1e-9, "G73+G70 cut length")
    close(e["cut_sec"], 36.0, 1e-9, "G73+G70 time")
    feeds = [m for m in lathe.parse_toolpath(code) if m[0] == "feed" and abs(m[1] - m[3]) > 0.5]
    radii = sorted({round(m[2], 4) for m in feeds})
    assert radii == [0.5, 0.55, 0.6], f"G73 passes should step in by I/(D-1): {radii}"
check("LATHE ESTIMATE: Haas G73 pattern repeat matches hand calc, passes step in by I/(D-1)", t_l_g73)


def t_l_backplot_matches_estimate():
    code = SPINDLE + lathe.build_od_contour(0.1, 0, 0, 0.01, (2.0, 0.1), (1.0, 0.0), [("line", 1.0, -1.0)])
    moves = lathe.parse_toolpath(code)
    drawn = sum(math.hypot(m[3] - m[1], m[4] - m[2]) for m in moves if m[0] in ("feed", "arc"))
    close(drawn, lest(code)["cut_in"], 1e-9, "backplot feed length vs estimate cut length")
check("LATHE: backplot and estimate come from one simulator (drawn feed length == timed)", t_l_backplot_matches_estimate)


def t_l_groove_drill():
    g = lest("G97 S500 M03\n" + lathe.build_grooving(-1.0, 2.0, 1.0, 0.02, 0.002))
    close(g["cut_sec"], 30.0, 1e-9, "groove 0.5 radial @ 1 IPM")
    d = lest(SPINDLE + lathe.build_drilling(0, -1.0, 0.1, 0.1, 0.005))
    close(d["cut_sec"], 13.2, 1e-9, "drill 1.1 in @ 5 IPM")
    dc = lest("G50 S3000\nG96 S300 M03\n" + lathe.build_drilling(0, -1.0, 0.1, 0.1, 0.005))
    close(dc["cut_sec"], 4.4, 1e-9, "centerline under G96 runs at the clamp")
check("LATHE ESTIMATE: G75 groove and G83 drill (G97 and G96-at-clamp) match hand calc", t_l_groove_drill)


def t_l_full_program():
    prog = (lathe.generate_header(1, "T", "G54", lathe.build_spindle("G96", 400, 3500), 1, 1)
            + lathe.build_facing(2.0, 0.05, 0.0, 0.02, 0.0, 0.005)
            + lathe.build_od_contour(0.05, 0.01, 0.005, 0.008, (2.1, 0.1), (1.0, 0.0),
                                     [("line", 1.0, -1.0), ("arc", "G02", 0.25, 1.5, -1.25), ("line", 2.0, -2.0)])
            + lathe.build_face_contour(0.05, 0.01, 0.005, 0.008, (2.1, 0.1), (1.0, -0.3),
                                       [("line", 1.0, 0.0), ("line", 0.0, 0.0)])
            + lathe.build_pattern_repeat(3, 0.1, 0.05, 0.01, 0.005, 0.008, (2.5, 0.2), (1.0, 0.0),
                                         [("line", 1.0, -1.0), ("line", 2.0, -1.0)])
            + lathe.change_tool_block(3, 3, lathe.build_spindle("G97", 800))
            + lathe.build_threading(-0.9, 1.0, 0.03, 0.006, 13, 0.1)
            + lathe.build_parting(-2.2, 2.0, 0.0, 0.002)
            + lathe.generate_footer())
    e = lest(prog)
    assert e["tool_changes"] == 2 and not e["warnings"], e
    assert 30 < e["total_sec"] < 3600, e["total_sec"]
    s = lathe.cycle_time_summary(prog)
    assert s.startswith("Est. cycle ") and "2 tool changes" in s
check("LATHE ESTIMATE: full program (G96 face, G71 w/ arc, G72, G73, tool change, G76, part-off) sane",
      t_l_full_program)


def t_l_never_raises():
    rng = random.Random(11)
    toks = ["G00", "G01", "G02", "G03", "G28", "G50", "G70", "G71", "G72", "G73", "G74", "G75", "G76", "G83",
            "G96", "G97", "G98", "G99", "T0101", "N100", "N110", "N120", "X", "Z", "U", "W", "R", "P", "Q",
            "F", "S", "D", "I", "K", "(", ")", "X" + "9" * 400, "F0", "S0", "D0", "K0", "P100", "Q120", "-", "."]
    for _ in range(4000):
        text = "\n".join(" ".join(
            (t + str(round(rng.uniform(-9, 9), rng.randint(0, 4))) if t in "XZUWRPQFSDIK" and rng.random() < .8 else t)
            for t in rng.choices(toks, k=rng.randint(0, 8))) for _ in range(rng.randint(1, 30)))
        lathe.format_duration(lest(text)["total_sec"])
        lathe.parse_toolpath(text)
    t0 = time.perf_counter()
    for absurd in ("G97 S1000\nG00 X2 Z0\nG71 P1 Q2 D0.0000001 F0.01\nN1 G00 X0\nN2 G01 Z-1\n",
                   "G97 S1000\nG00 X2 Z0\nG72 P1 Q2 D0.0000001 F0.01\nN1 G00 Z-9\nN2 G01 X0\n",
                   "G97 S1000\nG00 X2 Z0\nG73 P1 Q2 I1 K1 D999999999 F0.01\nN1 G00 X1 Z0\nN2 G01 Z-1\n",
                   "G97 S1000\nG00 X2 Z0\nG76 X1 Z-1 K9 D0.000000001 F0.1\n"):
        e = lest(absurd)
        assert any("absurd" in w for w in e["warnings"]), (absurd, e["warnings"])
    assert time.perf_counter() - t0 < 5, "absurd pass counts must be capped, not simulated"
check("LATHE ESTIMATE: 4000 garbage programs never raise; absurd G71/G72/G73/G76 pass counts capped fast",
      t_l_never_raises)


def t_l_console():
    it = iter(["11", "LEST", "1", "1", "G54", "1", "300", "3000",
               "4", "2.0", "0.05", "0.0", "0.02", "0.0", "0.005", "1",
               "6", "y", "n"])
    orig = builtins.input
    builtins.input = lambda prompt="": next(it)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            lathe.run_vps()
    finally:
        builtins.input = orig
    out = buf.getvalue()
    m = re.search(r"Est\. cycle (\d+:\d\d)", out)
    assert m and m.group(1) != "0:00", "no lathe estimate in preflight"
    assert out.index("Est. cycle") < out.index("GENERATED G-CODE")
check("LATHE CONSOLE: preflight shows a nonzero estimate before generation", t_l_console)


def t_l_standalone():
    r2 = tk.Tk()
    try:
        app2 = lg.LatheGUI(r2)
        r2.update()
        base = app2.estimate_label.cget("text")
        assert base.startswith("Est. cycle"), base
        app2.v_op.set("Facing"); r2.update()
        for k, v in dict(od="2.0", z_start="0.05", z_final="0.0", step="0.02", center_x="0.0", f="0.005").items():
            app2.field_vars[k].set(v)
        app2._add_op(); r2.update()
        assert app2.estimate_label.cget("text") != base
    finally:
        r2.destroy()
check("STANDALONE LATHE GUI: live estimate shown and updates", t_l_standalone)

def t_close_mid_debounce():
    import subprocess, sys, os
    script = r'''
import sys, time
sys.path.insert(0, %r)
import _common
import tkinter as tk
import dimaio_vps_gui as g, dimaio_lathe_gui as lg
for build in (lambda r: g.App(r), lambda r: lg.LatheGUI(r)):
    r = tk.Tk(); app = build(r); r.update()
    tabs = _common.find(r, lambda w: isinstance(w, g.MachineTab)) or [app]
    for t in tabs:
        t.preview.insert("end", "\nG01 X1 F1\n"); t._draw_backplot()   # schedules a debounced estimate
    r.destroy()                                                     # ...and close before it fires
other = tk.Tk(); t0 = time.time()
while time.time() - t0 < 0.8:
    other.update(); time.sleep(0.02)
other.destroy()
''' % os.path.dirname(os.path.abspath(__file__))
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr[-800:]
    assert "invalid command name" not in proc.stderr, proc.stderr[-800:]
check("GUI: closing the window mid-debounce leaves no stray Tcl errors (both GUIs)", t_close_mid_debounce)

finish("test_features")
