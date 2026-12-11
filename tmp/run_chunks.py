import subprocess, os, sys, time

BACKEND = "/Users/minglijiang/source/parthenon/backend"
PY = "/Users/minglijiang/source/parthenon/.venv/bin/python"
OUT = "/Users/minglijiang/source/parthenon/tmp"

chunks = ["core", "security", "db", "services", "unit", "api", "integration",
          "agent_runtime", "communication_hub", "e2e"]
ignores = [f"--ignore=tests/{c}" for c in chunks]
status = []
for c in chunks:
    log = f"{OUT}/chunk-{c}.log"
    cmd = [PY, "-m", "pytest", f"tests/{c}", "-q", "-p", "no:cacheprovider"]
    try:
        with open(log, "w") as f:
            r = subprocess.run(cmd, cwd=BACKEND, stdout=f, stderr=subprocess.STDOUT, timeout=900)
        status.append((c, r.returncode))
    except subprocess.TimeoutExpired:
        status.append((c, "TIMEOUT"))

# root-level tests (everything not under the chunked dirs)
log = f"{OUT}/chunk-root.log"
cmd = [PY, "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider"] + ignores
try:
    with open(log, "w") as f:
        r = subprocess.run(cmd, cwd=BACKEND, stdout=f, stderr=subprocess.STDOUT, timeout=1200)
    status.append(("root", r.returncode))
except subprocess.TimeoutExpired:
    status.append(("root", "TIMEOUT"))

with open(f"{OUT}/chunk-status.txt", "w") as f:
    for k, v in status:
        f.write(f"{k} EXIT={v}\n")
print(status)
