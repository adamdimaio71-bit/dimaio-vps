"""
Dimaio Terminal VPS -- unified Tkinter GUI (3-axis Mill + 2-axis Lathe)

One application, two tabs: MILL (3-axis, dimaio_haas_vps.py) and
LATHE (2-axis, dimaio_lathe_vps.py). All G-code logic lives in each core
module's build_* functions; this file only collects parameters, previews
the program, and backplots it. Keep all three files in the same folder.
Run:  python dimaio_vps_gui.py
"""

import math
import re
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

import dimaio_haas_vps as mill
import dimaio_lathe_vps as lathe

# ---------------------------------------------------------------------------
# Shared dark theme palette (one look, used by both tabs and both backplots)
# ---------------------------------------------------------------------------
BG = "#1b1f24"
BG_PANEL = "#21262d"
BG_INPUT = "#2b3138"
BG_INPUT_ALT = "#262c33"
FG = "#d7dde3"
FG_DIM = "#8b949e"
BORDER = "#30363d"
ACCENT = "#3b9fe0"        # blue  -- arcs
ACCENT_GREEN = "#36c26b"  # green -- feeds / primary action
ACCENT_RED = "#e2554b"    # red   -- rapids / danger
FONT_UI = ("Segoe UI", 9)
FONT_UI_BOLD = ("Segoe UI", 9, "bold")
FONT_TITLE = ("Segoe UI Semibold", 13)
FONT_CODE = ("Consolas", 10)


def apply_theme(root):
    # "clam" or bust. The native Windows themes ("vista"/"xpnative") don't
    # give a shit what colors you configure on a TButton -- they'll render
    # whatever the OS chrome wants and ignore you, so the whole dark theme
    # falls apart. clam is cross-platform and actually respects its styling.
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass  # if even clam isn't installed, something's seriously fucked

    style.configure(".", background=BG, foreground=FG, font=FONT_UI,
                    borderwidth=0, focuscolor=ACCENT)
    style.configure("TFrame", background=BG)
    style.configure("Panel.TFrame", background=BG_PANEL)
    style.configure("TLabel", background=BG, foreground=FG, font=FONT_UI)
    style.configure("Dim.TLabel", background=BG, foreground=FG_DIM, font=FONT_UI)
    style.configure("Panel.TLabel", background=BG_PANEL, foreground=FG, font=FONT_UI)

    style.configure("TLabelframe", background=BG_PANEL, bordercolor=BORDER,
                    darkcolor=BORDER, lightcolor=BORDER, relief="solid", borderwidth=1)
    style.configure("TLabelframe.Label", background=BG_PANEL, foreground=ACCENT,
                    font=FONT_UI_BOLD)

    style.configure("TEntry", fieldbackground=BG_INPUT, foreground=FG,
                    insertcolor=FG, bordercolor=BORDER, lightcolor=BG_INPUT,
                    darkcolor=BG_INPUT, borderwidth=1, padding=4)
    style.map("TEntry", bordercolor=[("focus", ACCENT)])

    style.configure("TCombobox", fieldbackground=BG_INPUT, background=BG_INPUT,
                    foreground=FG, arrowcolor=FG_DIM, bordercolor=BORDER,
                    lightcolor=BG_INPUT, darkcolor=BG_INPUT, padding=3)
    style.map("TCombobox",
             fieldbackground=[("readonly", BG_INPUT)],
             foreground=[("readonly", FG)],
             bordercolor=[("focus", ACCENT)])
    root.option_add("*TCombobox*Listbox.background", BG_INPUT)
    root.option_add("*TCombobox*Listbox.foreground", FG)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
    root.option_add("*TCombobox*Listbox.font", FONT_UI)
    # ttk comboboxes change their value on mouse wheel. Scroll the panel with
    # the pointer passing over "Cycle" or "WCS" and you just silently changed
    # the drill cycle or work offset -- that's how a wrong part gets made.
    # Linux (X11) Tk sends the wheel as buttons 4/5, so kill those too.
    for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        root.unbind_class("TCombobox", seq)

    style.configure("TCheckbutton", background=BG_PANEL, foreground=FG, font=FONT_UI)
    style.map("TCheckbutton", background=[("active", BG_PANEL)])

    style.configure("TButton", background=BG_INPUT, foreground=FG,
                    font=FONT_UI, padding=(10, 6), borderwidth=0)
    style.map("TButton", background=[("active", "#394149"), ("pressed", "#394149")])

    style.configure("Accent.TButton", background=ACCENT_GREEN, foreground="#0c1a12",
                    font=FONT_UI_BOLD, padding=(10, 6))
    style.map("Accent.TButton", background=[("active", "#45d47e"), ("pressed", "#2ea85c")])

    style.configure("Danger.TButton", background=BG_INPUT, foreground=ACCENT_RED,
                    font=FONT_UI, padding=(10, 6))
    style.map("Danger.TButton", background=[("active", "#3a2426")])

    style.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(4, 4, 4, 0))
    style.configure("TNotebook.Tab", background=BG_INPUT_ALT, foreground=FG_DIM,
                    font=FONT_UI_BOLD, padding=(16, 8), borderwidth=0)
    style.map("TNotebook.Tab",
             background=[("selected", BG_PANEL)],
             foreground=[("selected", FG)])

    style.configure("Vertical.TScrollbar", background=BG_INPUT, troughcolor=BG_PANEL,
                    bordercolor=BG_PANEL, arrowcolor=FG_DIM)
    style.configure("TSeparator", background=BORDER)
    style.configure("TPanedwindow", background=BG_PANEL)
    # 6px sash with no grip dots -- the default is a chunky gray eyesore
    # that looks like shit sitting between two dark panels.
    style.configure("Sash", sashthickness=6, gripcount=0)


def is_x11(widget):
    # Linux/BSD Tk reports the mouse wheel as buttons 4 (up) and 5 (down)
    # instead of <MouseWheel>, so the wheel handlers need those bound too.
    return widget.tk.call("tk", "windowingsystem") == "x11"


def wheel_step(e):
    # One scroll unit per wheel event: -1 up, +1 down, 0 to ignore. X11 sends
    # Button-4/5 with no delta; Windows/macOS send <MouseWheel> with a delta,
    # and only its sign is used -- touchpad deltas are tiny and would round to 0.
    if e.num == 4:
        return -1
    if e.num == 5:
        return 1
    if e.delta:
        return -1 if e.delta > 0 else 1
    return 0


