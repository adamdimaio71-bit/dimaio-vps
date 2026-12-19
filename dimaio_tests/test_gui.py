"""GUI regression tests for dimaio_vps_gui.py and dimaio_lathe_gui.py."""
import os
import shutil
import tempfile
import time
from _common import check, expect_valueerror, find, finish, shown
import tkinter as tk
from tkinter import ttk, filedialog
import dimaio_vps_gui as g
import dimaio_lathe_gui as lg
import dimaio_lathe_vps as lathe

TMP = tempfile.mkdtemp(prefix="dimaio_gui_test_")

root = tk.Tk()
app = g.App(root)
root.update()
mill_tab = find(root, lambda w: isinstance(w, g.MillTab))[0]
lathe_tab = find(root, lambda w: isinstance(w, g.LatheTab))[0]
nb = mill_tab.nametowidget(mill_tab.winfo_parent())


def assert_theme(r, mod):
    # The dark theme is one long run of style calls; if any of them stops
    # running, buttons/tabs/scrollbars quietly fall back to stock clam colors.
    st = ttk.Style(r)
    want = {("Accent.TButton", "background"): mod.ACCENT_GREEN,
            ("Danger.TButton", "foreground"): mod.ACCENT_RED,
            ("TButton", "background"): mod.BG_INPUT,
            ("TNotebook.Tab", "background"): mod.BG_INPUT_ALT,
            ("Vertical.TScrollbar", "troughcolor"): mod.BG_PANEL,
            ("TSeparator", "background"): mod.BORDER,
            ("TCheckbutton", "background"): mod.BG_PANEL}
    for (style, opt), val in want.items():
        got = str(st.lookup(style, opt))
        assert got == val, f"{style} {opt} = {got!r}, want {val!r} -- dark theme not fully applied"


check("THEME: unified GUI applies the whole dark theme (buttons, tabs, scrollbars...)", lambda: assert_theme(root, g))


def set_op(tab, name, r=root):
    tab.v_op.set(name)
    r.update()


def add(tab, r=root):
    before = len(tab.op_gcode)
    shown.clear()
    tab._add_op()
    r.update()
    return len(tab.op_gcode) - before


def must_add(tab, r=root):
    n = add(tab, r)
    assert n == 1, f"op not added; dialogs={shown}"


def must_reject(tab, r=root):
    n = add(tab, r)
    assert n == 0, "op was added but should have been rejected"
    assert shown and shown[-1][0] == "error", "rejected without an error dialog"


# ---------------- mill op sweep ----------------
def t_mill_sweep():
    set_op(mill_tab, "Facing"); must_add(mill_tab)
    set_op(mill_tab, "Drilling"); mill_tab.points = [(1.0, 1.0), (2.0, 1.0)]; must_add(mill_tab)
    set_op(mill_tab, "Tapping"); mill_tab.points = [(0.5, 0.5)]; must_add(mill_tab)
    set_op(mill_tab, "Circular Pocket"); must_add(mill_tab)
    set_op(mill_tab, "Rectangular Pocket"); must_add(mill_tab)
    set_op(mill_tab, "Profile / Contour"); mill_tab.points = [(0, 0), (1, 0), (1, 1)]; must_add(mill_tab)
    text = mill_tab.build_program()
    assert text.count("FLOOD COOLANT ON") == 1, "coolant not deduplicated"
    assert len(mill_tab.parse_toolpath(text)) > 50
check("MILL: all six ops add, coolant dedup, backplot parses", t_mill_sweep)


def t_mill_tool_commit():
    set_op(mill_tab, "Facing")
    mill_tab.tool_change_var.set(True); root.update()
    mill_tab._tc_vars["tool"].set("5"); mill_tab._tc_vars["rpm"].set("4500")
    must_add(mill_tab)
    assert (mill_tab.active_tool, mill_tab.active_rpm) == (5, 4500)
    set_op(mill_tab, "Facing")
    mill_tab.tool_change_var.set(True); root.update()
    mill_tab._tc_vars["tool"].set("9"); mill_tab._tc_vars["rpm"].set("1000")
    mill_tab.field_vars["length"].set("not-a-number")
    must_reject(mill_tab)
    assert (mill_tab.active_tool, mill_tab.active_rpm) == (5, 4500), "tool committed despite failed op"
    mill_tab.field_vars["length"].set("4.0")
    mill_tab._tc_vars["tool"].set("3.7")
    must_reject(mill_tab)
    mill_tab.tool_change_var.set(False); root.update()
check("MILL: tool change commits only after a successful op", t_mill_tool_commit)


