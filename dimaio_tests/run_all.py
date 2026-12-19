"""Run the whole Dimaio VPS test suite:  python dimaio_tests\\run_all.py"""
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SUITES = [
    ("core builders", ["test_core.py"]),
    ("console flows", ["test_console.py"]),
    ("GUI", ["test_gui.py"]),
    ("Linux wheel", ["test_linux_wheel.py"]),
    ("new features", ["test_features.py"]),
    ("fuzz (3000/fn)", ["fuzz.py", "3000"]),
]

failed = []
t_all = time.perf_counter()
for name, args in SUITES:
    t0 = time.perf_counter()
    proc = subprocess.run([sys.executable, *args], cwd=HERE, capture_output=True, text=True, timeout=900)
    dt = time.perf_counter() - t0
    ok = proc.returncode == 0
    print(f"{'PASS' if ok else 'FAIL'}  {name:16s} {dt:6.1f}s")
    if not ok:
        failed.append(name)
        print(proc.stdout[-4000:])
        print(proc.stderr[-2000:])

print("-" * 40)
print(f"{len(SUITES) - len(failed)}/{len(SUITES)} suites passed in {time.perf_counter() - t_all:.1f}s")
sys.exit(1 if failed else 0)