def blend(color, toward="#12161b", t=0.55):
    # Tk canvas has no alpha, so "dimmed" means mixing toward the plot background.
    a = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(toward[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


def make_listbox(parent, **kw):
    # Plain tk.Listbox has no ttk theme, so color it to match by hand. ttk
    # never bothered shipping a themed listbox and it shows -- you'd think
    # after 20 years someone would've fixed this shit.
    defaults = dict(bg=BG_INPUT, fg=FG, selectbackground=ACCENT,
                    selectforeground="#0b1620", highlightthickness=1,
                    highlightbackground=BORDER, highlightcolor=ACCENT,
                    relief="flat", font=FONT_UI, activestyle="none")
    defaults.update(kw)
    return tk.Listbox(parent, **defaults)


# ===========================================================================
# G-code word helpers for the MILL backplot parser below. The lathe backplot
# uses dimaio_lathe_vps.parse_toolpath, the same simulator the lathe
# cycle-time estimate runs on, so the picture and the time always agree.
# ===========================================================================
_WORD = re.compile(r"([A-Za-z])\s*(-?\d+\.?\d*)")


def _strip_parens(s):
    # A hand-rolled linear scan, not regex -- a regex comment-stripper can be
    # driven quadratic by a line full of unmatched '(' with no ')' anywhere
    # (every candidate match has to scan to the end before failing), and the
    # live G-code preview is user-editable, so a stray paste/typo must not
    # be able to freeze the backplot redraw.
    out = []
    depth = 0
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth > 0:
                depth -= 1
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def _words(s):
    return {w: float(v) for w, v in _WORD.findall(s)}


def _gcodes(s):
    return [int(float(v)) for w, v in _WORD.findall(s) if w == "G"]


# ===========================================================================
# MILL toolpath parsing (XY plan view). Mill ops here emit literal G-code
# (no compound canned cycles beyond the single-line drill/tap cycles), so
# this only needs to track motion mode, I/J arcs, and modal drill/tap cycles.
# ===========================================================================

def _tessellate_ij_arc(x0, y0, x1, y1, cx, cy, cw, steps=36):
    # Standard G02/G03 I/J format: I/J give the arc center directly, so there
    # is no major/minor ambiguity (unlike the lathe's R format).
    r = math.hypot(x0 - cx, y0 - cy)
    if r < 1e-9:
        return [(x1, y1)]
    a0 = math.atan2(y0 - cy, x0 - cx)
    a1 = math.atan2(y1 - cy, x1 - cx)
    if abs(x0 - x1) < 1e-9 and abs(y0 - y1) < 1e-9:
        sweep = -2 * math.pi if cw else 2 * math.pi   # full circle (start == end)
    else:
        sweep = a1 - a0
        if cw:
            while sweep > 1e-12:
                sweep -= 2 * math.pi
        else:
            while sweep < -1e-12:
                sweep += 2 * math.pi
    return [(cx + r * math.cos(a0 + sweep * i / steps),
             cy + r * math.sin(a0 + sweep * i / steps)) for i in range(1, steps + 1)]


def parse_mill_toolpath(text):
    # Returns ("rapid"|"feed"|"arc"|"drill", x0, y0, x1, y1).
    cleaned = [s for s in (_strip_parens(raw).strip().upper()
                           for raw in text.splitlines()) if s]
    moves = []
    x, y = 0.0, 0.0
    motion = None
    cycle_active = False
    for s in cleaned:
        wd = _words(s)
        gc = _gcodes(s)

        if any(g == 80 for g in gc):
            cycle_active = False
            continue
        if any(g in (81, 82, 83, 73, 84) for g in gc):
            cycle_active = True
            if "X" in wd or "Y" in wd:
                nx, ny = wd.get("X", x), wd.get("Y", y)
                moves.append(("drill", x, y, nx, ny))
                x, y = nx, ny
            continue
        if cycle_active and not gc and ("X" in wd or "Y" in wd):
            # bare "X.. Y.." continuation line under an active modal cycle --
            # modal G-codes don't repeat themselves on every damn line, so if
            # we miss this the backplot thinks the drill cycle only hit hole #1
            nx, ny = wd.get("X", x), wd.get("Y", y)
            moves.append(("drill", x, y, nx, ny))
            x, y = nx, ny
            continue

        for g in gc:
            if g in (0, 1, 2, 3):
                motion = g
        if "X" in wd or "Y" in wd:
            nx, ny = wd.get("X", x), wd.get("Y", y)
            if motion == 0:
                moves.append(("rapid", x, y, nx, ny))
            elif motion == 1:
                moves.append(("feed", x, y, nx, ny))
            elif motion in (2, 3):
                cx, cy = x + wd.get("I", 0.0), y + wd.get("J", 0.0)
                prev = (x, y)
                for px, py in _tessellate_ij_arc(x, y, nx, ny, cx, cy, motion == 2):
                    moves.append(("arc", prev[0], prev[1], px, py))
                    prev = (px, py)
            x, y = nx, ny
    return moves


# ===========================================================================
# Shared machine workspace: setup bar + operation panel + queue + output.
# Subclasses (MillTab / LatheTab) supply the machine-specific pieces.
# ===========================================================================
class MachineTab(ttk.Frame):
    icon_map = {}
    # Lathe sets this: the plot's vertical axis is a radius, so reflecting it
    # across the centerline shows the whole turned part instead of half of it.
    mirror_plot = False

    def __init__(self, parent):
        super().__init__(parent, style="TFrame")
        # Per-op parallel lists (same index = same op). Kept separate instead
        # of one pre-baked string so the final program can be reassembled any
        # time -- e.g. to drop a redundant coolant line when it didn't change
        # from the op before it. Four lists in lockstep is uglier than a single
        # object per op, but it matches the console apps' logic 1:1 and that
        # saved more debugging headaches than the "clean" version would've.
        self.op_tool_change = []
        self.op_coolant = []
        self.op_gcode = []
        self.op_labels = []
        self.field_vars = {}
        self.points = []
        self._tc_vars = {}
        self._est_job = None
        self._est_text = None
        # Kill a pending debounced estimate on close, or it fires into a dead
        # widget and spews "invalid command name" Tcl errors on exit.
        self.bind("<Destroy>", lambda e: self._cancel_estimate() if e.widget is self else None, add="+")

        self._build_setup_bar()
        self.initial_active_state()
        self._build_body()
        self.refresh_form()
        self.refresh_preview()

    # ---- hooks subclasses must/may implement ----------------------------
    def op_names(self):
        raise NotImplementedError

    def build_setup_fields(self, grid):
        raise NotImplementedError

    def build_stock_fields(self, grid):
        raise NotImplementedError

    def build_op_form(self, name):
        raise NotImplementedError

    def current_op_gcode(self):
        raise NotImplementedError

    def build_program(self):
        raise NotImplementedError

    def parse_toolpath(self, text):
        raise NotImplementedError

    def coolant_line(self):
        raise NotImplementedError

    def program_number(self):
        raise NotImplementedError

    def get_extra_bounds(self):
        return [], []

    # ---- per-op tool/spindle change (mirrors the console apps' flow) ----
    def initial_active_state(self):
        """Seed self.active_* from the setup bar, before any tool change."""
        raise NotImplementedError

    def tool_summary(self):
        """Short display string of the tool/spindle state in effect now."""
        raise NotImplementedError

    def build_tool_change_form(self, parent):
        """Populate parent with entries for a NEW tool/spindle; store the
        StringVars in self._tc_vars."""
        raise NotImplementedError

    def compute_tool_change(self):
        """Validate self._tc_vars and return (gcode_block, new_state_dict).
        Must NOT mutate self.active_* -- that only happens once the whole op
        including its own params has validated, via apply_tool_state()."""
        raise NotImplementedError

    def apply_tool_state(self, state):
        """Commit a new_state_dict returned by compute_tool_change()."""
        raise NotImplementedError

    def draw_before(self, c, to_px, w, h):
        pass

    def axis_labels(self):
        return "X", "Y"

    # ---- small shared widget helpers -------------------------------------
    def _field_row(self, parent, label, var, width=12):
        row = ttk.Frame(parent, style="Panel.TFrame")
        ttk.Label(row, text=label, width=18, anchor="w", style="Panel.TLabel").pack(side="left")
        ttk.Entry(row, textvariable=var, width=width).pack(side="left", fill="x", expand=True)
        row.pack(fill="x", pady=2)

    def _check_row(self, parent, label, var, command=None):
        cb = ttk.Checkbutton(parent, text=label, variable=var, style="TCheckbutton")
        cb.pack(fill="x", pady=(4, 2), anchor="w")
        if command:
            # A trace reacts to ANY change to var (click, keyboard, or a test/script
            # setting it directly) -- Checkbutton's own command= only fires on a
            # real click, so a programmatic .set() would silently skip the rebuild.
            var.trace_add("write", lambda *_: command())
        return cb

    def _combo_row(self, parent, label, var, values, width=14, command=None):
        row = ttk.Frame(parent, style="Panel.TFrame")
        ttk.Label(row, text=label, width=18, anchor="w", style="Panel.TLabel").pack(side="left")
        cb = ttk.Combobox(row, textvariable=var, values=values, state="readonly", width=width)
        cb.pack(side="left", fill="x", expand=True)
        if command:
            var.trace_add("write", lambda *_: command())
        row.pack(fill="x", pady=2)
        return cb

    def _point_editor(self, parent, label_a="X", label_b="Y"):
        # Shared by drilling holes, tapping locations, and profile points --
        # three ops that'd otherwise be copy-pasting this same damn widget.
        self.points = []
        add = ttk.Frame(parent, style="Panel.TFrame")
        self._pt_a = tk.StringVar()
        self._pt_b = tk.StringVar()
        ttk.Label(add, text=label_a, style="Panel.TLabel").pack(side="left")
        ttk.Entry(add, textvariable=self._pt_a, width=7).pack(side="left", padx=(2, 8))
        ttk.Label(add, text=label_b, style="Panel.TLabel").pack(side="left")
        ttk.Entry(add, textvariable=self._pt_b, width=7).pack(side="left", padx=2)
        ttk.Button(add, text="+ Point", command=self._add_point).pack(side="left", padx=(8, 0))
        add.pack(fill="x", pady=(4, 6))

        pt_row = ttk.Frame(parent, style="Panel.TFrame")
        pt_row.pack(fill="both", expand=True)
        self.pt_list = make_listbox(pt_row, height=7)
        self.pt_list.pack(side="left", fill="both", expand=True)
        pt_sb = ttk.Scrollbar(pt_row, command=self.pt_list.yview)
        pt_sb.pack(side="left", fill="y")
        self.pt_list.config(yscrollcommand=pt_sb.set)
        ttk.Button(parent, text="Remove selected point",
                  command=self._remove_point).pack(fill="x", pady=(4, 0))

    def _add_point(self):
        try:
            a = mill.parse_float(self._pt_a.get(), "First coordinate")
            b = mill.parse_float(self._pt_b.get(), "Second coordinate")
        except ValueError as exc:
            messagebox.showerror("Bad point", str(exc))
            return
        self.points.append((a, b))
        self.pt_list.insert("end", f"{a:.4f}, {b:.4f}")

    def _remove_point(self):
        sel = self.pt_list.curselection()
        if sel:
            i = sel[0]
            self.pt_list.delete(i)
            del self.points[i]

    # ---- layout: setup bar --------------------------------------------------
    def _build_setup_bar(self):
        bar = ttk.LabelFrame(self, text="  PROGRAM SETUP  ")
        bar.pack(fill="x", padx=14, pady=10)
        nb = ttk.Notebook(bar)
        nb.pack(fill="x", padx=10, pady=10)

        general = ttk.Frame(nb, style="Panel.TFrame")
        stock = ttk.Frame(nb, style="Panel.TFrame")
        nb.add(general, text="  General  ")
        nb.add(stock, text="  Stock & Origin  ")

        grid = ttk.Frame(general, style="Panel.TFrame")
        grid.pack(fill="x", padx=10, pady=10)
        self.build_setup_fields(grid)

        stock_grid = ttk.Frame(stock, style="Panel.TFrame")
        stock_grid.pack(fill="x", padx=10, pady=10)
        self.build_stock_fields(stock_grid)

    # ---- layout: tool/spindle change panel (above the op-specific form) -----
    def _build_tool_panel(self, parent):
        box = ttk.Frame(parent, style="Panel.TFrame")
        box.pack(fill="x", padx=10, pady=(8, 0))

        self._tc_summary_label = ttk.Label(box, style="Panel.TLabel", font=FONT_UI_BOLD)
        self._tc_summary_label.pack(anchor="w")
        self._update_tool_summary()

        self.tool_change_var = tk.BooleanVar(value=False)
        sub = ttk.Frame(box, style="Panel.TFrame")

        def rebuild():
            for w in sub.winfo_children():
                w.destroy()
            self._tc_vars = {}
            if self.tool_change_var.get():
                self.build_tool_change_form(sub)

        self._check_row(box, "Change tool / spindle for this operation",
                        self.tool_change_var, command=rebuild)
        sub.pack(fill="x")
        rebuild()

    def _update_tool_summary(self):
        self._tc_summary_label.config(text=f"Current: {self.tool_summary()}")

    # ---- layout: operation panel + output panel -----------------------------
    def _build_body(self):
        wrap = ttk.Frame(self)
        wrap.pack(fill="both", expand=True, padx=14, pady=(0, 10))
        self.op_wrap = wrap

        left = ttk.LabelFrame(wrap, text="  OPERATION  ")
        left.pack(side="left", fill="y", padx=(0, 10))

        # The op-specific form (plus its point/segment lists) and the program
        # queue can easily add up to more vertical space than a modest window
        # has to give -- a plain top-to-bottom pack() stack would just clip
        # whatever falls off the bottom (including the Add/Remove/Clear/Save
        # buttons, making them unreachable). Wrap it in a scrollable canvas so
        # everything stays reachable no matter the window size or how much
        # the dynamic parts of the form grow. Someone complained they "can't
        # read the buttons" and the actual bug was they weren't even on
        # screen -- a scrollbar fixes that shit, a paint job wouldn't have.
        left_canvas = tk.Canvas(left, bg=BG_PANEL, highlightthickness=0)
        left_vsb = ttk.Scrollbar(left, orient="vertical", command=left_canvas.yview)
        left_canvas.configure(yscrollcommand=left_vsb.set)
        left_vsb.pack(side="right", fill="y")
        left_canvas.pack(side="left", fill="both", expand=True)

        left_inner = ttk.Frame(left_canvas, style="Panel.TFrame")
        left_canvas.create_window((0, 0), window=left_inner, anchor="nw")

        # Size the canvas to the form's natural width instead of a hard-coded
        # number -- a fixed 300px squeezed the form and chopped combo text.
        def _left_inner_configure(_e=None):
            left_canvas.configure(scrollregion=left_canvas.bbox("all"),
                                  width=left_inner.winfo_reqwidth())
        left_inner.bind("<Configure>", _left_inner_configure)

        # One wheel handler for the whole app, scrolling this panel only when
        # the pointer is somewhere inside it. Enter/Leave on the canvas doesn't
        # work: moving onto the embedded frame fires <Leave> and kills the
        # binding. Listboxes/Text scroll themselves, so leave those alone.
        def _left_mousewheel(e):
            w = e.widget
            step = wheel_step(e)
            if not step or isinstance(w, str) or isinstance(w, (tk.Listbox, tk.Text)):
                return
            while w is not None:
                if w is left_canvas:
                    left_canvas.yview_scroll(step, "units")
                    return
                w = w.master
        self.bind_all("<MouseWheel>", _left_mousewheel, add="+")
        if is_x11(self):
            self.bind_all("<Button-4>", _left_mousewheel, add="+")
            self.bind_all("<Button-5>", _left_mousewheel, add="+")

        picker = ttk.Frame(left_inner, style="Panel.TFrame")
        picker.pack(fill="x", padx=10, pady=(10, 6))
        ttk.Label(picker, text="Add operation:", style="Panel.TLabel").pack(anchor="w")
        self.v_op = tk.StringVar(value=self.op_names()[0])
        ttk.Combobox(picker, textvariable=self.v_op, values=self.op_names(),
                    state="readonly", width=26).pack(fill="x", pady=(2, 0))
        self.v_op.trace_add("write", lambda *_: self.refresh_form())

        ttk.Separator(left_inner, orient="horizontal").pack(fill="x", padx=10, pady=(4, 0))
        self._build_tool_panel(left_inner)
        ttk.Separator(left_inner, orient="horizontal").pack(fill="x", padx=10)

        self.form = ttk.Frame(left_inner, style="Panel.TFrame")
        self.form.pack(fill="both", expand=False, padx=10, pady=(8, 4))

        ttk.Button(left_inner, text="➕  Add operation", style="Accent.TButton",
                  command=self._add_op).pack(fill="x", padx=10, pady=(6, 10))

        ttk.Separator(left_inner, orient="horizontal").pack(fill="x", padx=10)

        ttk.Label(left_inner, text="  PROGRAM QUEUE  ", style="Panel.TLabel",
                 font=FONT_UI_BOLD, foreground=ACCENT).pack(anchor="w", padx=10, pady=(10, 4))
        queue_row = ttk.Frame(left_inner, style="Panel.TFrame")
        queue_row.pack(fill="both", padx=10)
        self.queue_list = make_listbox(queue_row, height=8)
        self.queue_list.pack(side="left", fill="both", expand=True)
        queue_sb = ttk.Scrollbar(queue_row, command=self.queue_list.yview)
        queue_sb.pack(side="left", fill="y")
        self.queue_list.config(yscrollcommand=queue_sb.set)

        qbtns = ttk.Frame(left_inner, style="Panel.TFrame")
        qbtns.pack(fill="x", padx=10, pady=8)
        ttk.Button(qbtns, text="Remove selected", command=self._remove_selected).pack(
            side="left", fill="x", expand=True, padx=(0, 4))
        ttk.Button(qbtns, text="Clear all", style="Danger.TButton",
                  command=self._clear_all).pack(side="left", fill="x", expand=True)

        right = ttk.LabelFrame(wrap, text="  OUTPUT  ")
        right.pack(side="right", fill="both", expand=True)

        # Save bar gets packed FIRST, pinned to the bottom. Pack hands out space
        # in order, so when it came after the big expanding paned window it got
        # squeezed to zero and the Save button just fucking vanished at the
        # default window size.
        bottom = ttk.Frame(right, style="Panel.TFrame")
        bottom.pack(side="bottom", fill="x", padx=10, pady=(0, 10))
        ttk.Label(bottom, text="Ctrl+S to save", style="Panel.TLabel",
                  foreground=FG_DIM).pack(side="left")
        ttk.Button(bottom, text="\U0001F4BE  Save .nc", style="Accent.TButton",
                  command=self._save).pack(side="right")
        # Live cycle-time estimate; recomputed on every backplot redraw so it
        # tracks hand edits too. Tabs that can't estimate leave it blank.
        self.estimate_label = ttk.Label(bottom, text="", style="Panel.TLabel",
                                        font=FONT_UI_BOLD, foreground=ACCENT_GREEN)
        self.estimate_label.pack(side="right", padx=(0, 14))

        # G-code and Backplot sit side by side (not as tabs) so editing the
        # code redraws the plot live, right next to where you're typing.
        paned = ttk.PanedWindow(right, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=10, pady=(10, 4))

        text_pane = ttk.Frame(paned, style="Panel.TFrame")
        ttk.Label(text_pane, text="G-CODE", style="Panel.TLabel", font=FONT_UI_BOLD,
                 foreground=ACCENT).pack(anchor="w", pady=(0, 4))
        text_row = ttk.Frame(text_pane, style="Panel.TFrame")
        text_row.pack(fill="both", expand=True)
        # height=10 is just the *requested* minimum; it still expands to fill.
        # The default 24 lines made the pane demand more room than it needs.
        self.preview = tk.Text(text_row, wrap="none", font=FONT_CODE, undo=True, height=10,
                               bg=BG_INPUT, fg=FG, insertbackground=ACCENT_GREEN,
                               selectbackground=ACCENT, selectforeground="#0b1620",
                               relief="flat", padx=10, pady=8,
                               highlightthickness=1, highlightbackground=BORDER,
                               highlightcolor=ACCENT)
        self.preview.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(text_row, command=self.preview.yview)
        sb.pack(side="left", fill="y")
        self.preview.config(yscrollcommand=sb.set)
        # Edits to the text drive the backplot live, so you can hand-tweak the
        # code and watch the path update right next to it, no tab switch needed.
        self.preview.bind("<KeyRelease>", lambda _e: self._draw_backplot())
        self.preview.bind("<<Paste>>", lambda _e: self.preview.after(1, self._draw_backplot))
        paned.add(text_pane, weight=1)

        plot_pane = ttk.Frame(paned, style="Panel.TFrame")
        ttk.Label(plot_pane, text="BACKPLOT", style="Panel.TLabel", font=FONT_UI_BOLD,
                 foreground=ACCENT).pack(anchor="w", pady=(0, 4))
        self.canvas = tk.Canvas(plot_pane, bg="#12161b", highlightthickness=1,
                                highlightbackground=BORDER)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _e: self._draw_backplot())
        paned.add(plot_pane, weight=1)

    # ---- form / queue management --------------------------------------------
    def refresh_form(self):
        for w in self.form.winfo_children():
            w.destroy()
        self.field_vars = {}
        name = self.v_op.get()
        icon = self.icon_map.get(name, "•")
        ttk.Label(self.form, text=f"{icon}  {name}", style="Panel.TLabel",
                 font=FONT_UI_BOLD).pack(anchor="w", pady=(0, 6))
        self.build_op_form(name)

    def _add_op(self):
        name = self.v_op.get()

        # Tool/spindle change, if requested, is computed but NOT committed
        # yet -- a failed op below must not leave us pretending we changed
        # tools (mirrors the original console apps' commit-after-success rule).
        # Commit early and some dumbass typo three fields later leaves the
        # whole session thinking it's running a tool that was never actually
        # loaded. That's how you put a tool through a part.
        tool_block = ""
        new_tool_state = None
        if self.tool_change_var.get():
            try:
                tool_block, new_tool_state = self.compute_tool_change()
            except (ValueError, OverflowError) as exc:
                messagebox.showerror("Tool change not applied", str(exc))
                return

        try:
            gcode = self.current_op_gcode()
        except (ValueError, OverflowError) as exc:
            messagebox.showerror("Operation not added", str(exc))
            return
        if not gcode:
            messagebox.showerror("Operation not added", "Nothing to add (empty operation).")
            return

        self.op_tool_change.append(tool_block)
        self.op_coolant.append(self.coolant_line())
        self.op_gcode.append(gcode)
        self.op_labels.append(name)
        if new_tool_state is not None:
            self.apply_tool_state(new_tool_state)
            self._update_tool_summary()
            self.tool_change_var.set(False)   # resets the sub-form for next time
        self._renumber_queue()
        self.queue_list.see("end")
        self.refresh_form()
        self.refresh_preview()

    def _remove_selected(self):
        sel = self.queue_list.curselection()
        if not sel:
            if self.op_gcode:
                sel = (len(self.op_gcode) - 1,)
            else:
                return
        i = sel[0]
        del self.op_tool_change[i]
        del self.op_coolant[i]
        del self.op_gcode[i]
        del self.op_labels[i]
        self._renumber_queue()
        self.refresh_preview()

    def _renumber_queue(self):
        self.queue_list.delete(0, "end")
        for idx, name in enumerate(self.op_labels, start=1):
            icon = self.icon_map.get(name, "•")
            self.queue_list.insert("end", f"{idx}.  {icon}  {name}")

    def _clear_all(self):
        self.op_tool_change = []
        self.op_coolant = []
        self.op_gcode = []
        self.op_labels = []
        self.queue_list.delete(0, "end")
        self.refresh_preview()

    def _assemble_operations(self):
        # Walk the queue and only emit a coolant line where it actually
        # changes from the op before it -- a real post doesn't repeat an
        # unchanged modal command on every single block.
        parts = []
        last_coolant = None
        for tool_block, coolant, gcode in zip(self.op_tool_change, self.op_coolant, self.op_gcode):
            block = tool_block
            if coolant != last_coolant:
                block += coolant
                last_coolant = coolant
            block += gcode
            parts.append(block)
        return "".join(parts)

    # ---- preview / backplot / save -------------------------------------------
    def _program_text(self):
        return self.preview.get("1.0", "end-1c")

    def refresh_preview(self):
        self.preview.delete("1.0", "end")
        try:
            self.preview.insert("1.0", self.build_program())
        except (ValueError, OverflowError) as exc:
            self.preview.insert("1.0", f"(setup incomplete: {exc})")
        self._draw_backplot()
        self._update_estimate()

    def estimate_text(self, program_text):
        return ""

    # A 40k-line program takes ~0.5 s to estimate, so don't do it on every
    # keystroke: wait until typing pauses, and skip it if the text is unchanged
    # (window resizes redraw the backplot too). Adding/removing ops calls
    # _update_estimate directly so the number is never stale after a click.
    def _cancel_estimate(self):
        if self._est_job:
            self.after_cancel(self._est_job)
        self._est_job = None

    def _schedule_estimate(self):
        self._cancel_estimate()
        self._est_job = self.after(300, self._update_estimate)

    def _update_estimate(self):
        self._cancel_estimate()
        text = self._program_text()
        if text == self._est_text:
            return
        self._est_text = text
        self.estimate_label.config(text=self.estimate_text(text))

    def _draw_backplot(self):
        self._schedule_estimate()
        c = self.canvas
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        if w < 10 or h < 10:
            return
        try:
            # The G-code preview is hand-editable, so this redraws on every
            # keystroke off whatever half-typed shit is currently in the box.
            # If it's garbage, just show an empty plot -- don't blow up the GUI
            # because somebody's mid-paste or fat-fingered a stray paren.
            moves = self.parse_toolpath(self._program_text())
        except (ValueError, OverflowError):
            moves = []
        if not moves:
            c.create_text(w / 2, h / 2, fill=FG_DIM, font=FONT_UI,
                          text="No path yet — add an operation to see the toolpath")
            return

        basis = [m for m in moves if m[0] in ("feed", "arc")] or moves
        xs = [m[1] for m in basis] + [m[3] for m in basis]
        ys = [m[2] for m in basis] + [m[4] for m in basis]
        ex, ey = self.get_extra_bounds()
        xs += ex
        ys += ey
        if self.mirror_plot:
            ys += [-v for v in ys]
        xmin, xmax = min(xs), max(xs)
        ymin, ymax = min(ys + [0.0]), max(ys + [0.0])
        pad = 40
        span_x = max(xmax - xmin, 1e-6)
        span_y = max(ymax - ymin, 1e-6)
        scale = min((w - 2 * pad) / span_x, (h - 2 * pad) / span_y)
        # Center along whichever axis has room left over, instead of jamming
        # the plot into the bottom-left corner.
        off_x = ((w - 2 * pad) - span_x * scale) / 2.0
        off_y = ((h - 2 * pad) - span_y * scale) / 2.0

        def to_px(a, b):
            return pad + off_x + (a - xmin) * scale, h - pad - off_y - (b - ymin) * scale

        def clip(ax, ay, bx, by):
            x0, y0, x1, y1 = pad, pad, w - pad, h - pad
            dx, dy = bx - ax, by - ay
            t0, t1 = 0.0, 1.0
            for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
                if abs(p) < 1e-12:
                    if q < 0:
                        return None
                    continue
                t = q / p
                if p < 0:
                    t0 = max(t0, t)
                else:
                    t1 = min(t1, t)
            if t0 > t1:
                return None
            return (ax + t0 * dx, ay + t0 * dy, ax + t1 * dx, ay + t1 * dy)

        self.draw_before(c, to_px, w, h)

        colors = {"rapid": ACCENT_RED, "feed": ACCENT_GREEN, "arc": ACCENT, "drill": ACCENT_GREEN}

        def draw_moves(sign, palette, tag):
            for kind, a0, b0, a1, b1 in moves:
                pa, pb = to_px(a0, sign * b0), to_px(a1, sign * b1)
                if kind == "drill":
                    px, py = pb
                    c.create_oval(px - 4, py - 4, px + 4, py + 4, outline=palette[kind], width=2, tags=tag)
                    continue
                seg = clip(*pa, *pb)
                if seg is None:
                    continue
                if kind == "rapid":
                    c.create_line(*seg, fill=palette[kind], dash=(5, 3), tags=tag)
                else:
                    c.create_line(*seg, fill=palette[kind], width=2, tags=tag)

        if self.mirror_plot:
            # Mirror half first and dimmed, so the real (+radius) path draws on top.
            draw_moves(-1.0, {k: blend(v) for k, v in colors.items()}, "mirror")
        draw_moves(1.0, colors, "path")

        c.create_rectangle(6, 6, 170, 88, fill=BG_PANEL, outline=BORDER)
        legend = [("Rapid  G00", colors["rapid"]), ("Feed   G01", colors["feed"]),
                  ("Arc    G02/03", colors["arc"]), ("Drill/tap  ○", colors["drill"])]
        for i, (label, col) in enumerate(legend):
            ly = 18 + i * 18
            c.create_line(16, ly, 36, ly, fill=col, width=3)
            c.create_text(42, ly, fill=FG, text=label, anchor="w", font=FONT_CODE)

        ax_a, ax_b = self.axis_labels()
        updown = f"{ax_b} ↕ mirrored" if self.mirror_plot else f"{ax_b} → up"
        c.create_text(w - 10, h - 10, fill=FG_DIM, anchor="e", font=FONT_UI,
                      text=f"{ax_a} → right, {updown}  •  VERIFY in a backplotter")

    def _save(self):
        try:
            text = self._program_text()
            prog = self.program_number()
            # The live G-code preview is hand-editable, so validate it's ASCII
            # (controllers choke on anything else) before touching the disk --
            # otherwise open()+write() can leave a truncated 0-byte .nc file.
            # Found that one the hard way: paste a smart-quote or a degree sign
            # in there and you get a corrupted program and no clue why.
            encoded = text.encode("ascii")
        except (ValueError, OverflowError, UnicodeEncodeError) as exc:
            messagebox.showerror("Cannot save", str(exc))
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".nc", initialfile=f"O{prog:05d}.nc",
            filetypes=[("NC program", "*.nc"), ("All files", "*.*")])
        if not path:
            return
        try:
            with open(path, "wb") as fh:
                fh.write(encoded)
        except OSError as exc:
            # USB drive yanked, network share gone to shit, whatever -- tell
            # the operator, don't just eat the exception and let them think
            # they saved a program that never actually hit a disk.
            messagebox.showerror("Save failed", str(exc))
            return
        messagebox.showinfo("Saved", f"Saved:\n{path}\n\nVERIFY IN A BACKPLOTTER BEFORE RUNNING.")


