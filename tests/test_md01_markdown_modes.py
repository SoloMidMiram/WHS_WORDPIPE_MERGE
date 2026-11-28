"""MD-01 contract checks, including full paired runs where PowerShell is installed."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from html.parser import HTMLParser
from importlib.metadata import version
from pathlib import Path

import pytest
from markdown_it import MarkdownIt

from tools import compare_markdown_modes as comparison
from tools import prepare_generic_markdown_chronicle as adapter
from tools import run_topic_report as runner
from wordpipe.chronicle import source_context
from wordpipe.chronicle.markdown_sections import (
    SourceLines,
    STRUCTURAL_LINEAGE_SCHEMA,
    STRUCTURAL_MODE,
    validate_parser_provenance,
)


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures"
FROZEN_SHA = "c7fdcfe34300f7bf55f4950455e24b08db41eb1ee8237a3e665c7295c75ccda5"


def test_byte_accounting_newlines_and_duplicate_headings(tmp_path):
    fixture = (FIXTURES / "md01_adversarial.md").read_text(encoding="utf-8")
    path = tmp_path / "mixed.md"
    previous = None
    for newline in ("\n", "\r\n", "\r"):
        raw = fixture.replace("\n", newline).encode()
        path.write_bytes(raw)
        events, lineage, report = adapter.parse_structural_file(path)
        assert path.read_bytes() == raw
        assert report["source_sha256"] == hashlib.sha256(raw).hexdigest()
        assert [r["original_heading_text"] for r in report["candidates"]] == ["Repeat", "Repeat", "Empty", "Ending"]
        assert [r["candidate_ordinal"] for r in lineage] == [1, 2, 4]
        assert [r["staged_event_ordinal"] for r in lineage] == [1, 2, 3]
        assert report["diagnostics"][0]["code"] == "invalid_frontmatter"
        assert len(report["fences"]) == 2
        assert "Quoted literal" in events[0].body and "List literal" in events[0].body
        spans = report["spans"]
        assert spans[0]["start_byte"] == 0 and spans[-1]["end_byte"] == len(raw)
        assert spans[-1]["end_line"] == report["line_count"]
        for left, right in zip(spans, spans[1:]):
            assert left["end_byte"] == right["start_byte"]
            assert left["end_line"] + 1 == right["start_line"]
        ids = [runner.compute_source_event_id("fixture", row, markdown_mode=STRUCTURAL_MODE)[0] for row in lineage]
        assert len(set(ids)) == 3
        assert previous in (None, ids)
        previous = ids


def test_unterminated_frontmatter_and_configured_h3(tmp_path):
    path = tmp_path / "front.md"
    path.write_text("---\ntitle: no closer\n## Parent\nbody\n### Child\ntext\n", encoding="utf-8")
    _, _, report = adapter.parse_structural_file(path, (2, 3))
    assert report["diagnostics"][0]["code"] == "unterminated_frontmatter"
    assert [row["heading_level"] for row in report["candidates"]] == [2, 3]


@pytest.mark.parametrize(
    ("preamble", "ordering_date", "date_role"),
    [("", adapter.DEFAULT_FALLBACK_DATE, "default"), ("Published 2025-03-01\n\n", "2025-03-01", "file_fallback")],
)
def test_invalid_yaml_timestamp_is_malformed_frontmatter(tmp_path, preamble, ordering_date, date_role):
    sources = tmp_path / "sources"
    sources.mkdir()
    source = sources / "example.md"
    raw = f"---\ndate: 2025-02-30\n---\n\n{preamble}## Heading\n\nBody.\n".encode()
    source.write_bytes(raw)
    run = tmp_path / "run"
    run.mkdir()
    staged = run / "staged_input"
    metrics = adapter.prepare(sources, staged, run / "prepare_metrics.json", markdown_mode=STRUCTURAL_MODE)
    lineage = json.loads((run / "event_lineage.json").read_text(encoding="utf-8"))

    accounting, = lineage["source_accounting"]
    assert accounting["diagnostics"][0]["code"] == "invalid_frontmatter"
    assert accounting["spans"][0]["kind"] == "preamble"
    event, = lineage["events"]
    assert event["date"] == ordering_date and event["date_role"] == date_role
    assert metrics["staged_event_count"] == 1
    assert ordering_date in next(staged.glob("*.md")).read_text(encoding="utf-8")
    assert source.read_bytes() == raw


def test_prepare_preserves_actual_parser_configuration(tmp_path):
    sources = tmp_path / "sources"
    sources.mkdir()
    (sources / "config.md").write_text("## Parent\ncontent\n### Child\ncontent\n", encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    metrics_path = run / "prepare_metrics.json"
    metrics = adapter.prepare(
        sources, run / "staged_input", metrics_path, markdown_mode=STRUCTURAL_MODE, heading_levels=(3, 2),
    )
    expected = {
        "engine": "markdown-it-py", "distribution_version": version("markdown-it-py"),
        "preset": "commonmark", "enabled_extensions": ["table"], "mode": STRUCTURAL_MODE,
        "contract_version": 1, "heading_levels": [2, 3],
    }
    raw = json.loads((run / "event_lineage.json").read_text(encoding="utf-8"))
    assert raw["parser_provenance"] == metrics["parser_provenance"] == expected
    assert [event["heading_level"] for event in raw["events"]] == [2, 3]
    finalized = runner.validate_and_finalize_event_lineage(
        metrics, metrics_path, topic="t", run_id="run", require_event_lineage=True,
        markdown_mode=STRUCTURAL_MODE, heading_levels=(3, 2),
    )
    assert finalized["parser_provenance"] == expected
    for incompatible in (None, {**expected, "enabled_extensions": []}, {**expected, "contract_version": 2}):
        with pytest.raises(ValueError, match="structural parser"):
            validate_parser_provenance(incompatible, (3, 2))
    historical_producer = {**expected, "distribution_version": "3.0.0"}
    assert validate_parser_provenance(historical_producer, (3, 2)) == historical_producer
    for schema in (STRUCTURAL_LINEAGE_SCHEMA, "event-lineage-structural-v1"):
        with pytest.raises(runner.ProvenanceError, match="provenance|schema"):
            runner.correlate_event_provenance(
                run, {"$schema": schema, "markdown_mode": STRUCTURAL_MODE, "events": []},
                topic="t", run_id="run", markdown_mode=STRUCTURAL_MODE,
            )


def manifest(tmp_path, *, structural):
    config = json.loads((ROOT / "WordHorrorStories/flowers/topic_manifest.json").read_text(encoding="utf-8"))
    config["topic"] = "md01_synthetic"
    config["input_dir"] = str(tmp_path / "sources")
    config["output"]["base_dir"] = str(tmp_path / ("structural" if structural else "legacy"))
    config["quality_gates"].update(min_extraction_coverage_percent=0, min_theme_tag_percent=0)
    if structural:
        config["adapter"]["markdown_mode"] = STRUCTURAL_MODE
        config["output"]["legacy_base_dir"] = str(tmp_path / "legacy")
    path = tmp_path / ("structural.json" if structural else "legacy.json")
    path.write_text(json.dumps(config), encoding="utf-8")
    return runner.load_manifest(path, repo_root=ROOT)


def test_resolved_alias_and_claimed_roots(tmp_path):
    (tmp_path / "sources").mkdir()
    structural = manifest(tmp_path, structural=True)
    legacy = manifest(tmp_path, structural=False)
    root = tmp_path / "structural"
    structural["output"]["base_dir"] = str(tmp_path / "elsewhere/../legacy")
    with pytest.raises(runner.RunDirectoryCollisionError, match="overlaps"):
        runner.run_report(structural, dry_run=True)
    alias = tmp_path / "alias"
    (tmp_path / "legacy").mkdir()
    if os.name == "nt":
        # Windows junctions exercise resolved aliases without requiring
        # Developer Mode or symbolic-link creation privileges.
        result = os.system(f'cmd /c mklink /J "{alias}" "{tmp_path / "legacy"}" >nul')
        assert result == 0
    else:
        alias.symlink_to(tmp_path / "legacy", target_is_directory=True)
    structural["output"]["base_dir"] = str(alias)
    with pytest.raises(runner.RunDirectoryCollisionError, match="overlaps"):
        runner.run_report(structural, dry_run=True)
    structural["output"]["base_dir"] = str(root)
    runner.check_markdown_output_root(structural, claim=True)
    legacy["output"]["base_dir"] = str(root / "nested")
    with pytest.raises(runner.RunDirectoryCollisionError, match="inside"):
        runner.run_report(legacy, dry_run=True)


def test_partial_run_and_no_fallback(tmp_path):
    sources = tmp_path / "sources"
    sources.mkdir()
    (sources / "bad.md").write_bytes(b"## Heading\n\xff")
    state = manifest(tmp_path, structural=True)
    result = runner.run_report(state, run_id="bad")
    run = Path(result["run_dir"])
    assert result["exit_codes"] == {"prepare": 1}
    assert "UnicodeDecodeError" in (run / "run.log").read_text(encoding="utf-8")
    assert not (run / "event_correlation.json").exists()
    with pytest.raises(ValueError, match="incomplete or failed"):
        comparison.load_completed_run(run, STRUCTURAL_MODE)
    with pytest.raises(runner.RunDirectoryCollisionError, match="already exists"):
        runner.run_report(state, run_id="bad")


def test_reserved_framing_is_rejected_without_silent_body_loss(tmp_path):
    sources = tmp_path / "sources"
    sources.mkdir()
    (sources / "reserved.md").write_text("## Heading\n\n```md\n## June 2025\n```\n", encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    with pytest.raises(ValueError, match="reserved Chronicle framing"):
        adapter.prepare(sources, run / "staged_input", run / "prepare_metrics.json", markdown_mode=STRUCTURAL_MODE)


def test_explicit_errors_for_schema_mode_and_ambiguous_heading(tmp_path):
    record = {"candidate_ordinal": 1, "heading_span": {"start_byte": 0, "end_byte": 2}}
    with pytest.raises(ValueError, match="ambiguous candidate"):
        comparison.candidates_by_heading([record, record], [])
    with pytest.raises(runner.ProvenanceError, match="unsupported event lineage"):
        runner.correlate_event_provenance(tmp_path, {"$schema": "event-lineage-v1"}, topic="t", run_id="x", markdown_mode=STRUCTURAL_MODE)
    with pytest.raises(runner.ManifestError, match="markdown_mode"):
        runner.resolve_adapter({"id": "prepare_generic_markdown_chronicle", "markdown_mode": "unknown"}, ROOT)
    with pytest.raises(runner.ManifestError, match="heading_levels"):
        runner.resolve_adapter({"id": "prepare_generic_markdown_chronicle", "heading_levels": [3]}, ROOT)


def without_run_id(value):
    if isinstance(value, dict):
        return {key: without_run_id(item) for key, item in value.items() if key != "run_id"}
    if isinstance(value, list):
        return [without_run_id(item) for item in value]
    return value


def test_verified_source_coverage_contract():
    event = {"source_file": "original.md", "staged_file": "stage.md",
             "source_event_id": "source", "report_event_id": "report"}
    correlation = {"report_events": [{"report_event_id": "report", "source_event_ids": ["source"]}]}
    with pytest.raises(runner.ProvenanceError, match="missing"):
        runner.verified_source_manifest(None, [event], correlation)
    with pytest.raises(runner.ProvenanceError, match="disagrees"):
        runner.verified_source_manifest(
            [{"source_file": "original.md", "staged_file": "stage.md", "staged_event_count": 2}],
            [event], correlation,
        )
    coverage = [{"source_file": "original.md", "staged_file": "stage.md", "staged_event_count": 1},
                {"source_file": "empty.md", "staged_file": "empty-stage.md", "staged_event_count": 0}]
    with pytest.raises(runner.ProvenanceError, match="disagrees"):
        runner.verified_source_manifest(coverage, [{**event, "staged_file": "wrong.md"}], correlation)
    with pytest.raises(runner.ProvenanceError, match="disagrees"):
        runner.verified_source_manifest(coverage, [event], {"report_events": []})
    manifest = runner.verified_source_manifest(coverage, [event], correlation)
    assert [(row["name"], row["event_count"]) for row in manifest["sources"]] == [
        ("original.md", 1), ("empty.md", 0),
    ]
    assert manifest["total_events"] == 1


class ManifestLinks(HTMLParser):
    def __init__(self, markdown):
        super().__init__()
        self.links = []
        self.anchors = []
        self.feed(MarkdownIt("commonmark", {"html": True}).enable("table").render(markdown))

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            attributes = dict(attrs)
            if "href" in attributes:
                self.links.append(attributes["href"])
            if "id" in attributes:
                self.anchors.append(attributes["id"])


def assert_context_route(run, source_root, expected_spans):
    summary = ManifestLinks((run / "RUN_SUMMARY.md").read_text(encoding="utf-8"))
    (manifest_link,) = [link for link in summary.links if link.endswith("/source_manifest.md")]
    manifest_path = run / manifest_link
    rendered = ManifestLinks(manifest_path.read_text(encoding="utf-8"))
    (sidecar_link,) = [link for link in rendered.links if link == source_context.SIDECAR_NAME]
    sidecar = manifest_path.parent / sidecar_link
    selectors = [link[1:] for link in rendered.links if link.startswith("#")]
    assert rendered.anchors == selectors
    assert len(selectors) == len(set(selectors)) == len(expected_spans)
    for selector in selectors:
        result = source_context.verify_selector(sidecar, selector, source_root=source_root)
        assert result["status"] == "verified"
        name = result["source_file"]
        expected, mode = expected_spans[name]
        original = (source_root / name).read_bytes()
        assert original[result["start_byte"]:result["end_byte"]] == expected
        assert result["source_sha256"] == hashlib.sha256(original).hexdigest()
        assert (result["start_line"], result["end_line"]) == (
            original[:result["start_byte"]].count(b"\n") + 1,
            original[:result["end_byte"]].count(b"\n"),
        )
        assert result["provenance"] == source_context.PROVENANCE[mode]
    return sidecar, selectors


@pytest.mark.skipif(
    not shutil.which("powershell" if sys.platform == "win32" else "pwsh"),
    reason="paired Chronicle replay requires platform PowerShell",
)
def test_paired_replay(tmp_path):
    sources = tmp_path / "sources"
    sources.mkdir()
    fixture = (FIXTURES / "md01_structure.md").read_text(encoding="utf-8").encode()
    assert hashlib.sha256(fixture).hexdigest() == FROZEN_SHA
    source = sources / "md01_structure.md"
    source.write_bytes(fixture)
    context_only = sources / "zz-context-only.md"
    context_only_bytes = b"Synthetic context without an event.\n"
    context_only.write_bytes(context_only_bytes)
    runs = {}
    old_bytes = {}
    for structural in (False, True):
        config = manifest(tmp_path, structural=structural)
        runs[structural] = []
        locator_evidence = []
        mode = STRUCTURAL_MODE if structural else "legacy-v1"
        expected_intro = fixture[:fixture.index(b"## Alpha")]
        if structural:
            expected_intro = expected_intro[len(b"---\ntitle: Synthetic Markdown\n---\n"):]

        for run_id in ("one", "two"):
            if not structural and run_id == "two":
                config["adapter"]["markdown_mode"] = "legacy-v1"
            result = runner.run_report(config, run_id=run_id)
            run = Path(result["run_dir"])
            assert all(code == 0 for code in result["exit_codes"].values()), (run / "run.log").read_text(encoding="utf-8")
            source_manifest = (run / "pipeline/appendix/source_manifest.md").read_text(encoding="utf-8")
            assert "md01_structure.md" in MarkdownIt("commonmark", {"html": True}).render(source_manifest)
            assert "zz-context-only.md | 0 | no events | [Source context]" in source_manifest
            assert "Merged Chronicle" not in source_manifest
            assert "Unassigned preamble" not in source_manifest
            assert str(sources) not in source_manifest
            assert ("legacy producer bytes unverified" in source_manifest) == (not structural)
            sidecar, selectors = assert_context_route(run, sources, {
                source.name: (expected_intro, mode), context_only.name: (context_only_bytes, mode),
            })
            locator_evidence.append((sidecar.read_bytes(), selectors, source_manifest))
            runs[structural].append(run)
        assert locator_evidence[0] == locator_evidence[1]
        for index_name in ("event_index.md", "theme_index.md"):
            first, second = [(run / "pipeline" / "appendix" / index_name).read_bytes()
                             for run in runs[structural]]
            assert first == second
        for name in ("event_lineage.json", "event_correlation.json"):
            first, second = [json.loads((path / name).read_text(encoding="utf-8")) for path in runs[structural]]
            assert without_run_id(first) == without_run_id(second)
        if not structural:
            old_bytes = {path: path.read_bytes() for run in runs[False] for path in run.rglob("*") if path.is_file()}
    old, new = runs[False][0], runs[True][0]
    frozen = json.loads((FIXTURES / "md01_identity_legacy.json").read_text(encoding="utf-8"))
    baseline = json.loads((old / "event_lineage.json").read_text(encoding="utf-8"))["events"]
    assert [{key: actual[key] for key in expected} for expected, actual in zip(frozen, baseline, strict=True)] == frozen
    evidence = comparison.compare(old, new, sources)
    assert evidence["structural_parser_provenance"]["distribution_version"] == version("markdown-it-py")
    for path in (new / "prepare_metrics.json", new / "event_lineage.json", new / "event_correlation.json"):
        assert json.loads(path.read_text(encoding="utf-8"))["parser_provenance"] == evidence["structural_parser_provenance"]
        assert "parser_provenance" not in json.loads((old / path.name).read_text(encoding="utf-8"))
    assert evidence == comparison.compare(old, new, sources)
    sidecar = tmp_path / "markdown_mode_comparison.json"
    compare_command = [
        sys.executable, str(ROOT / "tools/compare_markdown_modes.py"), "--legacy-run", str(old),
        "--structural-run", str(new), "--input-dir", str(sources), "--output", str(sidecar),
    ]
    subprocess.run(compare_command, check=True)
    assert json.loads(sidecar.read_text(encoding="utf-8")) == evidence
    assert subprocess.run(compare_command, capture_output=True).returncode == 1
    print("MD-01 paired replay: 4 legacy events, 2 structural events, 2 removed false headings")
    candidates = evidence["candidates"]
    assert [row["disposition"] for row in candidates] == [
        "changed_payload", "removed_fenced_heading", "removed_fenced_heading", "matched_heading", "matched_heading",
    ]
    assert [(row["legacy"]["candidate_ordinal"], row["structural"]["candidate_ordinal"])
            for row in candidates if row["structural"]] == [(1, 1), (4, 2), (5, 3)]
    for field in ("source_event_id", "report_event_id"):
        legacy_ids = {row["legacy"][field] for row in candidates if field in row["legacy"]}
        structural_ids = {row["structural"][field] for row in candidates if row["structural"] and field in row["structural"]}
        assert len(legacy_ids) == 4 and len(structural_ids) == 2 and legacy_ids.isdisjoint(structural_ids)
    assert source.read_bytes() == fixture
    assert context_only.read_bytes() == context_only_bytes
    assert all(path.read_bytes() == content for path, content in old_bytes.items())


@pytest.mark.parametrize("name", [
    "../source.md", "dir/source.md", r"dir\source.md", "/source.md", r"\\server\source.md",
    "C:source.md", "source:stream.md", "file:source.md", "%2e%2e%2fsource.md",
    "source.md.", "source.md ", "CON.md", "nul.txt.md", "AUX .md", "LPT\u00b9.md",
    "CONIN$.md", "bad\nname.md", "bad\u202ename.md",
])
def test_source_context_rejects_unsafe_names_before_access(tmp_path, monkeypatch, name):
    def unexpected_access(*args, **kwargs):
        pytest.fail("filesystem access for an unsafe basename")

    monkeypatch.setattr(Path, "resolve", unexpected_access)
    with pytest.raises(source_context.ContextUnavailable, match="unsafe_source_identity"):
        source_context.read_source(tmp_path, name)


@pytest.mark.parametrize("changes", [
    {"start_line": True}, {"start_line": "1"}, {"start_line": 1.0}, {"start_line": 0},
    {"end_line": 0}, {"start_byte": -1}, {"end_byte": 0}, {"source_sha256": "X" * 64},
    {"mode": "future"}, {"provenance": "structural-producer-accounting"}, {"extra": "field"},
])
def test_source_context_rejects_invalid_records(tmp_path, changes):
    source = SourceLines.from_bytes(b"intro\n## Heading\nBody.\n")
    locator = source_context.make_locator("notes.md", "legacy-v1", source, 0, 1)
    document = json.loads(source_context.serialize_locators([locator]))
    document["locators"][0].update(changes)
    sidecar = tmp_path / source_context.SIDECAR_NAME
    sidecar.write_text(json.dumps(document), encoding="utf-8")
    assert source_context.verify_selector(sidecar, locator.selector, source_root=tmp_path) == {
        "status": "unavailable", "reason": "invalid_locator",
    }


def test_source_context_bindings_and_relocation(tmp_path):
    source_root = tmp_path / "sources"
    source_root.mkdir()
    original = "Pre\u00e1mble\r\n## Heading\r\nBody.\r\n".encode()
    source_file = source_root / "notes.md"
    source_file.write_bytes(original)
    source = SourceLines.from_bytes(original)
    locator = source_context.make_locator(source_file.name, "legacy-v1", source, 0, 1)
    serialized = source_context.serialize_locators([locator])
    sidecar = tmp_path / source_context.SIDECAR_NAME
    sidecar.write_text(serialized, encoding="utf-8")

    def verify(selector=locator.selector, root=source_root):
        return source_context.verify_selector(sidecar, selector, source_root=root)

    verified = verify()
    assert verified["status"] == "verified"
    assert verified["end_byte"] == original.index(b"##")
    assert verified["end_line"] == 1
    assert "Pre" not in serialized and str(source_root) not in serialized
    cli = [sys.executable, "-m", "wordpipe.chronicle.source_context", str(sidecar), locator.selector]
    result = subprocess.run([*cli, "--source-root", str(source_root)], cwd=ROOT, capture_output=True, check=True)
    assert json.loads(result.stdout) == verified
    assert subprocess.run(cli, cwd=ROOT, capture_output=True).returncode == 2

    copied = shutil.copytree(source_root, tmp_path / "relocated")
    moved = tmp_path / "report"
    moved.mkdir()
    moved_sidecar = Path(shutil.copyfile(sidecar, moved / sidecar.name))
    assert source_context.verify_selector(moved_sidecar, locator.selector, source_root=copied) == verified
    assert verify(root=moved)["reason"] == "source_unavailable"
    for changed in (original.replace(b"Pre", b"Tre"), original.replace(b"Body", b"Data")):
        source_file.write_bytes(changed)
        assert verify()["reason"] == "source_digest_mismatch"
    source_file.unlink()
    assert verify()["reason"] == "source_unavailable"

    source_file.write_bytes(original)
    for change, reason in [
        ({"$schema": "source-context-v2"}, "unsupported_sidecar"),
        ({"locators": []}, "selector_unavailable"),
    ]:
        document = json.loads(serialized)
        document.update(change)
        sidecar.write_text(json.dumps(document), encoding="utf-8")
        assert verify()["reason"] == reason
    document = json.loads(serialized)
    record = document["locators"][0]
    document["locators"].append(dict(record))
    sidecar.write_text(json.dumps(document), encoding="utf-8")
    assert verify()["reason"] == "ambiguous_locator"
    alias = source_context.make_locator("NOTES.md", "legacy-v1", source, 0, 1)
    document["locators"][1] = json.loads(source_context.serialize_locators([alias]))["locators"][0]
    sidecar.write_text(json.dumps(document), encoding="utf-8")
    assert verify()["reason"] == "ambiguous_locator"

    document["locators"].pop()
    record.update(source.span(2, 3))  # Valid body coordinates under the report's original selector.
    sidecar.write_text(json.dumps(document), encoding="utf-8")
    assert verify()["reason"] == "selector_mismatch"
    for invalid_span in ({"start_byte": 1}, {"end_line": 100}, {"end_byte": 100}):
        record = {**json.loads(serialized)["locators"][0], **invalid_span}
        record["selector"] = source_context._selector(record)
        document["locators"] = [record]
        sidecar.write_text(json.dumps(document), encoding="utf-8")
        assert verify(selector=record["selector"])["reason"] == "source_coordinates_mismatch"
    sidecar.write_text('{"$schema":"a","$schema":"source-context-v1","locators":[]}', encoding="utf-8")
    assert verify()["reason"] == "invalid_sidecar"


def test_source_context_aliases_do_not_read_sources(tmp_path, monkeypatch):
    outside = tmp_path / "outside.md"
    outside.write_bytes(b"Private fixture")
    root = tmp_path / "sources"
    root.mkdir()
    (root / "Notes.md").write_bytes(b"Notes")
    try:
        (root / "outside.md").symlink_to(outside)
    except (OSError, NotImplementedError):
        pass  # Windows runners may lack symlink privileges.

    def forbid_read(*args):
        pytest.fail("an alias must not read the source")

    monkeypatch.setattr(Path, "read_bytes", forbid_read)
    with pytest.raises(source_context.ContextUnavailable, match="ambiguous_source_identity"):
        source_context.read_source(root, "notes.md")
    if (root / "outside.md").is_symlink():
        with pytest.raises(source_context.ContextUnavailable, match="unsafe_source_identity"):
            source_context.read_source(root, "outside.md")


@pytest.mark.parametrize("mode", ["legacy-v1", STRUCTURAL_MODE])
def test_context_publication_boundaries_and_unavailable_sources(tmp_path, mode):
    sources = tmp_path / "sources"
    sources.mkdir()
    source_name = "[label](https-example.md).md"
    source = sources / source_name
    frontmatter = b"---\r\nscope: synthetic\r\n---\r\n"
    intro = "Introducci\u00f3n privada\r\n\r\n".encode()
    original = frontmatter + intro + b"## Empty\r\n\r\n## Event 2025-01-01\r\nBody.\r\n"
    source.write_bytes(original)
    zero = b"Preamble with zero candidates.\n"
    (sources / "zero.md").write_bytes(zero)
    (sources / "blank.md").write_bytes(b"\r\n \r\n")
    run = tmp_path / "run"
    run.mkdir()
    metrics_file = run / "prepare_metrics.json"
    metrics = adapter.prepare(sources, run / "staged_input", metrics_file, markdown_mode=mode)
    lineage = runner.validate_and_finalize_event_lineage(
        metrics, metrics_file, topic="md01_synthetic", run_id="run",
        require_event_lineage=True, markdown_mode=mode,
    )
    (event,) = lineage["events"]
    assert event["candidate_ordinal"] == 2
    event["report_event_id"] = "synthetic-join"
    correlation = {"report_events": [{"report_event_id": "synthetic-join",
                                      "source_event_ids": [event["source_event_id"]]}]}
    config = manifest(tmp_path, structural=mode == STRUCTURAL_MODE)
    def publish():
        fresh_run = tmp_path / f"publish-{len(list(tmp_path.glob('publish-*')))}"
        shutil.copytree(run / "staged_input", fresh_run / "staged_input")
        runner.publish_generic_source_manifest(fresh_run, config, metrics, lineage, correlation, mode, (2,))
        return fresh_run / "pipeline" / "appendix"

    appendix = publish()
    sidecar = appendix / source_context.SIDECAR_NAME
    rendered_markdown = (appendix / "source_manifest.md").read_text(encoding="utf-8")
    rendered = ManifestLinks(rendered_markdown)
    assert rendered.links == [*(f"#{anchor}" for anchor in rendered.anchors), sidecar.name]
    assert len(rendered.anchors) == 2
    assert "blank.md | 0 | no events | None" in rendered_markdown
    assert "zero.md | 0 | no events | [Source context]" in rendered_markdown
    assert "Preamble with zero candidates" not in rendered_markdown
    assert "Introducci" not in rendered_markdown and "scope: synthetic" not in rendered_markdown
    expected = intro if mode == STRUCTURAL_MODE else frontmatter + intro
    for anchor in rendered.anchors:
        result = source_context.verify_selector(sidecar, anchor, source_root=sources)
        assert result["status"] == "verified"
        if result["source_file"] == source_name:
            assert original[result["start_byte"]:result["end_byte"]] == expected
            assert (result["start_line"], result["end_line"]) == ((4 if mode == STRUCTURAL_MODE else 1), 5)
        else:
            assert result["source_file"] == "zero.md"
            assert (result["start_byte"], result["end_byte"]) == (0, len(zero))
    def publish_manifest():
        return (publish() / "source_manifest.md").read_text(encoding="utf-8")

    source.unlink()
    updated = publish_manifest()
    assert "Unavailable (source_unavailable)" in updated
    assert len(ManifestLinks(updated).anchors) == 1

    source.write_bytes(original)
    if mode == STRUCTURAL_MODE:
        accounting = lineage["source_accounting"]
        producer = next(row for row in accounting if row["source_file"] == source.name)
        accounting.append(producer)
        updated = publish_manifest()
        assert "Unavailable (invalid_source_accounting)" in updated
        accounting.pop()
        preamble = next(span for span in producer["spans"] if span["kind"] == "preamble")
        preamble.update(start_line=6, end_line=6)
        assert "Unavailable (invalid_source_accounting)" in publish_manifest()
        lineage["parser_provenance"]["distribution_version"] = "0.0.1"
        assert "Unavailable (incompatible_parser_provenance)" in publish_manifest()
    else:
        # A new report-time snapshot can verify changed excluded bytes when projection agrees.
        source.write_bytes(original.replace(b"privada", b"altered"))
        assert len(ManifestLinks(publish_manifest()).anchors) == 2
        staged = run / "staged_input" / event["staged_file"]
        staged.write_text(staged.read_text(encoding="utf-8").replace("Body.", "Changed."), encoding="utf-8")
        updated = publish_manifest()
        assert "Unavailable (projection_unavailable)" in updated
        assert len(ManifestLinks(updated).anchors) == 1
