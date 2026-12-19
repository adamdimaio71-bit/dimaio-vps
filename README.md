# Dimaio VPS: G-code generators for a Haas mill and lathe

Python tools that write G-code for a 3-axis Haas mill (VF-2) and a 2-axis Haas
lathe from a few numbers per operation. Each machine has a console app, and a
Tkinter GUI covers both with an editable G-code preview, a live backplot and a
cycle-time estimate.

> **This writes G-code. It doesn't know your setup.** Verify every program in a
> backplotter and with a dry run on the actual machine before cutting. Confirm
> work offsets, tool and length offsets, fixtures, stock and safe heights.

![Lathe tab: G72 face roughing in the G-code, the part mirrored about the centerline in the backplot, and the live cycle-time estimate](docs/gui-lathe.png)

## Requirements

- Python 3.8 or newer. Standard library only.
- Tkinter for the GUIs. It ships with the python.org installers for Windows and
  macOS; on Debian/Ubuntu run `sudo apt install python3-tk`.
- Tested on Windows 11 with Python 3.13. macOS and Linux should work (the
  Linux mouse wheel is handled), but haven't been run on a real machine yet;
  the GUI fonts fall back to the system defaults there.

## Run it

| What | Command |
|---|---|
| Mill + lathe GUI | `python dimaio_vps_gui.py` |
| Lathe-only GUI | `python dimaio_lathe_gui.py` |
| Mill console | `python dimaio_haas_vps.py` |
| Lathe console | `python dimaio_lathe_vps.py` |

On macOS and Linux use `python3`. Keep the four `.py` files in the same folder;
the GUIs import the two console modules. The console apps save programs as
`O#####.nc` in the current folder.

## Quick start (GUI)

1. Run `python dimaio_vps_gui.py` and pick the **MILL** or **LATHE** tab.
2. Fill in **Program Setup**: program number, comment, tool, work offset and
   spindle. On **Stock & Origin**, enter the stock size and where part zero sits;
   that only affects the backplot.
3. Under **Operation**, choose an operation, fill in its fields and click
   **Add operation**. Repeat. Each one lands in the **Program Queue**, and the
   G-code, backplot and cycle-time estimate update as you go.
4. Hand-edit the G-code box if you need to; the backplot redraws as you type.
5. **Save .nc** (or Ctrl+S), then verify in a backplotter and dry-run it.

![Mill tab: facing, a cleared circular pocket and an 8-hole bolt circle](docs/gui-mill.png)

## Example output

An OD roughing cycle from the lathe, Haas one-line format:

```
(--- OD CONTOUR: G71 ROUGHING + G70 FINISH ---)
G18
G00 X2.1000 Z0.1000 (APPROACH; VERIFY CLEARANCE)
G71 P100 Q130 U0.0100 W0.0050 D0.0500 F0.0080 (D=DEPTH OF CUT/PASS, RADIUS; RETRACT = SETTING 73)
N100 G00 X1.0000 (X-ONLY START BLOCK)
N110 G01 Z0.0000
N120 G01 X1.0000 Z-1.0000
N130 G01 X2.0000 Z-1.5000
G70 P100 Q130 (FINISH PASS)
G00 X2.0 Z2.0 (RETRACT; VERIFY CLEARANCE)
```

## What it does

### Mill (3-axis, inch)

- Drilling: G81, G82 with dwell, G83 peck, G73 chip-break
- Rigid tapping: G84, with the feed computed from RPM / TPI
- Bolt-hole circles for drilling and tapping (center, diameter, count, start angle)
- Facing: multi-pass zigzag with edge overrun
- Circular pocket: single contour or concentric clearing, multi-depth
- Rectangular pocket: ramped perimeter or raster clearing with a finish lap
- Profile / contour: multi-depth, optional G41/G42 cutter comp with a lead-in point
- Per-operation tool/RPM change and coolant, and pre-flight checks before generating

### Lathe (2-axis, inch, X is a diameter)

Canned cycles use Haas one-line formats:

