"""Workspaces: brands, printers and templates that jobs inherit from.

A workspace is any folder with a `plate.yaml` at its root (found by walking up from the job):

    plate.yaml                       # dirs + defaults (all optional)
    brands/<brand>/brand.yaml        # swatches, styles, output overrides; fonts/ and logos/ beside it
    printers/<printer>.yaml          # profile, tac, bleed, safe, min text size …
    templates/<template>.yaml        # trim + elements with {{slots}}
    jobs/<job>/job.yaml

A job picks `brand:`, `printer:` and `template:` by name. Composition is a plain, deterministic merge:

    printer  ->  brand  ->  template  ->  job        (later wins; dicts merge, lists replace)

Template elements can then be edited from the job without copying them:

    content: { title: "Pop-Up Bin" }     # fills "{{title}}" anywhere in template strings
    patch:   { title: { y: 21 } }        # merge keys into element `title`
    remove:  [inset_photo]               # drop elements by id
    add:     [{ id: x, ..., after: cta }]  # insert (default: on top)
    elements: [...]                      # or replace the template's elements entirely

`brand:logos/x.ai` in any `src` resolves inside the brand folder, and `logo: <name>` on a vector element
pulls src/page/colors from the brand's `logos:` table. Brands map swatch roles used by templates
(Primary, Accent1, Muted …) to their own swatches with `swatch_aliases:`.
A string that is exactly one slot ("{{partner.colors}}") is replaced by the raw value (dict, list, number). Elements marked `optional: true`
are dropped when a {{slot}} they use has no content; other missing slots are errors.
"""
from __future__ import annotations

import copy
import re
from pathlib import Path

import yaml

WORKSPACE_FILE = "plate.yaml"
SLOT = re.compile(r"\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}")
PRINTER_KEYS = {"output", "bleed", "safe"}


class CompositionError(Exception):
    pass


def find_workspace(start: Path) -> Path | None:
    p = Path(start).resolve()
    for d in [p, *p.parents]:
        if (d / WORKSPACE_FILE).is_file():
            return d
    return None


def load_workspace(root: Path) -> dict:
    cfg = yaml.safe_load((root / WORKSPACE_FILE).read_text()) or {}
    dirs = cfg.get("dirs") or {}
    return {
        "root": root,
        "brands": root / dirs.get("brands", "brands"),
        "printers": root / dirs.get("printers", "printers"),
        "templates": root / dirs.get("templates", "templates"),
        "jobs": root / dirs.get("jobs", "jobs"),
        "defaults": cfg.get("defaults") or {},
    }


