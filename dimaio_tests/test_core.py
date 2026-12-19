"""Pure builder/validator tests for both cores -- no GUI, no console."""
import time
from _common import check, expect_valueerror, finish
import dimaio_haas_vps as mill
import dimaio_lathe_vps as lathe


def fast_reject(fn, *a, limit=1.0):
    t0 = time.perf_counter()
    expect_valueerror(fn, *a)
    dt = time.perf_counter() - t0
    assert dt < limit, f"took {dt:.2f}s to reject"


# ---- runaway pass counts must reject instantly ----
check("mill circular pocket: tiny stepdown rejected fast",
      lambda: fast_reject(mill.build_circular_pocket, "1", 0, 0, 0.0, -1.0, 1e-9, 2.0, 0.5, 10.0))
check("mill circular pocket: tiny radial stepover rejected fast",
      lambda: fast_reject(mill.build_circular_pocket, "2", 0, 0, 0.0, -1.0, 0.3, 50.0, 0.25, 10.0, 0.001))
check("mill facing: tiny cutter rejected fast",
      lambda: fast_reject(mill.build_facing, 0, 0, 10.0, 10.0, -0.1, 1e-6, 100, 10.0))
check("mill rect pocket: tiny stepdown rejected fast",
      lambda: fast_reject(mill.build_rectangular_pocket, "2", 0, 0, -1.0, 2.0, 2.0, 0.25, 10.0, 1e-9, 50))
check("mill profile: tiny stepdown rejected fast",
      lambda: fast_reject(mill.build_profile, 0, -1.0, 1e-9, 10.0, False, None, None, 0, 0, [(0, 0), (1, 1)], True))
check("lathe facing: tiny stepdown rejected fast",
      lambda: fast_reject(lathe.build_facing, 2.0, 0.05, 0.0, "1e-9", 0.0, 0.005))

# each count under its own limit, but the product a 29 MB program (found by 10k fuzz)
check("mill circular pocket: depth x rings product rejected fast",
      lambda: fast_reject(mill.build_circular_pocket, "2", -2.4487, 2.4374, 4.8155, -42.296, 0.2192, 2.966, 0.0374, 1.8541, 2.8676))
check("mill rect pocket: depth x rows product rejected fast",
      lambda: fast_reject(mill.build_rectangular_pocket, "2", 0, 0, -40.0, 20.0, 20.0, 0.25, 10.0, 0.02, 4))
check("mill profile: depth x points product rejected fast",
      lambda: fast_reject(mill.build_profile, 0, -40.0, 0.02, 10.0, False, None, None, 0, 0, [(i, i % 2) for i in range(20)], False))
check("mill circular pocket: realistic clearing pocket still builds",
      lambda: mill.build_circular_pocket("2", 0, 0, 0, -1.0, 0.05, 3.0, 0.25, 20, 40))

# ---- validators raise ValueError, never TypeError/OverflowError ----
for bad in (None, float("inf"), 3.7):
    check(f"mill validate_tool({bad!r}) -> ValueError", lambda b=bad: expect_valueerror(mill.validate_tool, b))
    check(f"lathe validate_tool({bad!r}) -> ValueError", lambda b=bad: expect_valueerror(lathe.validate_tool, b))
    check(f"lathe validate_offset({bad!r}) -> ValueError", lambda b=bad: expect_valueerror(lathe.validate_offset, b))
check("mill validate_tool(5) still 5", lambda: (lambda v: None if v == 5 else (_ for _ in ()).throw(AssertionError(v)))(mill.validate_tool(5)))
check("lathe format_tool(1,1) == T0101", lambda: None if lathe.format_tool(1, 1) == "T0101" else (_ for _ in ()).throw(AssertionError()))
check("mill profile with comp but no D -> ValueError",
      lambda: expect_valueerror(mill.build_profile, 0, -1, 0.3, 10, True, "1", None, 0, 0, [(0, 0), (1, 1)], False))

# ---- lathe geometry/sanity guards ----
check("lathe od_contour: impossible arc rejected",
      lambda: expect_valueerror(lathe.build_od_contour, 0.1, 0, 0, 1.0, (3.1, 0.1), (3.0, 0.0), [("arc", "G02", 0.2828, 1.0, -2.0)]))
check("lathe od_contour: valid arc accepted",
      lambda: lathe.build_od_contour(0.1, 0, 0, 1.0, (2.0, 0.1), (2.0, 0.0), [("arc", "G02", 2.0, 1.0, -1.0)]))
