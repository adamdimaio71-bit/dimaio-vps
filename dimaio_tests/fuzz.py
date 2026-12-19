"""Randomized contract test: every builder returns sane ASCII G-code or raises
ValueError -- never another exception, never a hang, never nan/inf, never a
must-be-positive word (F/Q/K/D/R/I) that prints as zero, and lathe cycles in
Haas one-line form. The simulator/estimators must never raise at all.
Usage: fuzz.py [N]"""
import sys, random, time, re, traceback, math
import _common  # noqa: F401  (path setup + dialog mocks)
import dimaio_haas_vps as mill
import dimaio_lathe_vps as lathe
import dimaio_vps_gui as g

ITER = int(sys.argv[1]) if len(sys.argv) > 1 else 3000
rng = random.Random(1234)
findings = {}


def note(key, detail):
    if key not in findings:
        findings[key] = detail


EDGE = [0, 0.0, -0.0, 1e-12, 1e-6, -1e-6, 1e6, -1e6, 1e12, 1e300, -1e300,
        "nan", "inf", "-inf", "", "abc", None, " 3 ", "1e3", "-2.5", True]


def num():
    r = rng.random()
    if r < 0.15:
        return rng.choice(EDGE)
    if r < 0.55:
        return round(rng.uniform(-3, 3), 4)
    if r < 0.85:
        return round(rng.uniform(0.001, 5), 4)
    return round(rng.uniform(-50, 50), 3)


def pos():
    return num() if rng.random() < 0.3 else round(rng.uniform(0.005, 3), 4)


def pts(n_max=6):
    return [(num(), num()) for _ in range(rng.randint(0, n_max))]


def segs():
    return [rng.choice([("line", num(), num()), ("arc", rng.choice(["G02", "G03", "G01"]), pos(), num(), num()),
                        ("bogus", 1)]) for _ in range(rng.randint(0, 4))]


# ---- near-valid profile cycles: plausible geometry so the success path (and
# the simulator, via the generated programs) actually gets exercised ----
def _shop_segments(x, z, step_x, step_z, n):
    out = []
    for _ in range(n):
        nx, nz = max(x + step_x(), 0.0), z + step_z()
        if rng.random() < 0.35:
            chord = math.hypot(nz - z, (nx - x) / 2.0)
            out.append(("arc", rng.choice(["G02", "G03"]), round(max(chord / 2.0, 0.001) * rng.uniform(1.0, 3.0) + 1e-4, 4),
                        round(nx, 4), round(nz, 4)))
        else:
            out.append(("line", round(nx, 4), round(nz, 4)))
        x, z = nx, nz
    return out


def _small(lo, hi):
    return rng.choice([round(rng.uniform(lo, hi), 4), round(rng.uniform(lo, hi), 4), 0.00001, 0.0001])


def plausible_g71():
    sx, sz = round(rng.uniform(0.1, 1.5), 4), round(rng.uniform(-0.2, 0.0), 4)
    seg = _shop_segments(sx, sz, lambda: rng.uniform(0, 0.5), lambda: -rng.uniform(0.05, 1.0), rng.randint(1, 5))
    mx = max([sx] + [s[-2] for s in seg])
    return (lathe.build_od_contour, (_small(0.005, 0.2), _small(0, 0.02), _small(0, 0.01), _small(0.001, 0.02),
                                     (round(mx + rng.uniform(-0.05, 0.4), 4), round(rng.uniform(-0.05, 0.3), 4)), (sx, sz), seg))


def plausible_g72():
    sz, sx = round(rng.uniform(-1.0, -0.05), 4), round(rng.uniform(0.5, 2.5), 4)
    seg = _shop_segments(sx, sz, lambda: -rng.uniform(0, 0.6), lambda: rng.uniform(0, 0.3), rng.randint(1, 5))
    mx = max([sx] + [s[-2] for s in seg])
    mz = max([sz] + [s[-1] for s in seg])
    return (lathe.build_face_contour, (_small(0.005, 0.2), _small(0, 0.02), _small(0, 0.01), _small(0.001, 0.02),
                                       (round(mx + rng.uniform(-0.05, 0.4), 4), round(mz + rng.uniform(-0.05, 0.3), 4)), (sx, sz), seg))


