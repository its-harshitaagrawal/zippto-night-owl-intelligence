"""Stage 15: the QA audit must pass all 15 checks."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_qa_audit_all_pass():
    run = subprocess.run([sys.executable, str(ROOT / "src" / "qa_audit.py")], cwd=ROOT,
                         capture_output=True, text=True, encoding="utf-8")
    assert run.returncode == 0, run.stdout + run.stderr
    assert "15 of 15 checks PASS" in run.stdout