def deep_merge(a: dict, b: dict) -> dict:
    out = copy.deepcopy(a)
    for k, v in (b or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _read(path: Path, what: str) -> dict:
    if not path.is_file():
        raise CompositionError(f"{what} not found: {path}")
    return yaml.safe_load(path.read_text()) or {}


def _lookup(content: dict, key: str):
    cur = content
    for part in key.split("."):
        if isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        elif isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def _fill(value, content: dict, missing: set):
    if isinstance(value, str):
        whole = SLOT.fullmatch(value.strip())
        if whole:
            v = _lookup(content, whole.group(1))
            if v is None:
                missing.add(whole.group(1))
                return value
            return copy.deepcopy(v)
        def sub(m):
            v = _lookup(content, m.group(1))
            if v is None:
                missing.add(m.group(1))
                return m.group(0)
            return str(v)
        return SLOT.sub(sub, value)
    if isinstance(value, list):
        return [_fill(v, content, missing) for v in value]
    if isinstance(value, dict):
        return {k: _fill(v, content, missing) for k, v in value.items()}
    return value


def _brand_src(value, brand_dir: Path | None):
    if isinstance(value, dict):
        return {k: (_brand_path(v, brand_dir) if k == "src" else _brand_src(v, brand_dir)) for k, v in value.items()}
    if isinstance(value, list):
        return [_brand_src(v, brand_dir) for v in value]
    return value


def _brand_path(v, brand_dir):
    if isinstance(v, str) and v.startswith("brand:"):
        if brand_dir is None:
            raise CompositionError(f"src {v!r} uses brand: but the job has no brand")
        return str(brand_dir / v[len("brand:"):])
    return v


def compose(job: dict, job_dir: Path) -> tuple[dict, list[str], dict]:
    """Return (composed job dict, extra font dirs, provenance)."""
    job = job or {}
    ws_root = find_workspace(job_dir)
    wants = any(k in job for k in ("brand", "printer", "template"))
    if ws_root is None:
        if wants:
            raise CompositionError(f"job uses brand/printer/template but no {WORKSPACE_FILE} was found "
                                   f"above {job_dir} (run `plate init` at the workspace root)")
        job = dict(job)
        job.setdefault("job", job_dir.name)
        return job, [], {}
    ws = load_workspace(ws_root)
    d = ws["defaults"]
    printer = job.get("printer", d.get("printer"))
    brand = job.get("brand", d.get("brand"))
    template = job.get("template")
    prov, fonts, merged = {"workspace": str(ws_root)}, [], {}

    if printer:
        p = _read(ws["printers"] / f"{printer}.yaml", f"printer '{printer}'")
        bad = set(p) - PRINTER_KEYS - {"name", "notes"}
        if bad:
            raise CompositionError(f"printer '{printer}': unsupported keys {sorted(bad)} (allowed: {sorted(PRINTER_KEYS)})")
        merged = deep_merge(merged, {k: v for k, v in p.items() if k in PRINTER_KEYS})
        prov["printer"] = printer
    brand_dir, brand_logos = None, {}
    if brand:
        brand_dir = ws["brands"] / brand
        b = _read(brand_dir / "brand.yaml", f"brand '{brand}'")
        merged = deep_merge(merged, {k: v for k, v in b.items()
                                     if k in ("swatches", "styles", "output", "author", "swatch_aliases")})
        brand_logos = b.get("logos") or {}
        if (brand_dir / "fonts").is_dir():
            fonts.append(str(brand_dir / "fonts"))
        prov["brand"] = brand
    if template:
        t = _read(ws["templates"] / f"{template}.yaml", f"template '{template}'")
        merged = deep_merge(merged, {k: v for k, v in t.items() if k not in ("slots", "name", "notes")})
        prov["template"] = template

    edits = {k: job.get(k) for k in ("content", "patch", "remove", "add")}
    rest = {k: v for k, v in job.items() if k not in ("brand", "printer", "template", *edits)}
    merged = deep_merge(merged, rest)

    elements = list(merged.get("elements") or [])
    ids = [e.get("id") for e in elements]
    for rid in edits["remove"] or []:
        if rid not in ids:
            raise CompositionError(f"remove: no element '{rid}' (have: {ids})")
    elements = [e for e in elements if e.get("id") not in set(edits["remove"] or [])]
    for pid, changes in (edits["patch"] or {}).items():
        hit = [e for e in elements if e.get("id") == pid]
        if not hit:
            raise CompositionError(f"patch: no element '{pid}'")
        hit[0].update(copy.deepcopy(changes))
    for e in edits["add"] or []:
        e = dict(e)
        after = e.pop("after", None)
        if after is None:
            elements.append(e)
            continue
        idx = next((i for i, x in enumerate(elements) if x.get("id") == after), None)
        if idx is None:
            raise CompositionError(f"add: '{e.get('id')}' after unknown element '{after}'")
        elements.insert(idx + 1, e)

    for e in elements:
        if e.get("logo") is not None:
            name = e.pop("logo")
            e["finished_art"] = True        # brand logo: not ours to redraw, so not sliver-checked
            if name not in brand_logos:
                raise CompositionError(f"{e.get('id')}: brand has no logo '{name}' (have: {sorted(brand_logos)})")
            for k, v in brand_logos[name].items():
                e.setdefault(k, copy.deepcopy(v))
            e.setdefault("type", "vector")

    content = edits["content"] or {}
    filled, missing_all = [], set()
    for e in elements:
        missing: set = set()
        fe = _fill(e, content, missing)
        if missing and fe.get("optional"):
            continue
        missing_all |= missing
        fe.pop("optional", None)
        filled.append(fe)
    if missing_all:
        raise CompositionError(f"no content for slot(s) {sorted(missing_all)}; add them under `content:` "
                               f"or mark the element optional: true")
    merged["elements"] = _brand_src(filled, brand_dir)
    merged.setdefault("job", job_dir.name)
    return merged, fonts, prov