def plausible_g73():
    sx, sz = round(rng.uniform(0.1, 1.5), 4), round(rng.uniform(-0.2, 0.0), 4)
    seg = _shop_segments(sx, sz, lambda: rng.uniform(-0.2, 0.5), lambda: -rng.uniform(0.05, 1.0), rng.randint(1, 5))
    i, k = round(rng.uniform(0, 0.3), 4), round(rng.uniform(0, 0.2), 4)
    mx = max([sx] + [s[-2] for s in seg])
    mz = max([sz] + [s[-1] for s in seg])
    return (lathe.build_pattern_repeat, (rng.choice([1, 2, 3, 5, 8, rng.randint(1, 100)]), i, k, _small(0, 0.02),
                                         _small(0, 0.01), _small(0.001, 0.02),
                                         (round(mx + 2 * i + rng.uniform(-0.05, 0.4), 4), round(mz + k + rng.uniform(-0.05, 0.3), 4)),
                                         (sx, sz), seg))


def strip(s):
    out, d = [], 0
    for ch in s:
        if ch == "(":
            d += 1
        elif ch == ")":
            d = max(0, d - 1)
        elif d == 0:
            out.append(ch)
    return "".join(out)


def validate_output(name, out, args):
    if not isinstance(out, str):
        note(f"{name}: non-str return", repr(args)[:300])
        return
    try:
        out.encode("ascii")
    except UnicodeEncodeError:
        note(f"{name}: non-ASCII output", repr(args)[:300])
    body = strip(out)
    if re.search(r"(?i)nan|inf", body):
        note(f"{name}: nan/inf in G-code", repr(args)[:300] + "\n" + out[:300])
    if len(out) > 3_000_000:
        note(f"{name}: runaway output {len(out)} chars", repr(args)[:300])
    for line in out.splitlines():
        if len(line) > 160:
            note(f"{name}: absurd line length", repr(args)[:200] + "\n" + line[:200])
            break
    # Values that must be positive on the machine but printed as zero.
    for raw in body.splitlines():
        words = dict(re.findall(r"([A-Z])(-?\d+\.?\d*)", raw))
        must_be_nonzero = ["F"]
        if re.search(r"\bG75\b", raw):
            must_be_nonzero.append("I")
            if "K" in words:
                note(f"{name}: G75 carries a K word (Z shift) -- peck must be I", raw[:160])
        if re.search(r"\bG83\b", raw) or (re.search(r"\bG73\b", raw) and "P" not in words):
            must_be_nonzero.append("Q")          # drill pecks (mill G73 is a peck cycle too)
        if re.search(r"\bG7[12]\b", raw):
            must_be_nonzero.append("D")          # Haas one-line depth of cut
            if "U" in words and "P" not in words:
                note(f"{name}: two-line Fanuc G71/G72 emitted -- Haas wants one line", raw[:160])
        if re.search(r"\bG73\b", raw) and "P" in words:
            if not re.fullmatch(r"\d+", words.get("D", "")) or int(words["D"]) < 1:
                note(f"{name}: G73 D must be a whole pass count >= 1", raw[:160])
            if float(words.get("I", 0)) == 0 and float(words.get("K", 0)) == 0:
                note(f"{name}: G73 with both I and K printing as zero", raw[:160])
        if re.search(r"\bG0?[23]\b", raw):
            must_be_nonzero.append("R")
        if re.search(r"\bG76\b", raw):
            if "X" not in words or "Z" not in words:
                note(f"{name}: G76 not in Haas one-line form (needs X/Z/K/D/F)", raw[:160])
            must_be_nonzero += ["K", "D"]
        for w in must_be_nonzero:
            if w in words and float(words[w]) == 0:
                note(f"{name}: {w} word prints as zero", repr(args)[:200] + "\n" + raw[:160])


def call(name, fn, args):
    t0 = time.perf_counter()
    try:
        out = fn(*args)
    except ValueError:
        out = None
    except Exception as e:
        note(f"{name}: {type(e).__name__} escaped", repr(args)[:300] + "\n" + traceback.format_exc(limit=2)[-400:])
        out = None
    dt = time.perf_counter() - t0
    if dt > 1.0:
        note(f"{name}: slow call {dt:.2f}s", repr(args)[:300])
    if out is not None:
        validate_output(name, out, args)
    return out