- **G71** OD roughing and **G72** face roughing, each followed by a **G70** finish
  pass; profiles are lines and R arcs
- **G73** pattern repeat for castings and forgings (I/K stock, D passes) plus G70
- **G75** grooving with I pecks, **G76** threading (K height, D first pass, A60),
  **G83** centerline peck drilling
- Facing, parting/cutoff and raw point moves
- G96 constant surface speed with a G50 clamp, or G97 direct RPM
- Per-operation tool/offset/spindle change (GUI) and pre-flight checks

### GUI

- Mill and lathe tabs with the operation form, program queue, G-code and backplot
- The G-code box is editable and the backplot redraws as you type
- The lathe backplot is mirrored about the centerline so you see the whole part
- Stock outline and a selectable part zero (origin) on the backplot
- Live cycle-time estimate (see below)
- Ctrl+S saves; non-ASCII text and write errors are caught before a bad file lands on disk

## Check these against your machine

These are assumptions. Every block that depends on a machine setting also
carries a `VERIFY` comment in the G-code.

| | Assumed | Where to change it |
|---|---|---|
| Mill | VF-2, 1-12000 RPM, tools 1-20, inch | `validate_rpm`, `MAX_TOOL` in `dimaio_haas_vps.py` |
| Lathe | 1-4000 RPM, tools and offsets 1-12, inch | `MAX_RPM`, `MAX_TOOL`, `MAX_OFFSET` in `dimaio_lathe_vps.py` |
| Feed mode | mill G94 (in/min) and lathe G99 (in/rev), set in each program's header | `generate_header` in each core |
| G71 / G72 | retract between passes = Setting 73; a missing D falls back to Setting 72 | machine settings |
| G71 / G72 | Type I profiles: no undercuts (use G73 for those) | your profile |
| G76 | single-edge constant-amount infeed (P1), 60-degree flank infeed (A60) | `build_threading` |
| G82 dwell | P in seconds (Haas can be set to milliseconds) | your control |
| Work offsets | G54-G59, G154 P1-P3 | `WCS_OPTIONS` |

## Cycle-time estimate

Shown in each console's pre-flight and live in the GUI.

- **Mill:** feeds in in/min, rapids at 1000 in/min per axis, 4.2 s tool changes,
  canned cycles returning to the initial Z between holes (G98).
- **Lathe:** per-rev feeds timed at each diameter's RPM (G96 tracked up to the
  G50 clamp), 1000 in/min rapids, 1 s turret index, and every canned cycle
  expanded into the passes the control makes. The lathe backplot and estimate
  run on the same simulator, so they always agree.

Acceleration isn't modeled, so programs with lots of short moves run longer
than the estimate. Check one against a real run before relying on it. The rates
are constants at the top of each module (`RAPID_IPM`, `TOOL_CHANGE_SEC`,
`LATHE_RAPID_IPM`, `INDEX_SEC`).

## Input checks

Bad input gets a clear error instead of bad G-code: negative or absurd values,
values that would print as zero (`F0.00`, `D0.0000`), step sizes that would
generate thousands of passes, arcs that can't exist, and profiles that cut
outside their approach point.

## Tests

```
python dimaio_tests/run_all.py
```

Takes under a minute: builder checks (including hand-calculated cycle times),
scripted console sessions, GUI checks (windows open and close on their own) and
a randomized fuzz pass. Run it before every release.

## Files

| File | |
|---|---|
| `dimaio_haas_vps.py` | Mill: builders, cycle-time estimate, console app |
| `dimaio_lathe_vps.py` | Lathe: builders, toolpath simulator (backplot and estimate), console app |
| `dimaio_vps_gui.py` | Mill + lathe GUI |
| `dimaio_lathe_gui.py` | Lathe-only GUI |
| `dimaio_tests/` | Test suite |
| `docs/` | Screenshots for this README |

## License

MIT: free to use, change and share, including commercially, as long as the
copyright notice stays with it. No warranty. See [`LICENSE`](LICENSE).