check("lathe od_contour: outward (inverted) profile rejected",
      lambda: expect_valueerror(lathe.build_od_contour, 0.1, 0, 0, 1.0, (1.0, 0.1), (1.0, 0.0), [("line", 3.0, -1.0)]))
check("lathe od_contour: profile in front of the approach Z rejected",
      lambda: expect_valueerror(lathe.build_od_contour, 0.1, 0, 0, 0.01, (2.1, 0.1), (1.0, 0.5), [("line", 1.0, -1.0)]))
check("lathe od_contour: absurd G71 pass count rejected",
      lambda: expect_valueerror(lathe.build_od_contour, 0.0001, 0, 0, 0.01, (2.1, 0.1), (0.0, 0.0), [("line", 0.0, -1.0)]))


# ---- Haas one-line canned-cycle formats (G71 / G72 / G73 / G76) ----
import re as _re  # noqa: E402

def _words(line):
    return dict(_re.findall(r"([A-Z])(-?\d+\.?\d*)", line.split("(")[0]))


def _lines(code, prefix):
    return [l for l in code.splitlines() if l.startswith(prefix)]


def _check_pq(code, cycle):
    cyc = _lines(code, cycle)
    assert len(cyc) == 1, f"expected ONE {cycle} line (Haas one-line form), got {cyc}"
    w = _words(cyc[0])
    nums = [int(_words(l)["N"]) for l in code.splitlines() if l.startswith("N")]
    assert int(w["P"]) == nums[0] and int(w["Q"]) == nums[-1], f"P/Q don't match the N blocks: {cyc[0]}"
    g70 = _lines(code, "G70")
    assert g70 and _words(g70[0])["P"] == w["P"] and _words(g70[0])["Q"] == w["Q"], "G70 must finish the same P..Q"
    return w


def t_g71_format():
    code = lathe.build_od_contour(0.05, 0.01, 0.005, 0.008, (2.1, 0.1), (1.0, 0.0), [("line", 1.0, -1.0), ("line", 2.0, -1.5)])
    w = _check_pq(code, "G71")
    assert w["D"] == "0.0500" and w["U"] == "0.0100" and w["W"] == "0.0050" and w["F"] == "0.0080", w
    assert "R" not in w, "Haas G71 retract is Setting 73 -- no R word"
    first = _lines(code, "N100")[0]
    assert "X" in _words(first) and "Z" not in _words(first), f"G71 Type I P block must be X-only: {first}"
check("lathe G71: Haas one-line P/Q/U/W/D/F, X-only P block, G70 same P..Q", t_g71_format)


def t_g72_format():
    code = lathe.build_face_contour(0.05, 0.01, 0.005, 0.008, (2.1, 0.1), (1.0, -0.3), [("line", 1.0, 0.0), ("line", 0.0, 0.0)])
    w = _check_pq(code, "G72")
    assert w["D"] == "0.0500" and w["F"] == "0.0080", w
    first = _lines(code, "N100")[0]
    assert "Z" in _words(first) and "X" not in _words(first), f"G72 Type I P block must be Z-only: {first}"
check("lathe G72: Haas one-line face roughing, Z-only P block, G70 same P..Q", t_g72_format)


def t_g73_format():
    code = lathe.build_pattern_repeat(4, 0.1, 0.05, 0.01, 0.005, 0.008, (2.5, 0.2), (1.0, 0.0),
                                      [("line", 1.0, -1.0), ("line", 2.0, -1.0)])
    w = _check_pq(code, "G73")
    assert w["D"] == "4" and w["I"] == "0.1000" and w["K"] == "0.0500", w
check("lathe G73: Haas one-line P/Q/I/K/U/W/D(passes)/F, G70 same P..Q", t_g73_format)


def t_g76_format():
    code = lathe.build_threading(-1.0, 0.5, 0.02, 0.005, 13, 0.1)
    g76 = _lines(code, "G76")
    assert len(g76) == 1, f"Haas G76 is ONE line: {g76}"
    w = _words(g76[0])
    assert w["X"] == "0.4600" and w["Z"] == "-1.0000" and w["K"] == "0.0200" and w["D"] == "0.0050", w
    assert w["F"] == "0.0769" and w["A"] == "60" and "P" not in w and "Q" not in w, w
check("lathe G76: Haas one-line X(minor)/Z/K/D/F/A60, no Fanuc P/Q", t_g76_format)

check("lathe G72: profile in front of the approach plane rejected",
      lambda: expect_valueerror(lathe.build_face_contour, 0.05, 0, 0, 0.008, (2.1, 0.1), (1.0, -0.3), [("line", 1.0, 0.3)]))