# ---------------- lathe op sweep ----------------
def t_lathe_sweep():
    nb.select(lathe_tab); root.update()
    set_op(lathe_tab, "Facing")
    for k, v in dict(od="2.0", z_start="0.05", z_final="0.0", step="0.02", center_x="0.0", f="0.005").items():
        lathe_tab.field_vars[k].set(v)
    must_add(lathe_tab)
    set_op(lathe_tab, "Facing")
    for k, v in dict(od="2.0", z_start="0.05", z_final="0.0", step="0.02", center_x="0.0", f="0.005").items():
        lathe_tab.field_vars[k].set(v)
    must_add(lathe_tab)
    assert lathe_tab.build_program().count("FLOOD COOLANT ON") == 1
    set_op(lathe_tab, "Parting / cutoff")
    for k, v in dict(z="-2.0", x_od="1.0", x_final="0.0", f="0.002").items():
        lathe_tab.field_vars[k].set(v)
    lathe_tab.tool_change_var.set(True); root.update()
    lathe_tab._tc_vars["tool"].set("3"); lathe_tab._tc_vars["offset"].set("3")
    lathe_tab._tc_vars["spindle_mode"].set("G97"); lathe_tab._tc_vars["spindle_value"].set("1800")
    must_add(lathe_tab)
    prog = lathe_tab.build_program()
    assert "T0303" in prog and "S1800" in prog
    set_op(lathe_tab, "Threading (G76)")
    for k, v in dict(z_end="-1.0", major_x="0.5", depth="0.01", first="0.05", tpi="13", z_start="0.1").items():
        lathe_tab.field_vars[k].set(v)
    must_reject(lathe_tab)
    set_op(lathe_tab, "OD contour (G71)")
    assert "retract" not in lathe_tab.field_vars, "Haas G71 retract is Setting 73 -- no field for it"
    for k, v in dict(doc="0.1", fin_x="0", fin_z="0", f="0.008", approach_x="1.0",
                     approach_z="0.1", start_x="1.0", start_z="0.0").items():
        lathe_tab.field_vars[k].set(v)
    lathe_tab.segments = [("line", 3.0, -1.0)]
    must_reject(lathe_tab)
    nb.select(mill_tab); root.update()
check("LATHE: ops add, dedup, tool change block, bad threading/contour rejected", t_lathe_sweep)


def fill_contour(tab, name, values, segments, r=root):
    set_op(tab, name, r)
    for k, v in values.items():
        tab.field_vars[k].set(v)
    for seg in segments:
        tab._seg_type.set(seg[0])
        if seg[0] == "arc":
            tab._seg_dir.set(seg[1]); tab._seg_r.set(str(seg[2]))
        tab._seg_x.set(str(seg[-2])); tab._seg_z.set(str(seg[-1]))
        tab._add_segment()
    r.update()


G71_FORM = (dict(doc="0.05", fin_x="0.01", fin_z="0.005", f="0.008", approach_x="2.1", approach_z="0.1",
                 start_x="1.0", start_z="0.0"),
            [("line", 1.0, -0.6), ("arc", "G02", 0.2, 1.4, -0.8), ("line", 1.8, -1.5)])
G72_FORM = (dict(doc="0.05", fin_x="0.01", fin_z="0.005", f="0.008", approach_x="2.1", approach_z="0.1",
                 start_x="1.0", start_z="-0.3"),
            [("line", 1.0, 0.0), ("line", 0.0, 0.0)])
G73_FORM = (dict(passes="3", i_stock="0.1", k_stock="0.05", fin_x="0.01", fin_z="0.005", f="0.008",
                 approach_x="2.5", approach_z="0.2", start_x="1.0", start_z="0.0"),
            [("line", 1.0, -1.0), ("line", 2.0, -1.0)])


def t_lathe_profile_cycles(tab=None, r=root):
    tab = tab or lathe_tab
    if tab is lathe_tab:
        nb.select(lathe_tab); r.update()
    for name, cycle, (vals, segs) in (("OD contour (G71)", "G71", G71_FORM),
                                      ("Face contour (G72)", "G72", G72_FORM),
                                      ("Pattern repeat (G73)", "G73", G73_FORM)):
        fill_contour(tab, name, vals, segs, r)
        must_add(tab, r)
        code = tab.op_gcode[-1] if hasattr(tab, "op_gcode") else ""
        cyc = [l for l in code.splitlines() if l.startswith(cycle)]
        assert len(cyc) == 1 and "P100" in cyc[0], f"{name}: expected one Haas {cycle} P100 line, got {cyc}"
        assert "G70 P100" in code, f"{name}: missing G70 finish"
    moves = tab.parse_toolpath(tab._program_text()) if hasattr(tab, "parse_toolpath") else \
        lg.core.parse_toolpath(tab._program_text())
    assert len(moves) > 50, "the three cycles should expand into many backplot moves"
    if tab is lathe_tab:
        nb.select(mill_tab); r.update()
