import os, re, glob, json, sys

ROOT = "/Users/minglijiang/source/parthenon"
M = os.path.join(ROOT, "docs/master")

report = {"sizes": [], "fences": [], "broken_links": [], "ref_map_missing_path": [],
          "ref_map_missing_symbol": [], "missing_sections": [], "qa_no_when_then": [],
          "mermaid_over_15": [], "proto_issues": [], "hub_issues": [], "tiny_modules": [],
          "history_notes": []}

def read(p):
    return open(p, encoding="utf-8", errors="ignore").read()

# 1. sizes
for p in glob.glob(os.path.join(M, "**", "*"), recursive=True):
    if not os.path.isfile(p): continue
    if p.endswith((".md", ".html", ".css", ".js")):
        n = sum(1 for _ in open(p, encoding="utf-8", errors="ignore"))
        b = os.path.getsize(p)
        report["sizes"].append((os.path.relpath(p, M), n, b))

# 2. code fences (exclude mermaid)
for p in glob.glob(os.path.join(M, "**", "*.md"), recursive=True):
    lines = read(p).splitlines()
    for i, ln in enumerate(lines, 1):
        if ln.strip().startswith("```"):
            lang = ln.strip()[3:].strip().lower()
            if lang == "mermaid": continue
            # closing fence has empty lang; skip if inside mermaid block
            # determine if this is an opener with a language
            if lang:
                report["fences"].append((os.path.relpath(p, M), i, lang))

# 3. broken links
for p in glob.glob(os.path.join(M, "**", "*.md"), recursive=True):
    base = os.path.dirname(p)
    for m in re.finditer(r"\]\(([^)#]+)(?:#[^)]*)?\)", read(p)):
        l = m.group(1).strip()
        if not l or l.startswith(("http://", "https://", "mailto:")): continue
        if l.startswith("<") or "{{" in l: continue
        tgt = os.path.normpath(os.path.join(base, l))
        if not os.path.exists(tgt):
            report["broken_links"].append((os.path.relpath(p, M), l))

# 4. code reference map: rows like | `sym` | type | desc | `path` |
row_re = re.compile(r"^\|\s*`([^`]+)`\s*\|([^|]*)\|([^|]*)\|\s*`([^`]+)`\s*\|")
for p in glob.glob(os.path.join(M, "technology", "**", "*.md"), recursive=True):
    for i, ln in enumerate(read(p).splitlines(), 1):
        m = row_re.match(ln.strip())
        if not m: continue
        sym, typ, desc, path = [x.strip() for x in m.groups()]
        if path.startswith(("http", "config/", "<")): continue
        full = os.path.join(ROOT, path)
        if not os.path.exists(full):
            report["ref_map_missing_path"].append((os.path.relpath(p, M), i, sym, path))
            continue
        try:
            body = read(full)
        except Exception:
            body = ""
        # symbols may be dotted/method names; check leaf
        leaf = re.split(r"[.#]", sym)[-1]
        if leaf and leaf not in body:
            report["ref_map_missing_symbol"].append((os.path.relpath(p, M), i, sym, path))

# 5. required sections (product features + architecture diagrams presence)
for p in glob.glob(os.path.join(M, "product", "features", "*.md")):
    t = read(p)
    missing = [s for s in ["Acceptance Criteria", "Out of Scope"] if s not in t]
    if missing:
        report["missing_sections"].append((os.path.relpath(p, M), missing))
for p in glob.glob(os.path.join(M, "architecture", "**", "*.md"), recursive=True):
    t = read(p)
    if os.path.basename(p) in ("README.md",): continue
    if "```mermaid" not in t and os.path.getsize(p) > 2000:
        report["missing_sections"].append((os.path.relpath(p, M), ["mermaid diagram"]))

# 6. QA WHEN/THEN
for p in glob.glob(os.path.join(M, "qa", "test-plans", "*.md")):
    t = read(p).lower()
    if "when" not in t or "then" not in t:
        report["qa_no_when_then"].append(os.path.relpath(p, M))

# 7. mermaid node count (rough: count node ids on edge lines)
for p in glob.glob(os.path.join(M, "**", "*.md"), recursive=True):
    t = read(p)
    for bi, block in enumerate(re.findall(r"```mermaid(.*?)```", t, re.S)):
        ids = set()
        for ln in block.splitlines():
            s = ln.strip()
            if not s or s.startswith(("sequenceDiagram", "erDiagram", "flowchart", "graph", "stateDiagram", "classDiagram", "%%")): continue
            ids.update(re.findall(r"\b([A-Za-z][A-Za-z0-9_]{1,})\s*[\[\(\{]", s))
            ids.update(re.findall(r"([A-Za-z][A-Za-z0-9_]{1,})\s*-->", s))
            ids.update(re.findall(r"-->\s*\|[^|]*\|\s*([A-Za-z][A-Za-z0-9_]{1,})", s))
            ids.update(re.findall(r"^\s*([A-Za-z][A-Za-z0-9_]{1,})\s*:", s))
        if len(ids) > 15:
            report["mermaid_over_15"].append((os.path.relpath(p, M), bi + 1, len(ids)))

# 8. prototype loadability
ux = os.path.join(M, "ux", "prototype")
for p in glob.glob(os.path.join(ux, "**", "*.html"), recursive=True):
    t = read(p)
    issues = []
    if re.search(r"\bfetch\s*\(", t): issues.append("fetch()")
    if re.search(r"<script[^>]+type=[\"']module[\"']", t): issues.append("ES module")
    if re.search(r"(?:src|href)=[\"']/(?![/])", t): issues.append("absolute path")
    if re.search(r"\bXMLHttpRequest\b", t): issues.append("XHR")
    if issues:
        report["proto_issues"].append((os.path.relpath(p, M), issues))

# 9. hub link integrity for modularized areas
for area in ["ux/prototype", "technology/modules", "architecture/modules", "data-model/modules"]:
    hub = None
    for cand in ["index.html", "README.md", "overview.md", "tech-spec.md"]:
        cp = os.path.join(M, area, cand)
        if os.path.isfile(cp): hub = cp; break
    if not hub: continue
    hub_text = read(hub)
    hubdir = os.path.dirname(hub)
    for p in glob.glob(os.path.join(M, area, "**", "*.*"), recursive=True):
        if not os.path.isfile(p) or p == hub: continue
        if not p.endswith((".md", ".html")): continue
        rel = os.path.relpath(p, hubdir)
        name = os.path.basename(p)
        if rel not in hub_text and name not in hub_text:
            report["hub_issues"].append((os.path.relpath(hub, M), os.path.relpath(p, M)))

# 10. tiny modules (<80 lines)
for p in glob.glob(os.path.join(M, "**", "*.md"), recursive=True):
    n = sum(1 for _ in open(p, encoding="utf-8", errors="ignore"))
    if n < 80 and "/modules/" in p:
        report["tiny_modules"].append((os.path.relpath(p, M), n))

# 11. history/change notes in master
pat = re.compile(r"(change summary|changes during implementation|implementation notes|this change|as part of this change)", re.I)
for p in glob.glob(os.path.join(M, "**", "*.md"), recursive=True):
    for i, ln in enumerate(read(p).splitlines(), 1):
        if pat.search(ln):
            report["history_notes"].append((os.path.relpath(p, M), i, ln.strip()[:120]))

# print summary as json
print(json.dumps({k: (v if k in ("sizes",) else v[:50]) for k, v in report.items()}, indent=1, default=str))
print("COUNTS", {k: len(v) for k, v in report.items()})