# ===========================================================================
# MILL tab (3-axis, dimaio_haas_vps.py)
# ===========================================================================

MILL_DRILL_LABELS = {
    f"{key} — {cyc} {lbl}": key for key, (cyc, lbl, _, _) in mill.DRILL_CYCLES.items()
}
MILL_CIRC_MODE = {"Contour only (1 path per depth)": "1", "Clear pocket (concentric rings)": "2"}
MILL_RECT_MODE = {"Perimeter only (ramped lap)": "1", "Clear pocket (raster)": "2"}
MILL_COMP_SIDE = {"G41 (left)": "1", "G42 (right)": "2"}
MILL_COOLANT = {"Flood M08": ("M08", "FLOOD COOLANT ON"),
               "Mist M07": ("M07", "MIST COOLANT ON"),
               "Off M09": ("M09", "COOLANT OFF")}
# Where program (0,0) sits on the stock rectangle: (x0_mult, x1_mult, y0_mult,
# y1_mult) scale the stock X/Y dims into a rect drawn relative to that origin.
# This is PURELY a backplot drawing aid -- it does not touch the actual
# G-code math one bit, so don't go looking for it in build_facing or whatever.
MILL_ORIGIN_ANCHORS = {
    "Front-left corner (stock +X +Y)": (0.0, 1.0, 0.0, 1.0),
    "Front-right corner (stock -X +Y)": (-1.0, 0.0, 0.0, 1.0),
    "Back-left corner (stock +X -Y)": (0.0, 1.0, -1.0, 0.0),
    "Back-right corner (stock -X -Y)": (-1.0, 0.0, -1.0, 0.0),
    "Center of stock": (-0.5, 0.5, -0.5, 0.5),
}