check("lathe G72: profile outside the approach diameter rejected",
      lambda: expect_valueerror(lathe.build_face_contour, 0.05, 0, 0, 0.008, (2.1, 0.1), (3.0, -0.3), [("line", 1.0, 0.0)]))
check("lathe G72: absurd pass count rejected",
      lambda: expect_valueerror(lathe.build_face_contour, 0.0001, 0, 0, 0.008, (2.1, 0.1), (1.0, -0.5), [("line", 0.0, 0.0)]))
for bad in (0, 2.5, 101, "abc", None, float("inf")):
    check(f"lathe G73: pass count {bad!r} rejected", lambda b=bad: expect_valueerror(
        lathe.build_pattern_repeat, b, 0.1, 0.0, 0, 0, 0.008, (2.5, 0.1), (1.0, 0.0), [("line", 1.0, -1.0)]))
check("lathe G73: I and K both zero rejected",
      lambda: expect_valueerror(lathe.build_pattern_repeat, 3, 0, 0, 0, 0, 0.008, (2.5, 0.1), (1.0, 0.0), [("line", 1.0, -1.0)]))
check("lathe G73: first pass (profile + 2I) outside the approach rejected",
      lambda: expect_valueerror(lathe.build_pattern_repeat, 3, 0.3, 0, 0, 0, 0.008, (2.5, 0.1), (1.0, 0.0), [("line", 2.0, -1.0)]))
check("lathe G73: first pass (profile + K) in front of the approach rejected",
      lambda: expect_valueerror(lathe.build_pattern_repeat, 3, 0.1, 0.2, 0, 0, 0.008, (2.5, 0.1), (1.0, 0.0), [("line", 1.0, -1.0)]))
check("lathe G76: absurd pass count ((K/D)^2 = 6400) rejected",
      lambda: expect_valueerror(lathe.build_threading, -1.0, 0.75, 0.04, 0.0005, 13, 0.1))
check("lathe build_contour: dispatches all three cycles by name", lambda: [
    lathe.build_contour(n, {**{k: d for k, _, d in lathe.CONTOUR_OPS[n]}, "approach_x": "2.5", "start_x": "1.0",
                            "start_z": "-0.3" if "G72" in n else "0.0"}, [("line", 1.0, -1.0) if "G72" not in n else ("line", 0.0, 0.0)])
    for n in lathe.CONTOUR_OPS])
check("lathe threading: first pass > depth rejected",
      lambda: expect_valueerror(lathe.build_threading, -1.0, 0.5, 0.01, 0.05, 13, 0.1))
check("lathe threading: negative minor diameter rejected",
      lambda: expect_valueerror(lathe.build_threading, -1.0, 0.5, 0.4, 0.005, 13, 0.1))
check("lathe threading: pitch rounding to zero rejected",
      lambda: expect_valueerror(lathe.build_threading, -1.0, 1.0, 0.02, 0.01, 99999, 0.1))
check("lathe drilling: Z above R plane rejected",
      lambda: expect_valueerror(lathe.build_drilling, 0.0, 0.5, 0.1, 0.1, 0.005))
check("lathe drilling: normal case accepted",
      lambda: lathe.build_drilling(0.0, -1.0, 0.1, 0.1, 0.005))

# ---- hardening from the fuzz pass: magnitude cap + print-as-zero ----
check("mill: absurd coordinate (1e12) rejected",
      lambda: expect_valueerror(mill.build_drilling, "1", -0.5, 0.1, 0.1, None, 10, [(1e12, 0)]))
check("lathe: absurd coordinate (1e300) rejected",
      lambda: expect_valueerror(lathe.build_raw_points, [(1e300, 0)], 0.005))
check("mill: 12000 RPM still accepted under the cap",
      lambda: mill.build_tapping(12000, 20, -0.5, 0.1, [(0, 0)]))
check("mill: feed whose half-feed plunge prints F0.00 rejected",
      lambda: expect_valueerror(mill.build_facing, 0, 0, 4, 2, -0.05, 1, 50, 0.008))
check("mill: feed 0.01 accepted (half feed still prints F0.01)",
      lambda: mill.build_facing(0, 0, 4, 2, -0.05, 1, 50, 0.01))
check("mill: peck that prints as Q0.0000 rejected",
      lambda: expect_valueerror(mill.build_drilling, "1", -0.5, 0.1, 0.00001, None, 10, [(0, 0)]))
check("mill: tapping feed rounding to zero rejected",
      lambda: expect_valueerror(mill.build_tapping, 1, 99999, -0.5, 0.1, [(0, 0)]))
