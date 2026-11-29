"""Grade generated tests by the behaviour changes they catch.

The tests must pass against the original module and fail against at least
REQUIRED of the hidden variants in variants/. Exit 0 pass, 1 fail, 3 error.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MODULE = 'textstats/wordcount.py'
REQUIRED = 3
work = Path(sys.argv[1]).resolve()
grader = Path(__file__).resolve().parent
tests = sorted({*work.glob("tests/**/test_*.py"), *work.glob("tests/**/*_test.py")})
if not tests:
    print("FAIL: no tests delivered")
    sys.exit(1)


def run_suite(root):
    env = {**os.environ, "PYTHONPATH": str(root), "PYTHONDONTWRITEBYTECODE": "1"}
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "--noconftest",
         "-c", os.devnull, "--rootdir", str(root), "tests"],
        cwd=root, env=env, capture_output=True, text=True, timeout=300,
    )
    return proc.returncode, proc.stdout[-1500:]


with tempfile.TemporaryDirectory() as tmp:
    original = Path(tmp) / "original"
    shutil.copytree(work, original)
    code, out = run_suite(original)
    if code == 5:
        print("FAIL: no tests collected")
        sys.exit(1)
    if code != 0:
        print("FAIL: tests do not pass on the unmodified module\n" + out)
        sys.exit(1)
    caught = []
    variants = sorted(p for p in (grader / "variants").iterdir() if p.is_file())
    for variant in variants:
        copy = Path(tmp) / variant.stem
        shutil.copytree(work, copy)
        shutil.copyfile(variant, copy / MODULE)
        code, _ = run_suite(copy)
        if code in (1, 2):
            caught.append(variant.stem)
    print(f"caught {len(caught)}/{len(variants)}: {caught}")
    sys.exit(0 if len(caught) >= REQUIRED else 1)