class MillTab(MachineTab):
    icon_map = {
        "Drilling": "◉", "Facing": "▬", "Tapping": "⊕",
        "Circular Pocket": "◎", "Rectangular Pocket": "■",
        "Profile / Contour": "∿",
    }

    def op_names(self):
        return ["Drilling", "Facing", "Tapping", "Circular Pocket",
                "Rectangular Pocket", "Profile / Contour"]

    def axis_labels(self):
        return "X", "Y"

    # ---- setup bar ----
    def build_setup_fields(self, grid):
        self.v_prog = tk.StringVar(value="1")
        self.v_comment = tk.StringVar(value="PART")
        self.v_tool = tk.StringVar(value="1")
        self.v_wcs = tk.StringVar(value="G54")
        self.v_rpm = tk.StringVar(value="3000")
        self.v_coolant = tk.StringVar(value="Flood M08")

        def cell(col, row, label, var, width=8, values=None):
            f = ttk.Frame(grid, style="Panel.TFrame")
            ttk.Label(f, text=label, style="Panel.TLabel").pack(anchor="w")
            if values:
                ttk.Combobox(f, textvariable=var, values=values, width=width,
                            state="readonly").pack(fill="x")
            else:
                ttk.Entry(f, textvariable=var, width=width).pack(fill="x")
            f.grid(row=row, column=col, padx=(0, 16), pady=(0, 8), sticky="w")

        cell(0, 0, "Program #", self.v_prog, 8)
        cell(1, 0, "Comment", self.v_comment, 18)
        cell(2, 0, "Tool", self.v_tool, 6)
        cell(3, 0, "WCS", self.v_wcs, 9, sorted(mill.WCS_OPTIONS))
        cell(4, 0, "RPM", self.v_rpm, 8)
        cell(0, 1, "Coolant", self.v_coolant, 13, list(MILL_COOLANT))

    def build_stock_fields(self, grid):
        self.v_stock_x = tk.StringVar(value="6.0")
        self.v_stock_y = tk.StringVar(value="4.0")
        self.v_origin = tk.StringVar(value=list(MILL_ORIGIN_ANCHORS)[0])

        def cell(col, row, label, var, width=8, values=None):
            f = ttk.Frame(grid, style="Panel.TFrame")
            ttk.Label(f, text=label, style="Panel.TLabel").pack(anchor="w")
            if values:
                ttk.Combobox(f, textvariable=var, values=values, width=width,
                            state="readonly").pack(fill="x")
            else:
                ttk.Entry(f, textvariable=var, width=width).pack(fill="x")
            f.grid(row=row, column=col, padx=(0, 16), pady=(0, 8), sticky="w")

        cell(0, 0, "Stock X", self.v_stock_x, 9)
        cell(1, 0, "Stock Y", self.v_stock_y, 9)
        cell(2, 0, "Part zero (origin)", self.v_origin, 24, list(MILL_ORIGIN_ANCHORS))

        self.v_stock_x.trace_add("write", lambda *_: self._draw_backplot())
        self.v_stock_y.trace_add("write", lambda *_: self._draw_backplot())
        self.v_origin.trace_add("write", lambda *_: self._draw_backplot())

    # ---- operation forms ----
    def build_op_form(self, name):
        if name == "Drilling":
            self._drill_cycle_var = tk.StringVar(value=list(MILL_DRILL_LABELS)[0])
            sub = ttk.Frame(self.form, style="Panel.TFrame")

            def rebuild():
                for w in sub.winfo_children():
                    w.destroy()
                key = MILL_DRILL_LABELS[self._drill_cycle_var.get()]
                _, _, peck_mode, needs_dwell = mill.DRILL_CYCLES[key]
                self.field_vars["z"] = tk.StringVar(value="-0.5")
                self._field_row(sub, "Final Z Depth", self.field_vars["z"])
                self.field_vars["r"] = tk.StringVar(value="0.1")
                self._field_row(sub, "R Plane", self.field_vars["r"])
                if peck_mode == "peck":
                    self.field_vars["q"] = tk.StringVar(value="0.1")
                    self._field_row(sub, "Q Peck", self.field_vars["q"])
                if needs_dwell:
                    self.field_vars["dwell"] = tk.StringVar(value="1.0")
                    self._field_row(sub, "Dwell (sec)", self.field_vars["dwell"])
                self.field_vars["f"] = tk.StringVar(value="5.0")
                self._field_row(sub, "Feed Rate", self.field_vars["f"])

            self._combo_row(self.form, "Cycle", self._drill_cycle_var,
                           list(MILL_DRILL_LABELS), width=30, command=rebuild)
            sub.pack(fill="x")
            rebuild()
            ttk.Separator(self.form, orient="horizontal").pack(fill="x", pady=(6, 6))
            ttk.Label(self.form, text="Holes", style="Panel.TLabel",
                     font=FONT_UI_BOLD).pack(anchor="w", pady=(0, 4))
            self._point_editor(self.form, "X", "Y")
            self._bolt_circle_editor(self.form)

        elif name == "Facing":
            for key, label, default in [
                ("ox", "Origin X offset", "0"), ("oy", "Origin Y offset", "0"),
                ("length", "Part Length X", "4.0"), ("width", "Part Width Y", "2.0"),
                ("z", "Z Depth", "-0.05"), ("dia", "Cutter Diameter", "1.0"),
                ("pct", "Stepover %", "50"), ("f", "Feed Rate", "20.0"),
            ]:
                var = tk.StringVar(value=default)
                self._field_row(self.form, label, var)
                self.field_vars[key] = var

        elif name == "Tapping":
            for key, label, default in [
                ("rpm", "RPM", "600"), ("tpi", "Threads Per Inch", "20"),
                ("z", "Z Depth", "-0.6"), ("r", "R Plane", "0.1"),
            ]:
                var = tk.StringVar(value=default)
                self._field_row(self.form, label, var)
                self.field_vars[key] = var
            ttk.Separator(self.form, orient="horizontal").pack(fill="x", pady=(6, 6))
            ttk.Label(self.form, text="Tap locations", style="Panel.TLabel",
                     font=FONT_UI_BOLD).pack(anchor="w", pady=(0, 4))
            self._point_editor(self.form, "X", "Y")
            self._bolt_circle_editor(self.form)

        elif name == "Circular Pocket":
            self._cp_mode = tk.StringVar(value=list(MILL_CIRC_MODE)[0])
            for key, label, default in [
                ("cx", "Center X", "0"), ("cy", "Center Y", "0"),
                ("start_z", "Starting Z Surface", "0.0"), ("final_z", "Final Z Floor", "-0.5"),
                ("max_step", "Max Z Stepdown", "0.1"), ("p_dia", "Pocket Diameter", "1.0"),
                ("t_dia", "Tool Diameter", "0.25"), ("feed", "Feed Rate", "10.0"),
            ]:
                var = tk.StringVar(value=default)
                self._field_row(self.form, label, var)
                self.field_vars[key] = var
            sub = ttk.Frame(self.form, style="Panel.TFrame")

            def rebuild():
                for w in sub.winfo_children():
                    w.destroy()
                if MILL_CIRC_MODE[self._cp_mode.get()] == "2":
                    self.field_vars["stepover_pct"] = tk.StringVar(value="50")
                    self._field_row(sub, "Radial Stepover %", self.field_vars["stepover_pct"])
                else:
                    self.field_vars.pop("stepover_pct", None)

            self._combo_row(self.form, "Mode", self._cp_mode, list(MILL_CIRC_MODE),
                           width=28, command=rebuild)
            sub.pack(fill="x")
            rebuild()

        elif name == "Rectangular Pocket":
            self._rp_mode = tk.StringVar(value=list(MILL_RECT_MODE)[0])
            for key, label, default in [
                ("cx", "Center X", "0"), ("cy", "Center Y", "0"),
                ("z", "Final Z", "-0.3"), ("length", "Length X", "2.0"),
                ("width", "Width Y", "1.0"), ("t_dia", "Tool Diameter", "0.25"),
                ("f", "Feed Rate", "10.0"),
            ]:
                var = tk.StringVar(value=default)
                self._field_row(self.form, label, var)
                self.field_vars[key] = var
            sub = ttk.Frame(self.form, style="Panel.TFrame")

            def rebuild():
                for w in sub.winfo_children():
                    w.destroy()
                if MILL_RECT_MODE[self._rp_mode.get()] == "2":
                    self.field_vars["max_step"] = tk.StringVar(value="0.1")
                    self._field_row(sub, "Max Z Stepdown", self.field_vars["max_step"])
                    self.field_vars["stepover_pct"] = tk.StringVar(value="50")
                    self._field_row(sub, "Stepover %", self.field_vars["stepover_pct"])
                else:
                    self.field_vars.pop("max_step", None)
                    self.field_vars.pop("stepover_pct", None)

            self._combo_row(self.form, "Mode", self._rp_mode, list(MILL_RECT_MODE),
                           width=28, command=rebuild)
            sub.pack(fill="x")
            rebuild()

        else:  # Profile / Contour
            for key, label, default in [
                ("start_z", "Starting Z Surface", "0.0"), ("final_z", "Final Z Floor", "-0.5"),
                ("max_step", "Max Z Stepdown", "0.1"), ("f", "Feed Rate", "10.0"),
            ]:
                var = tk.StringVar(value=default)
                self._field_row(self.form, label, var)
                self.field_vars[key] = var

            self._use_comp = tk.BooleanVar(value=False)
            comp_sub = ttk.Frame(self.form, style="Panel.TFrame")

            def rebuild_comp():
                for w in comp_sub.winfo_children():
                    w.destroy()
                if self._use_comp.get():
                    self._comp_side = tk.StringVar(value=list(MILL_COMP_SIDE)[0])
                    self._combo_row(comp_sub, "Comp side", self._comp_side,
                                   list(MILL_COMP_SIDE), width=14)
                    self.field_vars["d"] = tk.StringVar(value="1")
                    self._field_row(comp_sub, "D offset register", self.field_vars["d"])
                else:
                    self.field_vars.pop("d", None)

            self._check_row(self.form, "Use cutter comp (G41/G42)", self._use_comp,
                           command=rebuild_comp)
            comp_sub.pack(fill="x")
            rebuild_comp()

            for key, label, default in [("plunge_x", "Plunge X", "-0.5"), ("plunge_y", "Plunge Y", "-0.5")]:
                var = tk.StringVar(value=default)
                self._field_row(self.form, label, var)
                self.field_vars[key] = var

            self._closed = tk.BooleanVar(value=True)
            self._check_row(self.form, "Closed profile", self._closed)

            ttk.Separator(self.form, orient="horizontal").pack(fill="x", pady=(6, 6))
            ttk.Label(self.form, text="Profile points", style="Panel.TLabel",
                     font=FONT_UI_BOLD).pack(anchor="w", pady=(0, 4))
            self._point_editor(self.form, "X", "Y")

    # ---- bolt-hole circle (drilling / tapping) ----
    def _bolt_circle_editor(self, parent):
        box = ttk.Frame(parent, style="Panel.TFrame")
        box.pack(fill="x", pady=(8, 0))
        ttk.Label(box, text="Bolt circle", style="Panel.TLabel",
                  font=FONT_UI_BOLD).pack(anchor="w")
        self._bc_vars = {}
        for row_fields in ((("cx", "Center X", "0"), ("cy", "Center Y", "0")),
                           (("dia", "Dia", "2.0"), ("count", "Holes", "6"), ("start", "Start°", "0"))):
            row = ttk.Frame(box, style="Panel.TFrame")
            row.pack(fill="x", pady=2)
            for key, label, default in row_fields:
                self._bc_vars[key] = tk.StringVar(value=default)
                ttk.Label(row, text=label, style="Panel.TLabel").pack(side="left")
                ttk.Entry(row, textvariable=self._bc_vars[key], width=6).pack(side="left", padx=(2, 8))
        ttk.Button(box, text="+ Add bolt circle holes",
                   command=self._add_bolt_circle).pack(fill="x", pady=(2, 0))

    def _add_bolt_circle(self):
        v = {k: var.get() for k, var in self._bc_vars.items()}
        try:
            pts = mill.bolt_circle_points(v["cx"], v["cy"], v["dia"], v["count"], v["start"])
        except ValueError as exc:
            messagebox.showerror("Bad bolt circle", str(exc))
            return
        for a, b in pts:
            self.points.append((a, b))
            self.pt_list.insert("end", f"{a:.4f}, {b:.4f}")
        self.pt_list.see("end")

    def estimate_text(self, program_text):
        return mill.cycle_time_summary(program_text)

    # ---- dispatch ----
    def current_op_gcode(self):
        name = self.v_op.get()
        v = {k: var.get() for k, var in self.field_vars.items()}
        if name == "Drilling":
            key = MILL_DRILL_LABELS[self._drill_cycle_var.get()]
            return mill.build_drilling(key, v["z"], v["r"], v.get("q"), v.get("dwell"),
                                       v["f"], self.points)
        if name == "Facing":
            return mill.build_facing(v["ox"], v["oy"], v["length"], v["width"],
                                     v["z"], v["dia"], v["pct"], v["f"])
        if name == "Tapping":
            return mill.build_tapping(v["rpm"], v["tpi"], v["z"], v["r"], self.points)
        if name == "Circular Pocket":
            mode = MILL_CIRC_MODE[self._cp_mode.get()]
            return mill.build_circular_pocket(mode, v["cx"], v["cy"], v["start_z"], v["final_z"],
                                              v["max_step"], v["p_dia"], v["t_dia"], v["feed"],
                                              v.get("stepover_pct"))
        if name == "Rectangular Pocket":
            mode = MILL_RECT_MODE[self._rp_mode.get()]
            return mill.build_rectangular_pocket(mode, v["cx"], v["cy"], v["z"], v["length"],
                                                 v["width"], v["t_dia"], v["f"],
                                                 v.get("max_step"), v.get("stepover_pct"))
        # Profile / Contour
        use_comp = self._use_comp.get()
        comp_side = MILL_COMP_SIDE[self._comp_side.get()] if use_comp else None
        return mill.build_profile(v["start_z"], v["final_z"], v["max_step"], v["f"],
                                  use_comp, comp_side, v.get("d"),
                                  v["plunge_x"], v["plunge_y"], self.points, self._closed.get())

    def coolant_line(self):
        code, label = MILL_COOLANT[self.v_coolant.get()]
        return f"{code} ({label})\n"

    def build_program(self):
        header = mill.generate_header(self.v_prog.get(), self.v_comment.get(),
                                      self.v_wcs.get(), self.v_rpm.get(),
                                      int(self.v_tool.get()))
        return header + self._assemble_operations() + mill.generate_footer()

    def parse_toolpath(self, text):
        return parse_mill_toolpath(text)

    def program_number(self):
        return mill.validate_program_number(self.v_prog.get())

    # ---- per-op tool/RPM change ----
    def initial_active_state(self):
        try:
            self.active_tool = mill.validate_tool(self.v_tool.get())
        except ValueError:
            self.active_tool = 1
        try:
            self.active_rpm = mill.validate_rpm(self.v_rpm.get())
        except ValueError:
            self.active_rpm = 1200

    def tool_summary(self):
        return f"T{self.active_tool}  @  {self.active_rpm} RPM"

    def build_tool_change_form(self, parent):
        self._tc_vars["tool"] = tk.StringVar(value=str(self.active_tool))
        self._field_row(parent, "New Tool #", self._tc_vars["tool"])
        self._tc_vars["rpm"] = tk.StringVar(value=str(self.active_rpm))
        self._field_row(parent, "New RPM", self._tc_vars["rpm"])

    def compute_tool_change(self):
        tool = mill.validate_tool(self._tc_vars["tool"].get())
        rpm = mill.validate_rpm(self._tc_vars["rpm"].get())
        block = mill.change_tool_block(tool, rpm)
        return block, {"tool": tool, "rpm": rpm}

    def apply_tool_state(self, state):
        self.active_tool = state["tool"]
        self.active_rpm = state["rpm"]

    def _stock_rect(self):
        try:
            sx = mill.parse_float(self.v_stock_x.get(), "Stock X")
            sy = mill.parse_float(self.v_stock_y.get(), "Stock Y")
            if sx > 0 and sy > 0:
                x0m, x1m, y0m, y1m = MILL_ORIGIN_ANCHORS[self.v_origin.get()]
                return x0m * sx, x1m * sx, y0m * sy, y1m * sy
        except (ValueError, OverflowError, KeyError):
            pass
        return None

    def get_extra_bounds(self):
        rect = self._stock_rect()
        if rect:
            x0, x1, y0, y1 = rect
            return [x0, x1], [y0, y1]
        return [], []

    def draw_before(self, c, to_px, w, h):
        rect = self._stock_rect()
        if rect:
            x0, x1, y0, y1 = rect
            px0, py0 = to_px(x0, y0)
            px1, py1 = to_px(x1, y1)
            c.create_rectangle(px0, py0, px1, py1, outline=ACCENT_GREEN, dash=(2, 2), width=1)
            c.create_text(min(px0, px1) + 4, min(py0, py1) - 6, fill=ACCENT_GREEN,
                          anchor="w", text="STOCK", font=FONT_UI)
        # Part-zero / home point. Drawn as a filled accent ring + offset label
        # so it reads clearly even when the chosen anchor puts it right on a
        # stock corner, instead of a plain crosshair the STOCK label used to sit on.
        # The old version drew both labels stacked on the same damn pixel --
        # looked like garbage and nobody could tell what they were looking at.
        ox, oy = to_px(0.0, 0.0)
        c.create_oval(ox - 5, oy - 5, ox + 5, oy + 5, outline=ACCENT, width=2)
        c.create_line(ox - 10, oy, ox + 10, oy, fill=ACCENT)
        c.create_line(ox, oy - 10, ox, oy + 10, fill=ACCENT)
        c.create_text(ox + 10, oy + 12, fill=ACCENT, anchor="w", text="HOME", font=FONT_UI)