check("LATHE: G71, G72 and G73 forms add Haas one-line cycles and backplot", t_lathe_profile_cycles)


# ---------------- origin / stock anchors ----------------
def t_origin():
    assert mill_tab._stock_rect() == (0.0, 6.0, 0.0, 4.0)
    mill_tab.v_origin.set("Center of stock"); root.update()
    assert mill_tab._stock_rect() == (-3.0, 3.0, -2.0, 2.0)
    assert mill_tab.get_extra_bounds() == ([-3.0, 3.0], [-2.0, 2.0])
    mill_tab.v_origin.set(list(g.MILL_ORIGIN_ANCHORS)[0])
    assert lathe_tab._stock() == (1.0, -3.0, 0.0)
    lathe_tab.v_origin.set("Left end / chuck face = Z0 (stock +Z)")
    assert lathe_tab._stock() == (1.0, 0.0, 3.0)
    lathe_tab.v_origin.set("Center of stock = Z0")
    assert lathe_tab._stock() == (1.0, -1.5, 1.5)
    lathe_tab.v_origin.set(list(g.LATHE_ORIGIN_ANCHORS)[0])
    mill_tab.v_stock_x.set("0"); root.update()
    assert mill_tab._stock_rect() is None, "zero stock should draw nothing, not crash"
    mill_tab.v_stock_x.set("6.0"); root.update()
check("ORIGIN: stock rect follows the chosen part-zero anchor", t_origin)


# ---------------- lathe mirror view ----------------
MIRROR_PROG = ("G97 S1000 M03\nG00 X1.0 Z0.1\nG01 Z-1.0 F0.01\nG01 X1.5 Z-1.5\n"
               "G02 X1.8 Z-1.8 R0.3\nG01 Z-2.0\n")


def assert_mirrored(canvas, stock_rect_expected=True):
    path = canvas.find_withtag("path")
    mirror = canvas.find_withtag("mirror")
    assert path and len(path) == len(mirror), f"{len(path)} path vs {len(mirror)} mirror items"
    ys = [(canvas.coords(p), canvas.coords(m)) for p, m in zip(path, mirror)]
    cl = (ys[0][0][1] + ys[0][1][1]) / 2.0            # centerline pixel from the first pair
    for pc, mc in ys:
        assert len(pc) == len(mc) == 4
        assert abs(pc[0] - mc[0]) < 0.5 and abs(pc[2] - mc[2]) < 0.5, "mirror moved along Z"
        for py, my in ((pc[1], mc[1]), (pc[3], mc[3])):
            assert abs((py + my) / 2.0 - cl) < 0.5, f"not reflected about the centerline: {py} vs {my}"
    for p, m in zip(path, mirror):
        assert canvas.itemcget(p, "fill") != canvas.itemcget(m, "fill"), "mirror should be dimmed"
    if stock_rect_expected:
        rects = [i for i in canvas.find_all() if canvas.type(i) == "rectangle"
                 and canvas.itemcget(i, "outline") == g.ACCENT_GREEN]
        assert rects, "no stock rectangle"
        x0, y0, x1, y1 = canvas.coords(rects[0])
        assert abs((y0 + y1) / 2.0 - cl) < 0.5, "stock rectangle not centered on the centerline"
    return cl


def t_lathe_mirror():
    nb.select(lathe_tab); root.update()
    lathe_tab.preview.delete("1.0", "end"); lathe_tab.preview.insert("1.0", MIRROR_PROG)
    lathe_tab._draw_backplot(); root.update()
    assert_mirrored(lathe_tab.canvas)
    lathe_tab.refresh_preview()
    nb.select(mill_tab); root.update()
check("LATHE: backplot mirrored about CL -- every line reflected, dimmed, stock full-diameter", t_lathe_mirror)


def t_mill_not_mirrored():
    mill_tab.refresh_preview(); root.update()
    assert not mill_tab.canvas.find_withtag("mirror"), "mill plot must not be mirrored"
    assert mill_tab.canvas.find_withtag("path")
check("MILL: plan view is NOT mirrored", t_mill_not_mirrored)


