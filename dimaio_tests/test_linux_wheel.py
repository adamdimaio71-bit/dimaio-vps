"""Linux mouse-wheel handling. On X11, Tk 8.6 sends the wheel as mouse
buttons 4 (up) and 5 (down) instead of <MouseWheel>. There's no X11 here, so
the GUIs are told they're on X11 and get real Button-4/5 events."""
from _common import check, find, finish
import tkinter as tk
from tkinter import ttk
import dimaio_vps_gui as g
import dimaio_lathe_gui as lg

real_is_x11 = (g.is_x11, lg.is_x11)


class E:
    def __init__(self, num="??", delta=0):
        self.num, self.delta = num, delta


def t_wheel_step():
    for mod in (g, lg):
        cases = [(E(4), -1), (E(5), 1), (E(delta=120), -1), (E(delta=-120), 1),
                 (E(delta=-15), 1), (E(delta=3), -1), (E(), 0)]
        for ev, want in cases:
            got = mod.wheel_step(ev)
            assert got == want, f"{mod.__name__}.wheel_step(num={ev.num}, delta={ev.delta}) = {got}, want {want}"
check("wheel_step: X11 buttons 4/5, Windows/macOS deltas (incl. tiny touchpad), zero ignored", t_wheel_step)


def t_not_x11_here():
    r = tk.Tk()
    try:
        assert r.tk.call("tk", "windowingsystem") != "x11"
        assert not real_is_x11[0](r) and not real_is_x11[1](r), \
            "is_x11 must be False off Linux, or side mouse buttons (also 4/5) would scroll the panel"
    finally:
        r.destroy()
check("is_x11 is False on this Windows machine (buttons 4/5 stay unbound)", t_not_x11_here)

# From here on, pretend to be Linux.
g.is_x11 = lambda w: True
lg.is_x11 = lambda w: True


def install_linux_combobox_wheel(r):
    # What ttk itself binds on X11: wheel over a combobox steps its value.
    for seq in ("<Button-4>", "<Button-5>"):
        r.bind_class("TCombobox", seq, lambda e: e.widget.set("CHANGED BY WHEEL"))


def left_canvas_of(top):
    return find(top, lambda w: isinstance(w, tk.Canvas) and isinstance(
        w.nametowidget(w.winfo_parent()), ttk.LabelFrame) and "OPERATION" in
        str(w.nametowidget(w.winfo_parent()).cget("text")))[0]


def wheel(widget, r, num):
    widget.event_generate(f"<ButtonPress-{num}>", x=5, y=5)
    widget.event_generate(f"<ButtonRelease-{num}>", x=5, y=5)
    r.update()


def suite(label, r, top):
    r.geometry("1220x760"); r.update()
    canvas = left_canvas_of(top)
    entries = find(canvas, lambda w: isinstance(w, ttk.Entry))
    combos = find(canvas, lambda w: isinstance(w, ttk.Combobox))
    lists = find(canvas, lambda w: isinstance(w, tk.Listbox))

    def t_down_up():
        canvas.yview_moveto(0); r.update()
        wheel(entries[0], r, 5)
        down = canvas.yview()[0]
        assert down > 0, "Button-5 (wheel down) didn't scroll the panel"
        wheel(entries[0], r, 4)
        assert canvas.yview()[0] < down, "Button-4 (wheel up) didn't scroll back up"
    check(f"{label}: Linux wheel (Button-5 / Button-4) scrolls the panel down and up", t_down_up)

    def t_combo():
        for seq in ("<Button-4>", "<Button-5>"):
            assert r.bind_class("TCombobox", seq) == "", f"Linux combobox wheel binding {seq} still active"
        canvas.yview_moveto(0); r.update()
        before = combos[0].get()
        wheel(combos[0], r, 5)
        assert combos[0].get() == before, f"wheel changed a dropdown: {before!r} -> {combos[0].get()!r}"
        assert canvas.yview()[0] > 0, "wheel over a dropdown should scroll the panel instead"
    check(f"{label}: Linux wheel over a dropdown scrolls the panel, never changes its value", t_combo)

    def t_listbox():
        lb = lists[0]
        for i in range(40):
            lb.insert("end", f"item {i}")
        canvas.yview_moveto(0); r.update()
        wheel(lb, r, 5)
        assert canvas.yview()[0] == 0, "panel scrolled while wheeling inside a list (it scrolls itself)"
        lb.delete(0, "end")
    check(f"{label}: Linux wheel inside a list leaves the panel alone", t_listbox)


root = tk.Tk()
install_linux_combobox_wheel(root)
g.App(root)
root.update()
mill_tab = find(root, lambda w: isinstance(w, g.MillTab))[0]
lathe_tab = find(root, lambda w: isinstance(w, g.LatheTab))[0]
suite("MILL tab", root, mill_tab)
mill_tab.nametowidget(mill_tab.winfo_parent()).select(lathe_tab); root.update()
suite("LATHE tab", root, lathe_tab)
root.destroy()

root2 = tk.Tk()
install_linux_combobox_wheel(root2)
lg.LatheGUI(root2)
root2.update()
suite("STANDALONE LATHE", root2, root2)
root2.destroy()

finish("test_linux_wheel")