# ===========================================================================
# LATHE tab (2-axis, dimaio_lathe_vps.py)
# ===========================================================================

LATHE_SIMPLE_OPS = {
    "Facing": [
        ("od", "Stock OD (dia)", ""), ("z_start", "Z start", "0.05"),
        ("z_final", "Z final", "0.0"), ("step", "Z stepdown", "0.02"),
        ("center_x", "Cut to X (dia)", "0.0"), ("f", "Feed", "0.005"),
    ],
    "Grooving (G75)": [
        ("z", "Groove Z", ""), ("x_od", "Start X / OD (dia)", ""),
        ("x_bottom", "Groove bottom X (dia)", ""), ("peck", "Peck depth", "0.02"),
        ("f", "Feed", "0.003"),
    ],
    "Threading (G76)": [
        ("z_end", "Thread end Z", ""), ("major_x", "Major dia X", ""),
        ("depth", "Thread depth (radial)", ""), ("first", "First pass depth", ""),
        ("tpi", "TPI", ""), ("z_start", "Thread start Z", "0.1"),
    ],
    "Parting / cutoff": [
        ("z", "Part-off Z", ""), ("x_od", "Stock OD (dia)", ""),
        ("x_final", "Cut to X (dia)", "0.0"), ("f", "Feed", "0.002"),
    ],
    "Drill (G83 peck)": [
        ("x", "X (dia, 0=center)", "0.0"), ("z", "Z final", ""),
        ("r", "R retract", "0.1"), ("q", "Q peck", "0.1"), ("f", "Feed", "0.005"),
    ],
}
LATHE_OP_NAMES = list(lathe.CONTOUR_OPS) + ["Raw point moves"] + list(LATHE_SIMPLE_OPS)
LATHE_COOLANT = {"Flood M08": "M08 (FLOOD COOLANT ON)\n", "Off M09": "M09 (COOLANT OFF)\n"}
# Where program Z0 sits on the stock: (z0_mult, z1_mult) scale the stock
# length into a rect drawn relative to that origin.
LATHE_ORIGIN_ANCHORS = {
    "Right end / finished face = Z0 (stock -Z)": (-1.0, 0.0),
    "Left end / chuck face = Z0 (stock +Z)": (0.0, 1.0),
    "Center of stock = Z0": (-0.5, 0.5),
}


