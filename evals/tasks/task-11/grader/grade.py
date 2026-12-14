"""Run hidden behavioural tests against the delivered module.

Exit 0 pass, 1 fail, 3 grader error. Collection and import errors in the
delivered code count as failures.
"""
import os
import subprocess
import sys
from pathlib import Path

TARGET = 'timeutil/durations.py'
work = Path(sys.argv[1]).resolve()
grader = Path(__file__).resolve().parent
if not (work / TARGET).is_file():
    print("FAIL: target file not delivered:", TARGET)
    sys.exit(1)
env = {**os.environ, "PYTHONPATH": str(work), "PYTHONDONTWRITEBYTECODE": "1"}
proc = subprocess.run(
    [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--noconftest",
     "-c", os.devnull, "--rootdir", str(grader), str(grader / "hidden_test.py")],
    cwd=work, env=env, capture_output=True, text=True, timeout=300,
)
print(proc.stdout[-4000:], proc.stderr[-2000:])
sys.exit({0: 0, 1: 1, 2: 1}.get(proc.returncode, 3))
