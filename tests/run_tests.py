# Runs every ce*_test.py in this folder, each in its own process, and prints a one-line result per test.
# All tests use an in-memory fake FTP server: no network, no window shown, nothing on the live site touched.
# Run with ConEditor's venv:  .venv\Scripts\python.exe tests\run_tests.py
import glob, os, re, subprocess, sys

here=os.path.dirname(os.path.abspath(__file__))
def Order(p: str) -> tuple:       # ceNN_test.py by number, then any others (e.g. ce_rmb_test.py) by name
    m=re.match(r"ce(\d+)_", os.path.basename(p))
    return (0, int(m.group(1)), "") if m else (1, 0, os.path.basename(p))
tests=sorted(glob.glob(os.path.join(here, "ce*_test.py")), key=Order)
failed=[]
for t in tests:
    r=subprocess.run([sys.executable, t], cwd=here, capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines=r.stdout.strip().splitlines()
    last=lines[-1] if lines else "(no output)"
    ok=r.returncode == 0 and last.startswith("ALL PASS")
    if not ok:
        failed.append(os.path.basename(t))
    print(f"{os.path.basename(t):16} {last}")
    if not ok:
        print("\n".join(l for l in lines if l.startswith("FAIL")))
        if r.stderr.strip():
            print(r.stderr.strip())

print(f"\n{len(tests)-len(failed)} of {len(tests)} test files pass" + (f"; FAILED: {', '.join(failed)}" if failed else ""))
sys.exit(1 if failed else 0)