def lathe_dispatch_simple(name, v):
    if name == "Facing":
        return lathe.build_facing(v["od"], v["z_start"], v["z_final"], v["step"], v["center_x"], v["f"])
    if name == "Grooving (G75)":
        return lathe.build_grooving(v["z"], v["x_od"], v["x_bottom"], v["peck"], v["f"])
    if name == "Threading (G76)":
        return lathe.build_threading(v["z_end"], v["major_x"], v["depth"], v["first"], v["tpi"], v["z_start"])
    if name == "Parting / cutoff":
        return lathe.build_parting(v["z"], v["x_od"], v["x_final"], v["f"])
    if name == "Drill (G83 peck)":
        return lathe.build_drilling(v["x"], v["z"], v["r"], v["q"], v["f"])
    raise ValueError(f"Unknown op {name!r}")


class LatheTab(MachineTab):
    icon_map = {
        "OD contour (G71)": "◎", "Face contour (G72)": "◐", "Pattern repeat (G73)": "≈",
        "Raw point moves": "•", "Facing": "▬", "Grooving (G75)": "∪",
        "Threading (G76)": "★", "Parting / cutoff": "✂",
        "Drill (G83 peck)": "◉",
    }

    mirror_plot = True

    def op_names(self):
        return LATHE_OP_NAMES

    def axis_labels(self):
        return "Z", "radius"

    # ---- setup bar ----
    def build_setup_fields(self, grid):
        self.v_prog = tk.StringVar(value="1")
        self.v_comment = tk.StringVar(value="PART")
        self.v_tool = tk.StringVar(value="1")
        self.v_offset = tk.StringVar(value="1")
        self.v_wcs = tk.StringVar(value="G54")
        self.v_spindle = tk.StringVar(value="G97")
        self.v_sval = tk.StringVar(value="1200")
        self.v_cap = tk.StringVar(value="3000")
        self.v_coolant = tk.StringVar(value="Flood M08")

        def cell(col, row, label, var, width=8, values=None):
            f = ttk.Frame(grid, style="Panel.TFrame")
            ttk.Label(f, text=label, style="Panel.TLabel").pack(anchor="w")
            if values:
                ttk.Combobox(f, textvariable=var, values=values, width=width,
                            state="readonly").pack(fill="x")
            else:
                ttk.Entry(f, textvariable=var, width=width).pack(fill="x")
            f.grid(row=row, column=col, padx=(0, 16), pady=(0, 8), sticky="w")

        cell(0, 0, "Program #", self.v_prog, 8)
        cell(1, 0, "Comment", self.v_comment, 18)
        cell(2, 0, "Tool", self.v_tool, 6)
        cell(3, 0, "Offset", self.v_offset, 6)
        cell(4, 0, "WCS", self.v_wcs, 9, sorted(lathe.WCS_OPTIONS))

        cell(0, 1, "Spindle", self.v_spindle, 7, ["G96", "G97"])
        cell(1, 1, "SFM / RPM", self.v_sval, 9)
        cell(2, 1, "Max RPM (G96)", self.v_cap, 9)
        cell(3, 1, "Coolant", self.v_coolant, 13, list(LATHE_COOLANT))

    def build_stock_fields(self, grid):
        self.v_stock_od = tk.StringVar(value="2.0")
        self.v_stock_len = tk.StringVar(value="3.0")
        self.v_origin = tk.StringVar(value=list(LATHE_ORIGIN_ANCHORS)[0])

        def cell(col, row, label, var, width=8, values=None):
            f = ttk.Frame(grid, style="Panel.TFrame")
            ttk.Label(f, text=label, style="Panel.TLabel").pack(anchor="w")
            if values:
                ttk.Combobox(f, textvariable=var, values=values, width=width,
                            state="readonly").pack(fill="x")
            else:
                ttk.Entry(f, textvariable=var, width=width).pack(fill="x")
            f.grid(row=row, column=col, padx=(0, 16), pady=(0, 8), sticky="w")

        cell(0, 0, "Stock OD", self.v_stock_od, 9)
        cell(1, 0, "Stock length", self.v_stock_len, 9)
        cell(2, 0, "Part zero (origin)", self.v_origin, 32, list(LATHE_ORIGIN_ANCHORS))

        self.v_stock_od.trace_add("write", lambda *_: self._draw_backplot())
        self.v_stock_len.trace_add("write", lambda *_: self._draw_backplot())
        self.v_origin.trace_add("write", lambda *_: self._draw_backplot())

    # ---- operation forms ----
    def build_op_form(self, name):
        if name == "Raw point moves":
            self.field_vars["f"] = tk.StringVar(value="0.005")
            self._field_row(self.form, "Feed", self.field_vars["f"])
            self._point_editor(self.form, "X", "Z")

        elif name in lathe.CONTOUR_OPS:
            # G71 / G72 / G73 share one form: their own fields + a profile.
            self.segments = []
            for key, label, default in lathe.CONTOUR_OPS[name]:
                var = tk.StringVar(value=default)
                self._field_row(self.form, label, var)
                self.field_vars[key] = var

            ttk.Separator(self.form, orient="horizontal").pack(fill="x", pady=(6, 6))
            ttk.Label(self.form, text="Profile segments", style="Panel.TLabel",
                     font=FONT_UI_BOLD).pack(anchor="w", pady=(0, 4))

            add = ttk.Frame(self.form, style="Panel.TFrame")
            self._seg_type = tk.StringVar(value="line")
            self._seg_dir = tk.StringVar(value="G02")
            self._seg_r = tk.StringVar()
            self._seg_x = tk.StringVar()
            self._seg_z = tk.StringVar()
            ttk.Combobox(add, textvariable=self._seg_type, values=["line", "arc"],
                        state="readonly", width=5).pack(side="left")
            ttk.Combobox(add, textvariable=self._seg_dir, values=["G02", "G03"],
                        state="readonly", width=5).pack(side="left", padx=2)
            ttk.Label(add, text="R", style="Panel.TLabel").pack(side="left", padx=(4, 0))
            ttk.Entry(add, textvariable=self._seg_r, width=5).pack(side="left", padx=2)
            ttk.Label(add, text="X", style="Panel.TLabel").pack(side="left")
            ttk.Entry(add, textvariable=self._seg_x, width=5).pack(side="left", padx=2)
            ttk.Label(add, text="Z", style="Panel.TLabel").pack(side="left")
            ttk.Entry(add, textvariable=self._seg_z, width=5).pack(side="left", padx=2)
            add.pack(fill="x", pady=(0, 4))
            ttk.Button(self.form, text="+ Segment", command=self._add_segment).pack(fill="x")

            seg_row = ttk.Frame(self.form, style="Panel.TFrame")
            seg_row.pack(fill="both", expand=True, pady=(6, 2))
            self.seg_list = make_listbox(seg_row, height=6)
            self.seg_list.pack(side="left", fill="both", expand=True)
            seg_sb = ttk.Scrollbar(seg_row, command=self.seg_list.yview)
            seg_sb.pack(side="left", fill="y")
            self.seg_list.config(yscrollcommand=seg_sb.set)
            ttk.Button(self.form, text="Remove selected segment",
                      command=self._remove_segment).pack(fill="x")

        else:
            for key, label, default in LATHE_SIMPLE_OPS[name]:
                var = tk.StringVar(value=default)
                self._field_row(self.form, label, var)
                self.field_vars[key] = var

    def _add_segment(self):
        # Validate the damn segment BEFORE it goes in the list -- a bad entry
        # sitting in there silently is way worse than an error dialog.
        try:
            x = lathe.parse_float(self._seg_x.get(), "X")
            z = lathe.parse_float(self._seg_z.get(), "Z")
            if self._seg_type.get() == "arc":
                r = lathe.parse_float(self._seg_r.get(), "R")
                seg = ("arc", self._seg_dir.get(), r, x, z)
                label = f"ARC {self._seg_dir.get()} R{r:.4f} X{x:.4f} Z{z:.4f}"
            else:
                seg = ("line", x, z)
                label = f"LINE X{x:.4f} Z{z:.4f}"
        except ValueError as exc:
            messagebox.showerror("Bad segment", str(exc))
            return
        self.segments.append(seg)
        self.seg_list.insert("end", label)

    def _remove_segment(self):
        sel = self.seg_list.curselection()
        if sel:
            i = sel[0]
            self.seg_list.delete(i)
            del self.segments[i]

    # ---- dispatch ----
    def current_op_gcode(self):
        name = self.v_op.get()
        if name == "Raw point moves":
            return lathe.build_raw_points(self.points, self.field_vars["f"].get())
        v = {k: var.get() for k, var in self.field_vars.items()}
        if name in lathe.CONTOUR_OPS:
            return lathe.build_contour(name, v, self.segments)
        return lathe_dispatch_simple(name, v)

    def coolant_line(self):
        return LATHE_COOLANT[self.v_coolant.get()]

    def build_program(self):
        mode = self.v_spindle.get()
        spindle = lathe.build_spindle(mode, self.v_sval.get(),
                                      self.v_cap.get() if mode == "G96" else None)
        header = lathe.generate_header(self.v_prog.get(), self.v_comment.get(),
                                       self.v_wcs.get(), spindle,
                                       int(self.v_tool.get()), int(self.v_offset.get()))
        return header + self._assemble_operations() + lathe.generate_footer()

    def parse_toolpath(self, text):
        return lathe.parse_toolpath(text)

    def program_number(self):
        return lathe.validate_program_number(self.v_prog.get())

    # ---- per-op tool/offset/spindle change ----
    def initial_active_state(self):
        try:
            self.active_tool = lathe.validate_tool(self.v_tool.get())
        except ValueError:
            self.active_tool = 1
        try:
            self.active_offset = lathe.validate_offset(self.v_offset.get())
        except ValueError:
            self.active_offset = 1
        self.active_spindle_mode = self.v_spindle.get() if self.v_spindle.get() in ("G96", "G97") else "G97"
        self.active_spindle_value = self.v_sval.get()
        self.active_spindle_cap = self.v_cap.get()

    def tool_summary(self):
        try:
            tag = lathe.format_tool(self.active_tool, self.active_offset)
        except ValueError:
            tag = f"T{self.active_tool}{self.active_offset}"
        if self.active_spindle_mode == "G96":
            return f"{tag}  G96 S{self.active_spindle_value} (cap {self.active_spindle_cap})"
        return f"{tag}  G97 S{self.active_spindle_value}"

    def build_tool_change_form(self, parent):
        self._tc_vars["tool"] = tk.StringVar(value=str(self.active_tool))
        self._field_row(parent, "New Tool #", self._tc_vars["tool"])
        self._tc_vars["offset"] = tk.StringVar(value=str(self.active_offset))
        self._field_row(parent, "New Offset", self._tc_vars["offset"])
        self._tc_vars["spindle_mode"] = tk.StringVar(value=self.active_spindle_mode)
        self._combo_row(parent, "Spindle mode", self._tc_vars["spindle_mode"], ["G96", "G97"], width=8)
        self._tc_vars["spindle_value"] = tk.StringVar(value=str(self.active_spindle_value))
        self._field_row(parent, "SFM / RPM", self._tc_vars["spindle_value"])
        self._tc_vars["spindle_cap"] = tk.StringVar(value=str(self.active_spindle_cap))
        self._field_row(parent, "Max RPM (G96)", self._tc_vars["spindle_cap"])

    def estimate_text(self, program_text):
        return lathe.cycle_time_summary(program_text)

    def compute_tool_change(self):
        tool = lathe.validate_tool(self._tc_vars["tool"].get())
        offset = lathe.validate_offset(self._tc_vars["offset"].get())
        mode = self._tc_vars["spindle_mode"].get()
        spindle_value = self._tc_vars["spindle_value"].get()
        spindle_cap = self._tc_vars["spindle_cap"].get()
        spindle_block = lathe.build_spindle(mode, spindle_value,
                                            spindle_cap if mode == "G96" else None)
        block = lathe.change_tool_block(tool, offset, spindle_block)
        return block, {"tool": tool, "offset": offset, "spindle_mode": mode,
                       "spindle_value": spindle_value, "spindle_cap": spindle_cap}

    def apply_tool_state(self, state):
        self.active_tool = state["tool"]
        self.active_offset = state["offset"]
        self.active_spindle_mode = state["spindle_mode"]
        self.active_spindle_value = state["spindle_value"]
        self.active_spindle_cap = state["spindle_cap"]

    def _stock(self):
        try:
            s_od = lathe.parse_float(self.v_stock_od.get(), "Stock OD")
            s_len = lathe.parse_float(self.v_stock_len.get(), "Stock len")
            if s_od > 0 and s_len > 0:
                z0m, z1m = LATHE_ORIGIN_ANCHORS[self.v_origin.get()]
                return s_od / 2.0, z0m * s_len, z1m * s_len
        except (ValueError, OverflowError, KeyError):
            pass
        return None

    def get_extra_bounds(self):
        stock = self._stock()
        if stock:
            s_r, z0, z1 = stock
            return [z0, z1], [s_r]
        return [], []

    def draw_before(self, c, to_px, w, h):
        stock = self._stock()
        if stock:
            s_r, z0, z1 = stock
            # full bar, both sides of the centerline, to match the mirrored path
            sx0, sy0 = to_px(z0, -s_r)
            sx1, sy1 = to_px(z1, s_r)
            c.create_rectangle(sx0, sy0, sx1, sy1, outline=ACCENT_GREEN, dash=(2, 2), width=1)
            c.create_text(min(sx0, sx1) + 4, min(sy0, sy1) - 6, fill=ACCENT_GREEN,
                         anchor="w", text="STOCK", font=FONT_UI)
        # centerline (radius = 0), spanning the full plot width
        _, y0 = to_px(0.0, 0.0)
        c.create_line(0, y0, w, y0, fill=BORDER, dash=(4, 3))
        c.create_text(w - 10, y0 - 10, fill=FG_DIM, text="CL", anchor="e", font=FONT_UI)
        # part-zero / home point, marked distinctly from the stock boundary
        ox, oy = to_px(0.0, 0.0)
        c.create_oval(ox - 5, oy - 5, ox + 5, oy + 5, outline=ACCENT, width=2)
        c.create_line(ox, oy - 10, ox, oy + 10, fill=ACCENT)
        c.create_text(ox, oy + 14, fill=ACCENT, anchor="n", text="HOME", font=FONT_UI)