# ---------------- backplot parser robustness ----------------
def t_parser_perf():
    text = "G01 X1 Y1 " + "(" * 80000 + " F10"
    for fn in (g.parse_mill_toolpath, lathe.parse_toolpath, lathe.estimate_cycle_time):
        t0 = time.perf_counter(); fn(text); dt = time.perf_counter() - t0
        assert dt < 0.5, f"{fn.__name__} took {dt:.2f}s on unmatched parens"
check("PARSERS: 80k unmatched parens parse in linear time", t_parser_perf)


def t_both_lathe_guis_share_one_parser():
    import inspect
    assert not hasattr(lg, "parse_toolpath"), "standalone lathe GUI should not carry its own parser copy"
    assert not hasattr(g, "parse_lathe_toolpath"), "unified GUI should not carry its own lathe parser copy"
    assert "lathe.parse_toolpath" in inspect.getsource(g.LatheTab.parse_toolpath)
    assert "core.parse_toolpath" in inspect.getsource(lg.LatheGUI._draw_backplot)
check("PARSERS: both lathe backplots use the one core simulator", t_both_lathe_guis_share_one_parser)

GARBAGE = ["G02 X1 Y1 I0 J0", "G02 X1e410 Y1 I0 J0", "G81 X1 Y1", "G80", ")))(((" * 50,
           "M06 T", "X" * 500, "G01 X Y F", "G02 X1 Z1 R0", "G71 U0.1 R0.05", "G76 X1 Z-1"]


def t_garbage_redraw():
    for tab in (mill_tab, lathe_tab):
        for line in GARBAGE:
            tab.preview.delete("1.0", "end")
            tab.preview.insert("1.0", "G90\nG00 X0 Y0\n" + line + "\n")
            tab._draw_backplot()
        tab.refresh_preview()
check("BACKPLOT: hand-edited garbage never crashes the redraw", t_garbage_redraw)


# ---------------- save paths ----------------
def t_save_paths():
    for tab in (mill_tab, lathe_tab):
        good = tab._program_text()
        shown.clear(); filedialog.asksaveasfilename = lambda **kw: ""
        tab._save(); assert not shown, "Cancel should be silent"
        filedialog.asksaveasfilename = lambda **kw: None
        tab._save(); assert not shown, "Cancel (None) should be silent"
        bad = os.path.join(TMP, "bad.nc")
        tab.preview.delete("1.0", "end"); tab.preview.insert("1.0", good + "(°C)\n")
        filedialog.asksaveasfilename = lambda **kw: bad
        tab._save()
        assert not os.path.exists(bad), "non-ASCII save left a file on disk"
        assert shown[-1][0] == "error"
        tab.preview.delete("1.0", "end"); tab.preview.insert("1.0", good)
        shown.clear()
        filedialog.asksaveasfilename = lambda **kw: os.path.join(TMP, "missing_dir", "x.nc")
        tab._save()
        assert shown and shown[-1][0] == "error", "OSError on write not reported"
        ok = os.path.join(TMP, "ok.nc")
        filedialog.asksaveasfilename = lambda **kw: ok
        tab._save()
        assert os.path.getsize(ok) > 0 and open(ok, "rb").read().decode("ascii") == good
check("SAVE: cancel silent, non-ASCII refused, write errors reported, normal save exact", t_save_paths)


# ---------------- layout: scrolling, wheel, Save button ----------------
def left_canvas_of(top):
    return find(top, lambda w: isinstance(w, tk.Canvas) and isinstance(
        w.nametowidget(w.winfo_parent()), ttk.LabelFrame) and "OPERATION" in
        str(w.nametowidget(w.winfo_parent()).cget("text")))[0]


def wheel(widget, r, delta=-120):
    widget.event_generate("<MouseWheel>", delta=delta, x=5, y=5)
    r.update()


