"""End-to-end scripted runs of both console apps' run_vps() loops."""
import builtins
import contextlib
import io
import os
import shutil
import tempfile
from _common import check, finish
import dimaio_haas_vps as mill
import dimaio_lathe_vps as lathe

TMP = tempfile.mkdtemp(prefix="dimaio_console_test_")
os.chdir(TMP)  # safe_save writes O#####.nc into the working directory


def run(mod, inputs):
    it = iter(inputs)

    def fake_input(prompt=""):
        try:
            return next(it)
        except StopIteration:
            raise AssertionError(f"ran out of scripted input at prompt {prompt!r}")
    orig = builtins.input
    builtins.input = fake_input
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            mod.run_vps()
    finally:
        builtins.input = orig
    rest = list(it)
    assert not rest, f"unused scripted input: {rest}"
    return buf.getvalue()


FACE = ["0", "0", "4.0", "2.0", "-0.05", "1.0", "50", "20"]
LFACE = ["2.0", "0.05", "0.0", "0.02", "0.0", "0.005"]

check("MILL: happy path", lambda: (lambda o: None if "GENERATED G-CODE" in o else (_ for _ in ()).throw(AssertionError(o[-300:])))(
    run(mill, ["1", "PART", "1", "3000", "G54", "2", "y", *FACE, "1", "6", "y", "n"])))
check("MILL: bad initial RPM reprompts", lambda: run(mill, ["2", "P", "1", "99999", "-5", "3000", "G54", "6", "y", "n"]))
check("MILL: bad program number + bad WCS reprompt",
      lambda: run(mill, ["abc", "0", "999999", "3", "P", "1", "3000", "G99", "G54", "6", "y", "n"]))
check("MILL: tool change with bad RPM reprompts",
      lambda: run(mill, ["4", "P", "1", "3000", "G54", "2", "n", "5", "20000", "4500", *FACE, "1", "6", "y", "n"]))


def t_blank_comment():
    out = run(mill, ["5", "", "1", "3000", "G54", "6"])
    assert "Program comment is blank" in out and "Generation stopped" in out
check("MILL: blank comment stops at preflight", t_blank_comment)


def t_mill_all_ops():
    out = run(mill, [
        "6", "ALLOPS", "1", "3000", "G54",
        "1", "y", "1", "-0.5", "0.1", "0.1", "10", "0.5", "0.5", "done", "1",
        "3", "y", "3000", "20", "-0.5", "0.1", "0.3", "0.3", "done", "1",
        "4", "y", "1", "0", "0", "0.0", "-0.5", "0.1", "1.0", "0.25", "10", "1",
        "5", "y", "1", "0", "0", "-0.5", "2.0", "1.0", "0.25", "10", "1",
        "8", "y", "0.0", "-0.5", "0.1", "10", "n", "0", "0", "0", "0", "1", "0", "1", "1", "done", "n", "1",
        "6", "y", "y"])
    assert "Saved:" in out
    saved = open(os.path.join(TMP, "O00006.nc"), "rb").read().decode("ascii")
    assert "G94" in saved, "mill program must set G94 (feed per minute)"
check("MILL: every op in one run + real ASCII save", t_mill_all_ops)

check("LATHE: happy path (G97)", lambda: run(lathe, ["1", "PART", "1", "1", "G54", "2", "1200", "4", *LFACE, "1", "6", "y", "n"]))
check("LATHE: G96 CSS path", lambda: run(lathe, ["2", "P", "1", "1", "G54", "1", "150", "4000", "4", *LFACE, "1", "6", "y", "n"]))
check("LATHE: bad spindle choice/RPM reprompt",
      lambda: run(lathe, ["3", "P", "1", "1", "G54", "9", "2", "-5", "99999", "2", "1200", "4", *LFACE, "1", "6", "y", "n"]))


def t_lathe_blank():
    out = run(lathe, ["9", "", "1", "1", "G54", "2", "1200", "6"])
    assert "Program comment is blank" in out and "Generation stopped" in out
check("LATHE: blank comment stops at preflight", t_lathe_blank)


def t_lathe_all_ops():
    out = run(lathe, [
        "4", "ALLOPS", "1", "1", "G54", "2", "1200",
        "1", "0.1", "0.005", "0.005", "0.008", "2.1", "0.1", "2.0", "0.0",
        "l", "1.0", "-1.0", "l", "1.0", "-2.0", "done", "1",
        "9", "0.1", "0.005", "0.005", "0.008", "2.1", "0.1", "-0.3", "1.0",
        "l", "1.0", "0.0", "l", "0.0", "0.0", "done", "1",
        "10", "3", "0.1", "0.05", "0.005", "0.005", "0.008", "2.5", "0.2", "1.0", "0.0",
        "l", "1.0", "-1.0", "l", "2.0", "-1.0", "done", "1",
        "2", "0.005", "1.0", "-0.5", "done", "1",
        "3", "0", "-1.0", "0.1", "0.1", "0.005", "1",
        "4", *LFACE, "1",
        "5", "-1.0", "2.0", "1.0", "0.02", "0.002", "1",
        "7", "-1.0", "0.5", "0.02", "0.005", "13", "0.1", "1",
        "8", "-2.0", "1.0", "0.0", "0.002", "1",
        "6", "y", "y"])
    assert "Saved:" in out
    saved = open(os.path.join(TMP, "O00004.nc"), "rb").read().decode("ascii")
    for cycle in ("G99 (FEED PER REV)", "G71 P100", "G72 P100", "G73 P100", "G70 P100", "G75 X", "G76 X"):
        assert cycle in saved, f"saved program is missing a Haas one-line {cycle!r}"
    assert "G71 U" not in saved and "G76 P0" not in saved, "Fanuc two-line cycles leaked into the program"
check("LATHE: every op (G71/G72/G73/G75/G76/G83...) in one run + real ASCII save", t_lathe_all_ops)

os.chdir(os.path.dirname(TMP))
shutil.rmtree(TMP, ignore_errors=True)
finish("test_console")
