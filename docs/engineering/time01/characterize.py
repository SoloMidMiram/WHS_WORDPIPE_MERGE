"""Reproduce the bounded synthetic TIME-01 matrix from the repository root."""

import hashlib
import importlib.metadata
import json
import logging
from datetime import datetime
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

import dateutil.parser
from tools import prepare_generic_markdown_chronicle as generic
from tools import prepare_insurancechatbot_chronicle as insurance
from tools import run_topic_report as runner
from wordpipe.chronicle import index, ingest, merge

CASES = {
    "absent": "",
    "year-only": "2026",
    "month-year": "July 2026",
    "month-only": "July",
    "month-day": "July 16",
    "fuzzy": "reported July",
    "numeric": "03/04/2026",
    "numeric-reversed": "13/04/2026",
    "invalid-iso": "2026-02-30",
    "invalid-named": "February 30, 2026",
    "short-range": "July 16, 2026–18",
    "explicit-range": "2026-07-16 to 2026-07-18",
    "conflict": "2026-07-18 or 2026-07-16",
    "before-window": "2021-12-31",
    "first-in-window": "2022-01-01",
    "last-in-window": "2027-12-31",
    "after-window": "2028-01-01",
    "complete-control": "2026-07-16",
}


def capture(operation):
    try:
        return {"value": operation(), "error": None}
    except (ValueError, OverflowError) as exc:
        return {"value": None, "error": f"{type(exc).__name__}: {exc}"}


def fixture(folder, name, text):
    path = folder / name
    raw = text.encode("utf-8")
    path.write_bytes(raw)
    return path, {"path": name, "sha256": hashlib.sha256(raw).hexdigest()}


def downstream(folder, name, events):
    if not events:
        return None
    path, locator = fixture(folder, name, "\n\n".join(map(ingest.format_event, events)))
    merged, duplicates, _, _ = merge.merge_files([path])
    tagged = index.extract_events_from_tagged(merged)
    context = index.build_event_index(tagged)
    template = index.render_template("event_index.md.j2", context)
    fallback = index._render_event_index_fallback(context)
    return {
        "normalized": locator,
        "merge_dates": [event["date"] for event in merge.extract_events(merged)],
        "duplicates": duplicates,
        "anchors": index.merged_survivor_anchors(merged),
        "index_dates": [event["date"] for event in tagged],
        "template_date_lines": [line for line in template.splitlines() if "Date range" in line or line.startswith("| 20")],
        "fallback_date_lines": [line for line in fallback.splitlines() if "Date range" in line or line.startswith("| 20")],
    }


def characterize(folder, name, raw):
    heading = f"{raw} - Incident" if raw else "Incident"
    bullet = f"- **{heading}:** Synthetic body\n"
    path, raw_locator = fixture(folder, f"{name}-raw.md", bullet)
    section, section_locator = fixture(folder, f"{name}.md", f"## Incident\n{raw} Synthetic body\n")
    events, rejections = ingest.split_into_events(path.read_text(encoding="utf-8"))
    raw_locator["line"] = 1
    section_locator.update(heading_line=1, expression_line=2)
    row = {
        "case": name,
        "expression": raw,
        "locators": [raw_locator, section_locator],
        "dateutil_default": capture(lambda: dateutil.parser.parse(
            raw, fuzzy=True, default=datetime(2025, 1, 1)).isoformat()),
        "ingest_single": ingest._parse_single_date(raw),
        "discovered": [value.date().isoformat() for value in ingest.find_dates(raw)],
        "raw_ingest": {"events": events, "rejections": rejections,
                       "downstream": downstream(folder, f"{name}-normalized.md", events)},
        "insurance_first_date": insurance.first_date(raw),
        "incident_date": None,
        "uncertainty": "Synthetic parsing and ordering observation only. Occurrence role is unspecified.",
        "modes": {},
    }
    legacy_events, legacy_rows, _ = generic.parse_file(section)
    structural_events, structural_rows, coverage = generic.parse_structural_file(section)
    for items, locators, mode in ((legacy_events, legacy_rows, generic.LEGACY_MODE),
                                  (structural_events, structural_rows, generic.STRUCTURAL_MODE)):
        rendered = capture(lambda: generic.render_staged_markdown("Fixture", items))
        text = rendered["value"]
        accepted, rejected = ingest.split_into_events(text) if text else ([], [])
        row["modes"][mode] = {
            "lineage": locators,
            "structural_diagnostics": coverage["diagnostics"] if mode == generic.STRUCTURAL_MODE else None,
            "staged_heading": next((line for line in text.splitlines() if line.startswith("- **")), None) if text else None,
            "render_error": rendered["error"],
            "accepted_dates": [event["date"] for event in accepted] if text else None,
            "ingest_rejections": rejected if text else None,
            "downstream": downstream(folder, f"{name}-{mode}-normalized.md", accepted),
        }
    return row