valid_programs = []

CASES = {
    "mill.build_drilling": lambda: (mill.build_drilling, (rng.choice(["1", "2", "3", "4", "5", ""]), num(), num(), pos(), num(), pos(), pts())),
    "mill.build_facing": lambda: (mill.build_facing, (num(), num(), pos(), pos(), num(), pos(), rng.choice([num(), 50, 100, 25]), pos())),
    "mill.build_tapping": lambda: (mill.build_tapping, (rng.choice([num(), 500, 1200, 20000]), pos(), num(), num(), pts())),
    "mill.build_circular_pocket": lambda: (mill.build_circular_pocket, (rng.choice(["1", "2", "3"]), num(), num(), num(), num(), pos(), pos(), pos(), pos(), rng.choice([num(), 40, None]))),
    "mill.build_rectangular_pocket": lambda: (mill.build_rectangular_pocket, (rng.choice(["1", "2"]), num(), num(), num(), pos(), pos(), pos(), pos(), pos(), rng.choice([num(), 40, None]))),
    "mill.build_profile": lambda: (mill.build_profile, (num(), num(), pos(), pos(), rng.random() < 0.5, rng.choice(["1", "2", "3", None]), rng.choice([1, 5, 0, 99, None, 2.5, "x"]), num(), num(), pts(), rng.random() < 0.5)),
    "mill.bolt_circle->drilling": lambda: (lambda *a: mill.build_drilling("1", -0.5, 0.1, 0.1, None, 10, mill.bolt_circle_points(*a)),
                                           (num(), num(), pos(), rng.choice([num(), 1, 6, 12, 360, 361, 2.5]), num())),
    "mill.generate_header": lambda: (mill.generate_header, (rng.choice([1, "00042", 0, 123456, "abc", 99999]), rng.choice(["PART", "", "(evil)", "x" * 50, "µm\x00"]), rng.choice(["G54", "g55", "G154 P1", "G99", ""]), rng.choice([num(), 3000, 12000, 12001]), rng.choice([1, 20, 0, 21, 3.5, None]))),
    "mill.change_tool_block": lambda: (mill.change_tool_block, (rng.choice([1, 20, 0, 21, num()]), rng.choice([num(), 3000]))),
    "lathe.build_drilling": lambda: (lathe.build_drilling, (num(), num(), num(), pos(), pos())),
    "lathe.build_raw_points": lambda: (lathe.build_raw_points, (pts(), pos())),
    "lathe.build_od_contour": lambda: (lathe.build_od_contour, (pos(), num(), num(), pos(), (num(), num()), (num(), num()), segs())),
    "lathe.build_face_contour": lambda: (lathe.build_face_contour, (pos(), num(), num(), pos(), (num(), num()), (num(), num()), segs())),
    "lathe.build_pattern_repeat": lambda: (lathe.build_pattern_repeat, (rng.choice([num(), 1, 3, 5, 100, 101, 2.5, 0]), num(), num(),
                                           num(), num(), pos(), (num(), num()), (num(), num()), segs())),
    "lathe.G71 (plausible shafts)": plausible_g71,
    "lathe.G72 (plausible faces)": plausible_g72,
    "lathe.G73 (plausible castings)": plausible_g73,
    "lathe.build_facing": lambda: (lathe.build_facing, (pos(), num(), num(), pos(), num(), pos())),
    "lathe.build_grooving": lambda: (lathe.build_grooving, (num(), pos(), num(), pos(), pos())),
    "lathe.build_threading": lambda: (lathe.build_threading, (num(), pos(), pos(), pos(), rng.choice([num(), 13, 20, 1e6]), num())),
    "lathe.build_parting": lambda: (lathe.build_parting, (num(), pos(), num(), pos())),
    "lathe.generate_header": lambda: (lathe.generate_header, (rng.choice([1, 0, "abc", 99999]), rng.choice(["PART", "", "(x)"]), rng.choice(["G54", "G60"]), "G97 S1000 M03\n", rng.choice([1, 12, 0, 13, None]), rng.choice([0, 1, 12, 13, -1, None]))),
}

