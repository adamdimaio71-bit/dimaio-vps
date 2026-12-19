"""Shared test plumbing. Import this FIRST in every test file."""
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

# Real modal dialogs block forever in an unattended run, so replace them
# before any GUI module is imported. Tests read `shown` to see what popped up.
from tkinter import messagebox  # noqa: E402

shown = []
messagebox.showerror = lambda title, msg, **k: shown.append(("error", title, msg))
messagebox.showinfo = lambda title, msg, **k: shown.append(("info", title, msg))
messagebox.showwarning = lambda title, msg, **k: shown.append(("warning", title, msg))
messagebox.askyesno = lambda *a, **k: True

errors = []


def check(label, fn):
    try:
        fn()
        print(f"[PASS] {label}")
    except Exception as e:
        errors.append(f"{label}: {type(e).__name__}: {e}")
        print(f"[FAIL] {label}: {type(e).__name__}: {e}")
        if os.environ.get("DIMAIO_TEST_TRACE"):
            traceback.print_exc()


def expect_valueerror(fn, *a, **kw):
    try:
        fn(*a, **kw)
    except ValueError as e:
        return str(e)
    except Exception as e:
        raise AssertionError(f"expected ValueError, got {type(e).__name__}: {e}")
    raise AssertionError("expected ValueError, nothing raised")


def find(widget, pred, acc=None):
    acc = [] if acc is None else acc
    if pred(widget):
        acc.append(widget)
    for w in widget.winfo_children():
        find(w, pred, acc)
    return acc


def finish(name):
    print("\n" + "=" * 60)
    if errors:
        print(f"{name}: {len(errors)} FAILURE(S)")
        for e in errors:
            print(" -", e)
        sys.exit(1)
    print(f"{name}: ALL PASSED")