# ===========================================================================
# App shell
# ===========================================================================
class App:
    def __init__(self, root):
        self.root = root
        root.title("Dimaio Terminal VPS")
        # 1220x760 fits most screens but it's still tight once you've got
        # Program Setup AND the Operation panel both fighting for vertical
        # space -- that's exactly why the left panel scrolls now instead of
        # just chopping the Add/Save buttons off and leaving you stuck.
        root.geometry("1220x760")
        root.minsize(940, 580)
        root.configure(bg=BG)

        apply_theme(root)

        header = tk.Frame(root, bg=BG)
        header.pack(fill="x", padx=14, pady=(12, 6))
        tk.Label(header, text="DIMAIO TERMINAL VPS", bg=BG, fg=FG,
                font=FONT_TITLE).pack(side="left")
        tk.Label(header, text="  Mill + Lathe G-code generator  •  verify before running",
                bg=BG, fg=FG_DIM, font=FONT_UI).pack(side="left", padx=(10, 0))
        ttk.Separator(root, orient="horizontal").pack(fill="x", padx=14)

        nb = ttk.Notebook(root)
        nb.pack(fill="both", expand=True, padx=10, pady=10)

        mill_tab = MillTab(nb)
        lathe_tab = LatheTab(nb)
        nb.add(mill_tab, text="  ■  MILL (3-AXIS)  ")
        nb.add(lathe_tab, text="  ◎  LATHE (2-AXIS)  ")

        # Ctrl+S saves whichever tab you're actually looking at. "break" stops
        # the Text widget's own Ctrl+S class binding from also firing.
        def _ctrl_s(_e=None):
            root.nametowidget(nb.select())._save()
            return "break"
        root.bind_all("<Control-s>", _ctrl_s)
        root.bind_all("<Control-S>", _ctrl_s)


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
