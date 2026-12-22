"""Stage 13 safety check: run BEFORE every push to a public repository.

    git add .
    python src/check_public_safe.py

It looks only at the files Git is about to publish (`git ls-files`) and fails if any:
  - sits in data/raw, data/processed or data/model (except data/README.md),
  - is a DuckDB database or a known customer-level CSV,
  - is larger than 5 MB,
  - contains a customer ID (C + 6 digits), rider ID (R + 3 letters + 3 digits) or order ID (O/T + 7 digits).
It changes nothing. Exit code 0 = safe to push, 1 = do not push.
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLOCKED_DIRS = ("data/raw/", "data/processed/", "data/model/")
BLOCKED_FILES = {"reports/stage6/experiment_users.csv", "reports/stage7/customer_table.csv"}
# customer IDs, rider IDs, and order/test-order IDs (the documented format example 1234567 is allowed)
ID_PATTERN = re.compile(rb"\bC\d{6}\b|\bR[A-Z]{3}\d{3}\b|\b[OT](?!1234567)\d{7}\b")
TEXT_EXT = {".py", ".sql", ".md", ".csv", ".txt", ".toml", ".json", ".yml", ".yaml", ".ipynb", ".html"}
MAX_BYTES = 5 * 1024 * 1024

files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True,
                       check=True).stdout.splitlines()
problems = []
for name in files:
    path = ROOT / name
    if name.startswith(BLOCKED_DIRS) and name != "data/README.md":
        problems.append(f"{name}: data folder file")
    if name in BLOCKED_FILES or name.endswith(".duckdb"):
        problems.append(f"{name}: customer-level or database file")
    if path.exists() and path.stat().st_size > MAX_BYTES:
        problems.append(f"{name}: larger than 5 MB")
    if path.exists() and path.suffix.lower() in TEXT_EXT:
        hit = ID_PATTERN.search(path.read_bytes())
        if hit:
            problems.append(f"{name}: contains an ID like {hit.group().decode()}")

print(f"Files Git will publish: {len(files)}")
if not files:
    print("NOT CHECKED: Git has no files staged yet. Run  git add .  first, then run this again.")
    sys.exit(1)
if problems:
    print("NOT SAFE. Fix these before pushing:")
    for p in problems:
        print("  -", p)
    sys.exit(1)
print("SAFE: no raw data, no customer-level files, no customer, rider or order IDs, nothing over 5 MB.")