def identity(folder, second_date):
    baseline = "2026-07-16"
    dates = (baseline, second_date)
    body = "Same synthetic body"
    paths = [fixture(folder, f"identity-{i}.md", f"## Event: {day} – Incident\n\n{body}\n")[0]
             for i, day in enumerate(dates)]
    merged, duplicates, _, _ = merge.merge_files(paths)
    locator = {"locator_kind": "markdown_section", "source_file": "identity.md",
               "candidate_ordinal": 1, "heading_level": 2, "original_heading_text": "Incident"}
    return {"dates": dates, "body": body, "duplicates": duplicates,
            "survivor_dates": [event["date"] for event in merge.extract_events(merged)],
            "anchors": index.merged_survivor_anchors(merged),
            "source_ids": [runner.compute_source_event_id("synthetic", {**locator, "date": day})[0]
                           for day in dates],
            "report_ids": [runner.compute_individual_report_event_id(
                "synthetic", day, merge.compute_body_hash(body))[0] for day in dates]}


def cli_case(folder, name, args):
    path, locator = fixture(folder, f"{name}.md", "- **Incident:** Synthetic body\n")
    output = folder / f"{name}-output.md"
    result = subprocess.run([sys.executable, "-m", "wordpipe.chronicle.cli.ingest",
                             "--input", str(path), "--output", str(output), *args],
                            capture_output=True, encoding="utf-8", env=None)
    manifest = output.with_suffix(".rejections.json")
    return {"case": name, "locator": {**locator, "line": 1}, "args": args,
            "exit": result.returncode, "diagnostics": result.stdout.replace(str(folder), "<synthetic>"),
            "stderr": result.stderr.replace(str(folder), "<synthetic>"),
            "normalized": output.read_text(encoding="utf-8").replace(str(folder), "<synthetic>") if output.exists() else None,
            "rejections": json.loads(manifest.read_bytes()) if manifest.exists() else None}


def main():
    logging.disable(logging.CRITICAL)
    assert len(CASES) == 18
    assert all(Path(module.__file__).resolve().is_relative_to(ROOT)
               for module in (generic, insurance, runner, index, ingest, merge))
    with tempfile.TemporaryDirectory(prefix="whs-time01-") as directory:
        folder = Path(directory)
        results = {
            "python": sys.version.split()[0],
            "dependencies": {name: importlib.metadata.version(name) for name in (
                "python-dateutil", "six", "PyYAML", "markdown-it-py", "mdurl", "Jinja2")},
            "origins": {module.__name__: Path(module.__file__).resolve().relative_to(ROOT).as_posix()
                        for module in (generic, insurance, runner, index, ingest, merge)},
            "dateutil_parser_origin": Path(dateutil.parser.__file__).relative_to(
                importlib.metadata.distribution("python-dateutil").locate_file("")).as_posix(),
            "cases": [characterize(folder, name, raw) for name, raw in CASES.items()],
            "identity": [identity(folder, day) for day in ("2026-07-16", "2026-07-17")],
            "cli": [cli_case(folder, name, args) for name, args in (
                ("override", ["--date-override", "July 2028"]),
                ("strict-absence", []),
                ("partial-absence", ["--allow-undated"]),
            )],
        }
    print(json.dumps(results, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