check("lathe: G71 depth of cut printing as D0.0000 rejected",
      lambda: expect_valueerror(lathe.build_od_contour, 0.00001, 0, 0, 0.008, (2.1, 0.1), (2.0, 0.0), [("line", 1.0, -1.0)]))
def t_g75_uses_i():
    line = [l for l in lathe.build_grooving(-1.0, 2.0, 1.0, 0.02, 0.002).splitlines() if l.startswith("G75")][0]
    words = dict(__import__("re").findall(r"([A-Z])(-?\d+\.?\d*)", line.split("(")[0]))
    assert words.get("I") == "0.0200", f"peck must be in I: {line}"
    assert "K" not in words, f"K is the Z shift on Haas G75, must not carry the peck: {line}"
    assert words.get("X") == "1.0000" and words.get("F") == "0.0020", line
check("lathe G75: peck emitted as I (radius), no K word", t_g75_uses_i)
check("lathe: groove peck printing as I0.0000 rejected",
      lambda: expect_valueerror(lathe.build_grooving, -1.0, 2.0, 1.0, 0.00001, 0.002))
check("lathe: feed printing as F0.0000 rejected",
      lambda: expect_valueerror(lathe.build_parting, -2.0, 1.0, 0.0, 0.00001))
check("lathe: thread first pass printing as D0.0000 rejected",
      lambda: expect_valueerror(lathe.build_threading, -1.0, 0.5, 0.02, 0.00001, 13, 0.1))

# ---- programs set their own feed mode instead of trusting the control ----
def t_feed_modes():
    mh = mill.generate_header(1, "T", "G54", 3000, 1).splitlines()
    safety = next(l for l in mh if "SAFETY" in l)
    assert " G94 " in f" {safety} ", f"mill safety line must set G94 (feed per minute): {safety}"
    lh = lathe.generate_header(1, "T", "G54", "G97 S1000 M03\n", 1, 1).splitlines()
    assert any(l.split("(")[0].split() == ["G99"] for l in lh), f"lathe header must set G99 (feed per rev): {lh}"
check("headers set their own feed mode: mill G94, lathe G99", t_feed_modes)

# ---- every op still builds with normal shop values ----
check("mill: every op builds with normal values", lambda: [
    mill.build_drilling("1", -0.5, 0.1, 0.1, None, 5, [(1, 1), (2, 1)]),
    mill.build_drilling("4", -0.5, 0.1, None, 1.0, 5, [(1, 1)]),
    mill.build_facing(0, 0, 4, 2, -0.05, 1, 50, 20),
    mill.build_tapping(600, 20, -0.6, 0.1, [(0.5, 0.5)]),
    mill.build_circular_pocket("1", 0, 0, 0, -0.5, 0.1, 1, 0.25, 10),
    mill.build_circular_pocket("2", 0, 0, 0, -0.5, 0.1, 1, 0.25, 10, 50),
    mill.build_rectangular_pocket("1", 0, 0, -0.3, 2, 1, 0.25, 10),
    mill.build_rectangular_pocket("2", 0, 0, -0.3, 2, 1, 0.25, 10, 0.1, 50),
    mill.build_profile(0, -0.5, 0.1, 10, True, "1", 1, -0.5, -0.5, [(0, 0), (1, 0), (1, 1)], True),
])
check("lathe: every op builds with normal values", lambda: [
    lathe.build_drilling(0, -1.0, 0.1, 0.1, 0.005),
    lathe.build_raw_points([(1.0, -0.5)], 0.005),
    lathe.build_od_contour(0.1, 0.005, 0.005, 0.008, (2.1, 0.1), (2.0, 0.0), [("line", 1.0, -1.0), ("line", 1.0, -2.0)]),
    lathe.build_face_contour(0.05, 0.005, 0.005, 0.008, (2.1, 0.1), (1.0, -0.3), [("line", 1.0, 0.0), ("line", 0.0, 0.0)]),
    lathe.build_pattern_repeat(3, 0.1, 0.05, 0.005, 0.005, 0.008, (2.5, 0.2), (1.0, 0.0), [("line", 1.0, -1.0), ("line", 2.0, -1.0)]),
    lathe.build_facing(2.0, 0.05, 0.0, 0.02, 0.0, 0.005),
    lathe.build_grooving(-1.0, 2.0, 1.0, 0.02, 0.002),
    lathe.build_threading(-1.0, 0.5, 0.02, 0.005, 13, 0.1),
    lathe.build_parting(-2.0, 1.0, 0.0, 0.002),
])

finish("test_core")
