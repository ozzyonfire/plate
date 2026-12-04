"""Workspace commands: init, new, snapshot, doctor."""
from __future__ import annotations

import re
import shutil
import subprocess
from datetime import date
from pathlib import Path

import yaml

from . import workspace

STARTER = Path(__file__).resolve().parent / "starter"

WORKSPACE_YAML = """\
# plate workspace. Jobs below this folder can use brand:, printer: and template: by name.
defaults:
  printer: iso-coated-v2
# dirs: { brands: brands, printers: printers, templates: templates, jobs: jobs }
"""

GITIGNORE = """\
.DS_Store
# build outputs are regenerated from job.yaml on every run
**/out/
"""

BRAND_README = """\
# Brands

One folder per brand: `brands/<name>/brand.yaml` plus `logos/` (vector originals) and `fonts/`.
See the plate skill's references/brand-kits.md for the format. Brand kits usually contain licensed
fonts and client logos: keep them in a private repo.
"""


def init(target: str = ".") -> int:
    root = Path(target).resolve()
    root.mkdir(parents=True, exist_ok=True)
    if (root / workspace.WORKSPACE_FILE).exists():
        print(f"plate: {root / workspace.WORKSPACE_FILE} already exists; adding any missing starter files")
    else:
        (root / workspace.WORKSPACE_FILE).write_text(WORKSPACE_YAML)
    for d in ("brands", "printers", "templates", "jobs"):
        (root / d).mkdir(exist_ok=True)
    for kind in ("printers", "templates"):
        for f in sorted((STARTER / kind).glob("*.yaml")):
            dst = root / kind / f.name
            if not dst.exists():
                shutil.copy(f, dst)
    if not (root / "brands" / "README.md").exists():
        (root / "brands" / "README.md").write_text(BRAND_README)
    if not (root / ".gitignore").exists():
        (root / ".gitignore").write_text(GITIGNORE)
    print(f"plate: workspace ready at {root}")
    print("  next: add brands/<name>/brand.yaml, then `plate new jobs/<SKU> --brand <name> --template <t>`")
    return 0


def new(job_dir: str, brand: str | None, template: str | None, printer: str | None) -> int:
    d = Path(job_dir).resolve()
    if (d / "job.yaml").exists():
        print(f"plate: {d / 'job.yaml'} already exists")
        return 1
    ws_root = workspace.find_workspace(d.parent if not d.exists() else d)
    if (brand or template or printer) and ws_root is None:
        print("plate: no plate.yaml above this folder; run `plate init` at the workspace root first")
        return 1
    ws = workspace.load_workspace(ws_root) if ws_root else None
    lines = [f"# {d.name}", f"job: {d.name}", f"title: {d.name}"]
    for key, val, sub in (("brand", brand, "brands"), ("printer", printer, "printers"), ("template", template, "templates")):
        if not val:
            continue
        path = ws[sub] / (f"{val}/brand.yaml" if sub == "brands" else f"{val}.yaml")
        if not path.exists():
            print(f"plate: {key} '{val}' not found at {path}")
            return 1
        lines.append(f"{key}: {val}")
    if template:
        t = yaml.safe_load((ws["templates"] / f"{template}.yaml").read_text()) or {}
        lines += ["", "# Fill every slot the template uses (see the template's `slots:` docs).", "content:"]
        for slot, doc in (t.get("slots") or {}).items():
            lines.append(f"  {slot}:   # {doc}")
        lines += ["", "# patch: { <element-id>: { y: 21 } }   remove: [<id>]   add: [{ id: ..., after: <id> }]"]
    else:
        lines += ["", "trim: { shape: rect, width: 100, height: 100 }", "swatches: {}", "styles: {}", "elements: []"]
    d.mkdir(parents=True, exist_ok=True)
    (d / "assets").mkdir(exist_ok=True)
    (d / "job.yaml").write_text("\n".join(lines) + "\n")
    notes = d / "notes.md"
    if not notes.exists():
        notes.write_text(f"# {d.name}: notes\n\n## Decisions\n\n## Open items\n")
    print(f"plate: created {d / 'job.yaml'}")
    return 0


def snapshot(job: str, label: str) -> int:
    d = Path(job).resolve()
    d = d if d.is_dir() else d.parent
    hist = d / "history"
    hist.mkdir(exist_ok=True)
    nums = [int(m.group(1)) for f in hist.iterdir() if (m := re.match(r"(?:job|proof)\.v(\d+)", f.name))]
    n = max(nums, default=0) + 1
    slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "snapshot"
    shutil.copy(d / "job.yaml", hist / f"job.v{n}-{slug}.yaml")
    proof = d / "out" / "proof.png"
    if proof.exists():
        shutil.copy(proof, hist / f"proof.v{n}-{slug}.png")
    with open(hist / "README.md", "a") as f:
        f.write(f"- v{n} ({date.today().isoformat()}): {label}\n")
    print(f"plate: saved history/job.v{n}-{slug}.yaml" + (" + proof" if proof.exists() else " (no proof yet)"))
    return 0


def _version(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        return (r.stdout or r.stderr).strip().splitlines()[0] if (r.stdout or r.stderr) else "ok"
    except Exception:
        return None


def doctor(scribus: str, profile: Path) -> int:
    checks = [
        ("Scribus 1.6 (engine)", Path(scribus).exists() or shutil.which(scribus),
         scribus, "Install Scribus 1.6 (macOS: /Applications/Scribus.app) or set SCRIBUS_BIN"),
        ("Ghostscript (soft proofs, ink checks)", shutil.which("gs"), _version(["gs", "--version"]) if shutil.which("gs") else "",
         "brew install ghostscript / apt install ghostscript"),
        ("poppler (pdfinfo, pdftocairo)", shutil.which("pdftocairo") and shutil.which("pdfinfo"), "",
         "brew install poppler / apt install poppler-utils"),
        ("qpdf (probe merge, page extraction)", shutil.which("qpdf"), "", "brew install qpdf / apt install qpdf"),
        ("zbar (barcode/QR scan check)", shutil.which("zbarimg"), "", "brew install zbar / apt install zbar-tools"),
        ("press ICC profile", Path(profile).is_file(), str(profile),
         "Ships with Scribus; or set PLATE_PROFILE_ICC to your printer's .icc"),
    ]
    bad = 0
    for name, ok, info, fix in checks:
        mark = "ok " if ok else "MISSING"
        print(f"  [{mark}] {name}" + (f"  ({info})" if ok and info else ""))
        if not ok:
            bad += 1
            print(f"           fix: {fix}")
    print("plate doctor: all good" if not bad else f"plate doctor: {bad} problem(s)")
    return 1 if bad else 0
