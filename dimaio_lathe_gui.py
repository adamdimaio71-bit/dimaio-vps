"""
Dimaio Lathe Terminal VPS -- Tkinter GUI

Front-end for dimaio_lathe_vps.py. Keep both files in the same folder.
All G-code logic lives in the core module's build_* functions; this file only
collects parameters and shows the result. Run:  python dimaio_lathe_gui.py
"""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog

import dimaio_lathe_vps as core

# The backplot runs on core.parse_toolpath -- the same simulator as the
# cycle-time estimate -- so there's no second lathe parser to drift out of sync.

# Simple ops: name -> list of (key, label, default). Built by dispatch below.
SIMPLE_OPS = {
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

OP_NAMES = list(core.CONTOUR_OPS) + ["Raw point moves"] + list(SIMPLE_OPS)

OP_ICON = {
    "OD contour (G71)": "◎", "Face contour (G72)": "◐", "Pattern repeat (G73)": "≈",
    "Raw point moves": "•", "Facing": "▬", "Grooving (G75)": "∪",
    "Threading (G76)": "★", "Parting / cutoff": "✂",
    "Drill (G83 peck)": "◉",
}

# ---- dark theme palette, shared by widgets and the backplot canvas ----
BG = "#1b1f24"
BG_PANEL = "#21262d"
BG_INPUT = "#2b3138"
BG_INPUT_ALT = "#262c33"
FG = "#d7dde3"
FG_DIM = "#8b949e"
BORDER = "#30363d"
ACCENT = "#3b9fe0"      # blue  -- matches the backplot arc color
ACCENT_GREEN = "#36c26b"  # green -- matches the backplot feed color
ACCENT_RED = "#e2554b"   # red   -- matches the backplot rapid color
FONT_UI = ("Segoe UI", 9)
FONT_UI_BOLD = ("Segoe UI", 9, "bold")
FONT_TITLE = ("Segoe UI Semibold", 13)
FONT_CODE = ("Consolas", 10)


def dispatch_simple(name, v):
    if name == "Facing":
        return core.build_facing(v["od"], v["z_start"], v["z_final"], v["step"], v["center_x"], v["f"])
    if name == "Grooving (G75)":
        return core.build_grooving(v["z"], v["x_od"], v["x_bottom"], v["peck"], v["f"])
    if name == "Threading (G76)":
        return core.build_threading(v["z_end"], v["major_x"], v["depth"], v["first"], v["tpi"], v["z_start"])
    if name == "Parting / cutoff":
        return core.build_parting(v["z"], v["x_od"], v["x_final"], v["f"])
    if name == "Drill (G83 peck)":
        return core.build_drilling(v["x"], v["z"], v["r"], v["q"], v["f"])
    raise ValueError(f"Unknown op {name!r}")


def is_x11(widget):
    # Linux/BSD Tk reports the mouse wheel as buttons 4 (up) and 5 (down)
    # instead of <MouseWheel>, so the wheel handler needs those bound too.
    return widget.tk.call("tk", "windowingsystem") == "x11"


def wheel_step(e):
    # -1 up, +1 down, 0 to ignore. X11 sends Button-4/5 with no delta; other
    # platforms send <MouseWheel>, and only the sign of its delta is used.
    if e.num == 4:
        return -1
    if e.num == 5:
        return 1
    if e.delta:
        return -1 if e.delta > 0 else 1
    return 0


class LatheGUI:
    def __init__(self, root):
        self.root = root
        root.title("Dimaio Lathe Terminal VPS")
        root.geometry("1180x720")
        root.minsize(900, 560)
        root.configure(bg=BG)

        # Per-op parallel lists (same index = same op), not one pre-baked
        # string -- lets the final program be reassembled any time, e.g. to
        # drop a coolant line that didn't actually change from the op before it.
        self.op_tool_change = []
        self.op_coolant = []
        self.op_gcode = []
        self.op_labels = []           # matching display labels for the queue list
        self.field_vars = {}          # current op's entry vars
        self.points = []              # raw-point editor state
        self.segments = []            # contour editor state
        self._tc_vars = {}            # per-op tool-change sub-form vars

        self._build_theme()
        self._build_header()
        self._build_setup_bar()
        self._init_active_state()
        self._build_op_area()
        self._build_preview()
        self._refresh_form()
        self._refresh_preview()

    # ---- initial tool/offset/spindle state, before any per-op change ------
    def _init_active_state(self):
        try:
            self.active_tool = core.validate_tool(self.v_tool.get())
        except ValueError:
            self.active_tool = 1
        try:
            self.active_offset = core.validate_offset(self.v_offset.get())
        except ValueError:
            self.active_offset = 1
        self.active_spindle_mode = self.v_spindle.get() if self.v_spindle.get() in ("G96", "G97") else "G97"
        self.active_spindle_value = self.v_sval.get()
        self.active_spindle_cap = self.v_cap.get()

    def _tool_summary(self):
        try:
            tag = core.format_tool(self.active_tool, self.active_offset)
        except ValueError:
            tag = f"T{self.active_tool}{self.active_offset}"
        if self.active_spindle_mode == "G96":
            return f"{tag}  G96 S{self.active_spindle_value} (cap {self.active_spindle_cap})"
        return f"{tag}  G97 S{self.active_spindle_value}"

    def _update_tool_summary(self):
        self._tc_summary_label.config(text=f"Current: {self._tool_summary()}")

    def _build_tool_change_form(self, parent):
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

    def _compute_tool_change(self):
        tool = core.validate_tool(self._tc_vars["tool"].get())
        offset = core.validate_offset(self._tc_vars["offset"].get())
        mode = self._tc_vars["spindle_mode"].get()
        spindle_value = self._tc_vars["spindle_value"].get()
        spindle_cap = self._tc_vars["spindle_cap"].get()
        spindle_block = core.build_spindle(mode, spindle_value,
                                           spindle_cap if mode == "G96" else None)
        block = core.change_tool_block(tool, offset, spindle_block)
        return block, {"tool": tool, "offset": offset, "spindle_mode": mode,
                       "spindle_value": spindle_value, "spindle_cap": spindle_cap}

    def _apply_tool_state(self, state):
        self.active_tool = state["tool"]
        self.active_offset = state["offset"]
        self.active_spindle_mode = state["spindle_mode"]
        self.active_spindle_value = state["spindle_value"]
        self.active_spindle_cap = state["spindle_cap"]

    # ---- dark ttk theme, shared across every widget ------------------------
    def _build_theme(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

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
        self.root.option_add("*TCombobox*Listbox.background", BG_INPUT)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.root.option_add("*TCombobox*Listbox.font", FONT_UI)
        # Stop the wheel from silently changing combobox values mid-scroll
        # (Linux/X11 Tk sends the wheel as buttons 4/5, so those too).
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.root.unbind_class("TCombobox", seq)

        style.configure("TButton", background=BG_INPUT, foreground=FG,
                        font=FONT_UI, padding=(10, 6), borderwidth=0)
        style.map("TButton", background=[("active", "#394149"), ("pressed", "#394149")])

        style.configure("Accent.TButton", background=ACCENT_GREEN, foreground="#0c1a12",
                        font=FONT_UI_BOLD, padding=(10, 6))
        style.map("Accent.TButton", background=[("active", "#45d47e"), ("pressed", "#2ea85c")])

        style.configure("Danger.TButton", background=BG_INPUT, foreground=ACCENT_RED,
                        font=FONT_UI, padding=(10, 6))
        style.map("Danger.TButton", background=[("active", "#3a2426")])

        style.configure("TNotebook", background=BG_PANEL, borderwidth=0, tabmargins=(4, 4, 4, 0))
        style.configure("TNotebook.Tab", background=BG_INPUT_ALT, foreground=FG_DIM,
                        font=FONT_UI, padding=(14, 6), borderwidth=0)
        style.map("TNotebook.Tab",
                 background=[("selected", BG_PANEL)],
                 foreground=[("selected", FG)])

        style.configure("Vertical.TScrollbar", background=BG_INPUT, troughcolor=BG_PANEL,
                        bordercolor=BG_PANEL, arrowcolor=FG_DIM)
        style.configure("TSeparator", background=BORDER)
        style.configure("TPanedwindow", background=BG_PANEL)
        style.configure("Sash", sashthickness=6, gripcount=0)
        style.configure("TCheckbutton", background=BG_PANEL, foreground=FG, font=FONT_UI)
        style.map("TCheckbutton", background=[("active", BG_PANEL)])

    def _listbox(self, parent, **kw):
        # Plain tk.Listbox has no ttk theme, so color it to match by hand.
        defaults = dict(bg=BG_INPUT, fg=FG, selectbackground=ACCENT,
                        selectforeground="#0b1620", highlightthickness=1,
                        highlightbackground=BORDER, highlightcolor=ACCENT,
                        relief="flat", font=FONT_UI, activestyle="none")
        defaults.update(kw)
        return tk.Listbox(parent, **defaults)

    # ---- title bar -----------------------------------------------------------
    def _build_header(self):
        bar = tk.Frame(self.root, bg=BG)
        bar.pack(fill="x", padx=14, pady=(12, 6))
        tk.Label(bar, text="DIMAIO LATHE TERMINAL VPS", bg=BG, fg=FG,
                font=FONT_TITLE).pack(side="left")
        tk.Label(bar, text="  G-code generator • X = diameter, Z = length  •  verify before running",
                bg=BG, fg=FG_DIM, font=FONT_UI).pack(side="left", padx=(10, 0))
        ttk.Separator(self.root, orient="horizontal").pack(fill="x", padx=14)

    # ---- top: program setup ------------------------------------------------
    def _build_setup_bar(self):
        bar = ttk.LabelFrame(self.root, text="  PROGRAM SETUP  ")
        bar.pack(fill="x", padx=14, pady=10)
        grid = ttk.Frame(bar, style="Panel.TFrame")
        grid.pack(fill="x", padx=10, pady=10)

        self.v_prog = tk.StringVar(value="1")
        self.v_comment = tk.StringVar(value="PART")
        self.v_tool = tk.StringVar(value="1")
        self.v_offset = tk.StringVar(value="1")
        self.v_wcs = tk.StringVar(value="G54")
        self.v_spindle = tk.StringVar(value="G97")
        self.v_sval = tk.StringVar(value="1200")
        self.v_cap = tk.StringVar(value="3000")
        self.v_coolant = tk.StringVar(value="Flood M08")
        self.v_stock_od = tk.StringVar(value="2.0")
        self.v_stock_len = tk.StringVar(value="3.0")

        def cell(col, row, label, var, width=8, values=None):
            f = ttk.Frame(grid, style="Panel.TFrame")
            ttk.Label(f, text=label, style="Panel.TLabel").pack(anchor="w")
            if values:
                ttk.Combobox(f, textvariable=var, values=values, width=width,
                            state="readonly").pack(fill="x")
            else:
                ttk.Entry(f, textvariable=var, width=width).pack(fill="x")
            f.grid(row=row, column=col, padx=(0, 16), pady=(0, 8), sticky="w")

        # Row 0: program identity
        cell(0, 0, "Program #", self.v_prog, 8)
        cell(1, 0, "Comment", self.v_comment, 18)
        cell(2, 0, "Tool", self.v_tool, 6)
        cell(3, 0, "Offset", self.v_offset, 6)
        cell(4, 0, "WCS", self.v_wcs, 9, sorted(core.WCS_OPTIONS))

        # Row 1: spindle / coolant / stock
        cell(0, 1, "Spindle", self.v_spindle, 7, ["G96", "G97"])
        cell(1, 1, "SFM / RPM", self.v_sval, 9)
        cell(2, 1, "Max RPM (G96)", self.v_cap, 9)
        cell(3, 1, "Coolant", self.v_coolant, 13, ["Flood M08", "Off M09"])
        cell(4, 1, "Stock OD / Len", self.v_stock_od, 9)
        # second half of the stock pair, placed right next to it
        f = ttk.Frame(grid, style="Panel.TFrame")
        ttk.Label(f, text=" ", style="Panel.TLabel").pack(anchor="w")
        ttk.Entry(f, textvariable=self.v_stock_len, width=9).pack(fill="x")
        f.grid(row=1, column=5, padx=(0, 16), pady=(0, 8), sticky="w")

        self.v_stock_od.trace_add("write", lambda *_: self._draw_backplot())
        self.v_stock_len.trace_add("write", lambda *_: self._draw_backplot())

    # ---- tool/spindle change panel (above the op-specific form) -----------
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
                self._build_tool_change_form(sub)

        self._check_row(box, "Change tool / spindle for this operation",
                        self.tool_change_var, command=rebuild)
        sub.pack(fill="x")
        rebuild()

    # ---- middle: op selector + dynamic form --------------------------------
    def _build_op_area(self):
        wrap = ttk.Frame(self.root)
        wrap.pack(fill="both", expand=True, padx=14, pady=(0, 6))
        self.op_wrap = wrap

        left = ttk.LabelFrame(wrap, text="  OPERATION  ")
        left.pack(side="left", fill="y", padx=(0, 10))

        # Same reasoning as the unified GUI: the op form + point/segment lists
        # + queue can outgrow a modest window, clipping the Add/Remove/Clear/
        # Save buttons off the bottom with no way to reach them. Scroll it.
        left_canvas = tk.Canvas(left, bg=BG_PANEL, highlightthickness=0)
        left_vsb = ttk.Scrollbar(left, orient="vertical", command=left_canvas.yview)
        left_canvas.configure(yscrollcommand=left_vsb.set)
        left_vsb.pack(side="right", fill="y")
        left_canvas.pack(side="left", fill="both", expand=True)

        left_inner = ttk.Frame(left_canvas, style="Panel.TFrame")
        left_canvas.create_window((0, 0), window=left_inner, anchor="nw")

        # Natural width, not a fixed 300px that squeezes the form.
        def _left_inner_configure(_e=None):
            left_canvas.configure(scrollregion=left_canvas.bbox("all"),
                                  width=left_inner.winfo_reqwidth())
        left_inner.bind("<Configure>", _left_inner_configure)

        # Global handler that only acts inside this panel; Enter/Leave on the
        # canvas fires <Leave> when the pointer moves onto the embedded frame.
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
        self.root.bind_all("<MouseWheel>", _left_mousewheel, add="+")
        if is_x11(self.root):
            self.root.bind_all("<Button-4>", _left_mousewheel, add="+")
            self.root.bind_all("<Button-5>", _left_mousewheel, add="+")

        picker = ttk.Frame(left_inner, style="Panel.TFrame")
        picker.pack(fill="x", padx=10, pady=(10, 6))
        ttk.Label(picker, text="Add operation:", style="Panel.TLabel").pack(anchor="w")
        self.v_op = tk.StringVar(value=OP_NAMES[0])
        op_combo = ttk.Combobox(picker, textvariable=self.v_op, values=OP_NAMES,
                                state="readonly", width=26)
        op_combo.pack(fill="x", pady=(2, 0))
        self.v_op.trace_add("write", lambda *_: self._refresh_form())

        ttk.Separator(left_inner, orient="horizontal").pack(fill="x", padx=10, pady=(4, 0))
        self._build_tool_panel(left_inner)
        ttk.Separator(left_inner, orient="horizontal").pack(fill="x", padx=10)

        form_wrap = ttk.Frame(left_inner, style="Panel.TFrame")
        form_wrap.pack(fill="both", expand=False, padx=10, pady=(8, 4))
        self.form = form_wrap

        ttk.Button(left_inner, text="➕  Add operation", style="Accent.TButton",
                  command=self._add_op).pack(fill="x", padx=10, pady=(6, 10))

        ttk.Separator(left_inner, orient="horizontal").pack(fill="x", padx=10)

        ttk.Label(left_inner, text="  PROGRAM QUEUE  ", style="Panel.TLabel",
                 font=FONT_UI_BOLD, foreground=ACCENT).pack(anchor="w", padx=10, pady=(10, 4))
        queue_row = ttk.Frame(left_inner, style="Panel.TFrame")
        queue_row.pack(fill="both", padx=10)
        self.queue_list = self._listbox(queue_row, height=8)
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

    def _field_row(self, parent, label, var, width=12):
        row = ttk.Frame(parent, style="Panel.TFrame")
        ttk.Label(row, text=label, width=17, anchor="w", style="Panel.TLabel").pack(side="left")
        ttk.Entry(row, textvariable=var, width=width).pack(side="left", fill="x", expand=True)
        row.pack(fill="x", pady=2)

    def _combo_row(self, parent, label, var, values, width=14, command=None):
        row = ttk.Frame(parent, style="Panel.TFrame")
        ttk.Label(row, text=label, width=17, anchor="w", style="Panel.TLabel").pack(side="left")
        cb = ttk.Combobox(row, textvariable=var, values=values, state="readonly", width=width)
        cb.pack(side="left", fill="x", expand=True)
        if command:
            var.trace_add("write", lambda *_: command())
        row.pack(fill="x", pady=2)
        return cb

    def _check_row(self, parent, label, var, command=None):
        cb = ttk.Checkbutton(parent, text=label, variable=var, style="TCheckbutton")
        cb.pack(fill="x", pady=(4, 2), anchor="w")
        if command:
            # A trace reacts to ANY change to var (click, keyboard, or a script
            # setting it directly) -- Checkbutton's own command= only fires on a
            # real click.
            var.trace_add("write", lambda *_: command())
        return cb

    def _refresh_form(self):
        for w in self.form.winfo_children():
            w.destroy()
        self.field_vars = {}
        name = self.v_op.get()

        icon = OP_ICON.get(name, "•")
        ttk.Label(self.form, text=f"{icon}  {name}", style="Panel.TLabel",
                 font=FONT_UI_BOLD).pack(anchor="w", pady=(0, 6))

        if name == "Raw point moves":
            self._form_raw_points()
        elif name in core.CONTOUR_OPS:
            self._form_contour(name)
        else:
            for key, label, default in SIMPLE_OPS[name]:
                var = tk.StringVar(value=default)
                self._field_row(self.form, label, var)
                self.field_vars[key] = var

    def _simple_feed_field(self, default="0.005"):
        var = tk.StringVar(value=default)
        self._field_row(self.form, "Feed", var)
        return var

    # ---- raw point editor --------------------------------------------------
    def _form_raw_points(self):
        self.points = []
        self.field_vars["f"] = self._simple_feed_field()

        add = ttk.Frame(self.form, style="Panel.TFrame")
        self._pt_x = tk.StringVar()
        self._pt_z = tk.StringVar()
        ttk.Label(add, text="X", style="Panel.TLabel").pack(side="left")
        ttk.Entry(add, textvariable=self._pt_x, width=7).pack(side="left", padx=(2, 8))
        ttk.Label(add, text="Z", style="Panel.TLabel").pack(side="left")
        ttk.Entry(add, textvariable=self._pt_z, width=7).pack(side="left", padx=2)
        ttk.Button(add, text="+ Point", command=self._add_point).pack(side="left", padx=(8, 0))
        add.pack(fill="x", pady=(4, 6))

        pt_row = ttk.Frame(self.form, style="Panel.TFrame")
        pt_row.pack(fill="both", expand=True)
        self.pt_list = self._listbox(pt_row, height=7)
        self.pt_list.pack(side="left", fill="both", expand=True)
        pt_sb = ttk.Scrollbar(pt_row, command=self.pt_list.yview)
        pt_sb.pack(side="left", fill="y")
        self.pt_list.config(yscrollcommand=pt_sb.set)
        ttk.Button(self.form, text="Remove selected point",
                   command=self._remove_point).pack(fill="x", pady=(4, 0))

    def _add_point(self):
        try:
            x = core.parse_float(self._pt_x.get(), "X")
            z = core.parse_float(self._pt_z.get(), "Z")
        except ValueError as exc:
            messagebox.showerror("Bad point", str(exc))
            return
        self.points.append((x, z))
        self.pt_list.insert("end", f"X{x:.4f}  Z{z:.4f}")

    def _remove_point(self):
        sel = self.pt_list.curselection()
        if sel:
            i = sel[0]
            self.pt_list.delete(i)
            del self.points[i]

    # ---- contour editor ----------------------------------------------------
    def _form_contour(self, name):
        # G71 / G72 / G73 share one form: their own fields + a profile.
        self.segments = []
        for key, label, default in core.CONTOUR_OPS[name]:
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
        self.seg_list = self._listbox(seg_row, height=6)
        self.seg_list.pack(side="left", fill="both", expand=True)
        seg_sb = ttk.Scrollbar(seg_row, command=self.seg_list.yview)
        seg_sb.pack(side="left", fill="y")
        self.seg_list.config(yscrollcommand=seg_sb.set)
        ttk.Button(self.form, text="Remove selected segment",
                   command=self._remove_segment).pack(fill="x")

    def _add_segment(self):
        try:
            x = core.parse_float(self._seg_x.get(), "X")
            z = core.parse_float(self._seg_z.get(), "Z")
            if self._seg_type.get() == "arc":
                r = core.parse_float(self._seg_r.get(), "R")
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

    # ---- build / preview ---------------------------------------------------
    def _current_op_gcode(self):
        name = self.v_op.get()
        if name == "Raw point moves":
            return core.build_raw_points(self.points, self.field_vars["f"].get())
        v = {k: var.get() for k, var in self.field_vars.items()}
        if name in core.CONTOUR_OPS:
            return core.build_contour(name, v, self.segments)
        return dispatch_simple(name, v)

    def _add_op(self):
        name = self.v_op.get()

        # A requested tool change is computed but not committed yet -- a
        # failed op below must not leave us pretending we changed tools.
        tool_block = ""
        new_tool_state = None
        if self.tool_change_var.get():
            try:
                tool_block, new_tool_state = self._compute_tool_change()
            except (ValueError, OverflowError) as exc:
                messagebox.showerror("Tool change not applied", str(exc))
                return

        try:
            gcode = self._current_op_gcode()
        except (ValueError, OverflowError) as exc:
            messagebox.showerror("Operation not added", str(exc))
            return

        coolant_code = "M08 (FLOOD COOLANT ON)\n" if self.v_coolant.get().startswith("Flood") \
            else "M09 (COOLANT OFF)\n"
        self.op_tool_change.append(tool_block)
        self.op_coolant.append(coolant_code)
        self.op_gcode.append(gcode)
        self.op_labels.append(name)
        if new_tool_state is not None:
            self._apply_tool_state(new_tool_state)
            self._update_tool_summary()
            self.tool_change_var.set(False)   # resets the sub-form for next time
        self._renumber_queue()
        self.queue_list.see("end")
        self._refresh_form()      # reset the form for the next op
        self._refresh_preview()

    def _remove_selected(self):
        sel = self.queue_list.curselection()
        if not sel:
            if self.op_gcode:          # no selection -> fall back to "last"
                sel = (len(self.op_gcode) - 1,)
            else:
                return
        i = sel[0]
        del self.op_tool_change[i]
        del self.op_coolant[i]
        del self.op_gcode[i]
        del self.op_labels[i]
        self._renumber_queue()
        self._refresh_preview()

    def _renumber_queue(self):
        # Rebuild the queue list display ("1. icon Name") from op_labels so the
        # numbering always matches the current operations list after an edit.
        self.queue_list.delete(0, "end")
        for idx, name in enumerate(self.op_labels, start=1):
            icon = OP_ICON.get(name, "•")
            self.queue_list.insert("end", f"{idx}.  {icon}  {name}")

    def _clear_all(self):
        self.op_tool_change = []
        self.op_coolant = []
        self.op_gcode = []
        self.op_labels = []
        self.queue_list.delete(0, "end")
        self._refresh_preview()

    def _assemble_operations(self):
        # Only emit a coolant line where it actually changes from the op
        # before it -- a real post doesn't repeat an unchanged modal command
        # on every single block.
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

    def _build_program(self):
        mode = self.v_spindle.get()
        spindle = core.build_spindle(mode, self.v_sval.get(),
                                     self.v_cap.get() if mode == "G96" else None)
        header = core.generate_header(self.v_prog.get(), self.v_comment.get(),
                                      self.v_wcs.get(), spindle,
                                      int(self.v_tool.get()), int(self.v_offset.get()))
        return header + self._assemble_operations() + core.generate_footer()

    def _build_preview(self):
        right = ttk.LabelFrame(self.op_wrap, text="  OUTPUT  ")
        right.pack(side="right", fill="both", expand=True)

        # Save bar packed FIRST and pinned to the bottom, so the expanding
        # paned window can't squeeze it out of existence on a short window.
        bottom = ttk.Frame(right, style="Panel.TFrame")
        bottom.pack(side="bottom", fill="x", padx=10, pady=(0, 10))
        ttk.Label(bottom, text="Ctrl+S to save", style="Panel.TLabel",
                  foreground=FG_DIM).pack(side="left")
        ttk.Button(bottom, text="\U0001F4BE  Save .nc", style="Accent.TButton",
                  command=self._save).pack(side="right")
        # Live cycle-time estimate, recomputed on every redraw (tracks hand edits).
        self.estimate_label = ttk.Label(bottom, text="", style="Panel.TLabel",
                                        font=FONT_UI_BOLD, foreground=ACCENT_GREEN)
        self.estimate_label.pack(side="right", padx=(0, 14))

        def _ctrl_s(_e=None):
            self._save()
            return "break"
        self.root.bind_all("<Control-s>", _ctrl_s)
        self.root.bind_all("<Control-S>", _ctrl_s)

        # G-code and Backplot sit side by side (not as tabs) so editing the
        # code redraws the plot live, right next to where you're typing.
        paned = ttk.PanedWindow(right, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=10, pady=(10, 4))

        text_pane = ttk.Frame(paned, style="Panel.TFrame")
        ttk.Label(text_pane, text="G-CODE", style="Panel.TLabel", font=FONT_UI_BOLD,
                 foreground=ACCENT).pack(anchor="w", pady=(0, 4))
        text_row = ttk.Frame(text_pane, style="Panel.TFrame")
        text_row.pack(fill="both", expand=True)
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

    def _program_text(self):
        # The backplot and Save both read the text box, so manual edits show up.
        return self.preview.get("1.0", "end-1c")

    def _refresh_preview(self):
        self.preview.delete("1.0", "end")
        try:
            self.preview.insert("1.0", self._build_program())
        except (ValueError, OverflowError) as exc:
            self.preview.insert("1.0", f"(setup incomplete: {exc})")
        self._draw_backplot()
        self._update_estimate()

    # Debounced like the unified GUI: big programs take ~0.5 s to estimate,
    # so wait for a typing pause and skip unchanged text.
    def _cancel_estimate(self):
        job = getattr(self, "_est_job", None)
        if job:
            self.root.after_cancel(job)
        self._est_job = None

    def _schedule_estimate(self):
        if not getattr(self, "_est_close_hooked", False):
            # Cancel a pending estimate on close so it can't fire into a dead window.
            self.root.bind("<Destroy>", lambda e: self._cancel_estimate() if e.widget is self.root else None, add="+")
            self._est_close_hooked = True
        self._cancel_estimate()
        self._est_job = self.root.after(300, self._update_estimate)

    def _update_estimate(self):
        self._cancel_estimate()
        text = self._program_text()
        if text == getattr(self, "_est_text", None):
            return
        self._est_text = text
        self.estimate_label.config(text=core.cycle_time_summary(text))

    def _draw_backplot(self):
        self._schedule_estimate()
        c = self.canvas
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        if w < 10 or h < 10:
            return

        # Stock outline (OD + length): sets the G71 clearance and the view bounds.
        stock = None
        try:
            s_od = core.parse_float(self.v_stock_od.get(), "Stock OD")
            s_len = core.parse_float(self.v_stock_len.get(), "Stock len")
            if s_od > 0 and s_len > 0:
                stock = (s_od / 2.0, s_len)
        except (ValueError, OverflowError):
            stock = None

        try:
            moves = core.parse_toolpath(self._program_text())
        except (ValueError, OverflowError):
            moves = []
        if not moves:
            c.create_text(w / 2, h / 2, fill=FG_DIM, font=FONT_UI,
                          text="No path yet — add an operation to see the toolpath")
            return

        # Scale to the CUTTING geometry (feed/arc) + stock, so the parking rapids
        # to the safe index point don't shrink the part into a corner.
        basis = [m for m in moves if m[0] in ("feed", "arc")] or moves
        xs = [m[1] for m in basis] + [m[3] for m in basis]   # Z values
        ys = [m[2] for m in basis] + [m[4] for m in basis]   # radius values
        if stock:
            xs += [0.05, -stock[1]]
            ys += [stock[0]]
        ys += [-v for v in ys]   # mirrored about the centerline: show the whole part
        zmin, zmax = min(xs), max(xs)
        rmin, rmax = min(ys + [0.0]), max(ys + [0.0])
        pad = 40
        span_z = max(zmax - zmin, 1e-6)
        span_r = max(rmax - rmin, 1e-6)
        scale = min((w - 2 * pad) / span_z, (h - 2 * pad) / span_r)
        # Center along whichever axis has room left over, instead of jamming
        # the part into the bottom-left corner.
        off_x = ((w - 2 * pad) - span_z * scale) / 2.0
        off_y = ((h - 2 * pad) - span_r * scale) / 2.0

        def to_px(z, r):
            # Z grows to the right; radius grows upward (screen y inverted).
            px = pad + off_x + (z - zmin) * scale
            py = h - pad - off_y - (r - rmin) * scale
            return px, py

        # Liang-Barsky clip to the plot rectangle so off-view rapids stop at the
        # border instead of streaking across the whole canvas.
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

        # stock outline (raw bar: Z from face 0 back to -length, full diameter)
        if stock:
            s_r, s_len = stock
            sx0, sy0 = to_px(0.0, -s_r)
            sx1, sy1 = to_px(-s_len, s_r)
            c.create_rectangle(sx0, sy0, sx1, sy1, outline=ACCENT_GREEN, dash=(2, 2), width=1)
            c.create_text(sx1 + 4, sy1 - 6, fill=ACCENT_GREEN, anchor="w",
                         text="STOCK", font=FONT_UI)

        # centerline (r = 0)
        x0, y0 = to_px(zmin, 0.0)
        x1, y1 = to_px(zmax, 0.0)
        c.create_line(x0, y0, x1, y1, fill=BORDER, dash=(4, 3))
        c.create_text(x1 - 6, y0 - 8, fill=FG_DIM, text="CL", anchor="e", font=FONT_UI)

        colors = {"rapid": ACCENT_RED, "feed": ACCENT_GREEN, "arc": ACCENT}

        def blend(color, toward="#12161b", t=0.55):
            a = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
            b = [int(toward[i:i + 2], 16) for i in (1, 3, 5)]
            return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))

        def draw_moves(sign, palette, tag):
            for kind, z0, r0, z1, r1 in moves:
                ax, ay = to_px(z0, sign * r0)
                bx, by = to_px(z1, sign * r1)
                seg = clip(ax, ay, bx, by)
                if seg is None:
                    continue
                if kind == "rapid":
                    c.create_line(*seg, fill=palette[kind], dash=(5, 3), tags=tag)
                else:
                    c.create_line(*seg, fill=palette[kind], width=2, tags=tag)

        # Mirror half first and dimmed, so the real (+radius) path draws on top.
        draw_moves(-1.0, {k: blend(v) for k, v in colors.items()}, "mirror")
        draw_moves(1.0, colors, "path")

        # legend chip in the top-left corner
        c.create_rectangle(6, 6, 150, 70, fill=BG_PANEL, outline=BORDER)
        legend = [("Rapid  G00", colors["rapid"]), ("Feed   G01", colors["feed"]),
                  ("Arc    G02/03", colors["arc"])]
        for i, (label, col) in enumerate(legend):
            ly = 18 + i * 18
            c.create_line(16, ly, 36, ly, fill=col, width=3)
            c.create_text(42, ly, fill=FG, text=label, anchor="w", font=FONT_CODE)

        c.create_text(w - 10, h - 10, fill=FG_DIM, anchor="e", font=FONT_UI,
                      text="Z → right, radius ↕ mirrored  •  VERIFY in a backplotter")

    def _save(self):
        try:
            text = self._program_text()      # save exactly what's shown/edited
            prog = core.validate_program_number(self.v_prog.get())
            # The preview is hand-editable, so validate it's ASCII before
            # touching disk -- otherwise open()+write() can leave a truncated
            # 0-byte .nc file if a non-ASCII character slipped in.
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
            messagebox.showerror("Save failed", str(exc))
            return
        messagebox.showinfo("Saved", f"Saved:\n{path}\n\nVERIFY IN A BACKPLOTTER BEFORE RUNNING.")


if __name__ == "__main__":
    root = tk.Tk()
    LatheGUI(root)
    root.mainloop()