def layout_suite(label, r, top, tab_like):
    r.geometry("1220x760"); r.update()
    canvas = left_canvas_of(top)

    def t_lists_scroll():
        for lb in (tab_like.queue_list,):
            lb.delete(0, "end")
            for i in range(40):
                lb.insert("end", f"item {i}")
            r.update()
            assert lb.cget("yscrollcommand"), "listbox has no scrollbar"
            lb.yview_moveto(0.5); r.update()
            assert lb.yview()[0] > 0
            lb.delete(0, "end")
    check(f"{label}: queue list scrolls", t_lists_scroll)

    def t_wheel():
        entries = find(canvas, lambda w: isinstance(w, ttk.Entry))
        combos = find(canvas, lambda w: isinstance(w, ttk.Combobox))
        canvas.yview_moveto(0); r.update()
        wheel(entries[0], r)
        assert canvas.yview()[0] > 0, "wheel over a field didn't scroll the panel"
        canvas.yview_moveto(0); r.update()
        wheel(entries[0], r, -15)
        assert canvas.yview()[0] > 0, "small touchpad delta didn't scroll"
        canvas.yview_moveto(0); r.update()
        before = combos[0].get()
        wheel(combos[0], r)
        assert combos[0].get() == before, "wheel changed a combobox value"
        canvas.yview_moveto(0); r.update()
    check(f"{label}: wheel scrolls panel, never changes comboboxes", t_wheel)

    def t_save_visible():
        for (w, h) in ((940, 580), (1220, 760), (1536, 820)):
            r.geometry(f"{w}x{h}"); r.update(); r.update()
            btns = find(top, lambda x: isinstance(x, ttk.Button) and "Save .nc" in str(x.cget("text")) and x.winfo_viewable())
            assert btns, f"Save button not visible at {w}x{h}"
            b = btns[0]
            assert b.winfo_height() >= 20 and b.winfo_rooty() + b.winfo_height() <= r.winfo_rooty() + r.winfo_height(), \
                f"Save button clipped at {w}x{h}"
        r.geometry("1220x760"); r.update()
    check(f"{label}: Save button fully visible at min/default/large sizes", t_save_visible)


layout_suite("MILL tab", root, mill_tab, mill_tab)
nb.select(lathe_tab); root.update()
layout_suite("LATHE tab", root, lathe_tab, lathe_tab)


def t_ctrl_s():
    calls = []
    orig = (mill_tab._save, lathe_tab._save)
    mill_tab._save = lambda: calls.append("mill")
    lathe_tab._save = lambda: calls.append("lathe")
    try:
        for tab, expect in ((mill_tab, "mill"), (lathe_tab, "lathe")):
            nb.select(tab); root.update(); calls.clear()
            tab.preview.focus_force(); root.update()
            tab.preview.event_generate("<Control-s>"); root.update()
            assert calls == [expect], f"Ctrl+S on {expect}: {calls}"
    finally:
        mill_tab._save, lathe_tab._save = orig
    nb.select(mill_tab); root.update()
check("CTRL+S saves the visible tab exactly once", t_ctrl_s)

root.destroy()

# ---------------- standalone lathe GUI ----------------
root2 = tk.Tk()
lgui = lg.LatheGUI(root2)
root2.update()


def t_standalone_ops():
    set_op(lgui, "Facing", root2)
    for k, v in dict(od="2.0", z_start="0.05", z_final="0.0", step="0.02", center_x="0.0", f="0.005").items():
        lgui.field_vars[k].set(v)
    must_add(lgui, root2)
    set_op(lgui, "Facing", root2)
    lgui.field_vars["step"].set("1e-9")
    must_reject(lgui, root2)
check("THEME: standalone lathe GUI applies the whole dark theme", lambda: assert_theme(root2, lg))
check("STANDALONE LATHE: facing adds, runaway step rejected", t_standalone_ops)
check("STANDALONE LATHE: G71, G72 and G73 forms add Haas one-line cycles and backplot",
      lambda: t_lathe_profile_cycles(lgui, root2))


def t_standalone_save():
    good = lgui._program_text()
    bad = os.path.join(TMP, "s_bad.nc")
    lgui.preview.delete("1.0", "end"); lgui.preview.insert("1.0", good + "(±)\n")
    filedialog.asksaveasfilename = lambda **kw: bad
    shown.clear(); lgui._save()
    assert not os.path.exists(bad) and shown[-1][0] == "error"
    lgui.preview.delete("1.0", "end"); lgui.preview.insert("1.0", good)
    filedialog.asksaveasfilename = lambda **kw: os.path.join(TMP, "nope", "x.nc")
    shown.clear(); lgui._save()
    assert shown and shown[-1][0] == "error"
check("STANDALONE LATHE: non-ASCII and write errors handled", t_standalone_save)

def t_standalone_mirror():
    lgui.preview.delete("1.0", "end"); lgui.preview.insert("1.0", MIRROR_PROG)
    lgui._draw_backplot(); root2.update()
    assert_mirrored(lgui.canvas)
check("STANDALONE LATHE: backplot mirrored about CL, stock full-diameter", t_standalone_mirror)

layout_suite("STANDALONE LATHE", root2, root2, lgui)
root2.destroy()

shutil.rmtree(TMP, ignore_errors=True)
finish("test_gui")