t_start = time.perf_counter()
for name, make in CASES.items():
    ok = 0
    for _ in range(ITER):
        fn, args = make()
        out = call(name, fn, args)
        if out is not None:
            ok += 1
            if len(valid_programs) < 400 and rng.random() < 0.2:
                valid_programs.append(out)
    print(f"{name:32s} {ITER} calls, {ok} produced code")

# ---- parsers: random soup + real generated programs + mutations ----
TOKENS = ["G00", "G01", "G02", "G03", "G0", "G1", "G71", "G72", "G73", "G70", "G74", "G75", "G76", "G80",
          "G81", "G83", "G84", "G28", "G50", "G90", "G96", "G97", "G98", "G17", "G18", "X", "Y", "Z", "U", "W",
          "I", "J", "K", "D", "R", "P", "Q", "F", "S", "N100", "N110", "N120", "P100", "Q120", "(", ")",
          "X1e400", "X-0", "R0", "R-1", "I0", "J0", "D0", "K0", "Z.", "X.5", "-", "M30", "%", "\t"]


def soup():
    lines = []
    for _ in range(rng.randint(1, 40)):
        toks = []
        for _ in range(rng.randint(0, 8)):
            t = rng.choice(TOKENS)
            if t in ("X", "Y", "Z", "U", "W", "I", "J", "K", "D", "R", "Q", "F", "S") and rng.random() < 0.8:
                t += str(round(rng.uniform(-20, 20), rng.randint(0, 4)))
            toks.append(t)
        lines.append(" ".join(toks))
    return "\n".join(lines)


def mutate(text):
    lines = text.splitlines()
    for _ in range(rng.randint(1, 6)):
        if not lines:
            break
        i = rng.randrange(len(lines))
        op = rng.random()
        if op < 0.3:
            del lines[i]
        elif op < 0.6:
            lines[i] = lines[i][: rng.randint(0, len(lines[i]))]
        else:
            lines.insert(i, (soup().splitlines() or [""])[0])
    return "\n".join(lines)


PARSERS = {
    "gui.parse_mill_toolpath": lambda t: g.parse_mill_toolpath(t),
    "lathe.parse_toolpath": lambda t: lathe.parse_toolpath(t),
    "mill.estimate_cycle_time": lambda t: (mill.format_duration(mill.estimate_cycle_time(t)["total_sec"]), [])[1],
    "lathe.estimate_cycle_time": lambda t: (lathe.format_duration(lathe.estimate_cycle_time(t)["total_sec"]), [])[1],
}
# These promise to never raise on ANY text, not even ValueError.
STRICT = {"lathe.parse_toolpath", "mill.estimate_cycle_time", "lathe.estimate_cycle_time"}
for name, fn in PARSERS.items():
    for i in range(ITER):
        r = rng.random()
        if r < 0.5:
            text = soup()
        elif valid_programs:
            text = mutate(rng.choice(valid_programs)) if r < 0.85 else rng.choice(valid_programs)
        else:
            text = soup()
        t0 = time.perf_counter()
        try:
            moves = fn(text)
            for m in moves:
                if len(m) != 5 or not all(isinstance(v, float) or isinstance(v, int) for v in m[1:]):
                    note(f"{name}: malformed move tuple", repr(m))
                    break
        except (ValueError, OverflowError) as e:
            if name in STRICT:
                note(f"{name}: {type(e).__name__} escaped (promised never to raise)", text[:400] + "\n" + traceback.format_exc(limit=2)[-400:])
        except Exception as e:
            note(f"{name}: {type(e).__name__} escaped (would crash GUI redraw)", text[:400] + "\n" + traceback.format_exc(limit=2)[-400:])
        dt = time.perf_counter() - t0
        if dt > 1.0:
            note(f"{name}: slow parse {dt:.2f}s", text[:200])
    print(f"{name:32s} {ITER} texts parsed")

print(f"\nTotal time {time.perf_counter() - t_start:.1f}s")
print("=" * 60)
if findings:
    print(f"{len(findings)} DISTINCT FINDINGS:")
    for k, v in findings.items():
        print(f"\n--- {k}\n{v}")
    sys.exit(1)
print("FUZZ CLEAN: no contract violations")
