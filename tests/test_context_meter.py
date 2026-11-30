import json
import os
import subprocess

import pytest

from tools import context_meter as meter


EX = meter.ROOT / "docs/engineering/context_meter_examples"


@pytest.fixture
def setup(tmp_path):
    store = tmp_path / "store"
    args = ["--store", str(store)]
    assert meter.main(args + ["inventory", str(EX / "guidance.txt")]) == 0
    return store, args, json.loads((EX / "receipt.json").read_bytes())


def record(setup, *extra):
    store, args, row = setup
    source = store.parent / "source.json"
    source.write_bytes(meter.encoded(row))
    return meter.main(args + ["record", str(source), *extra])


def report(setup):
    store, args, _ = setup
    assert meter.main(args + ["report"]) == 0
    return json.loads((store / "report.json").read_bytes())["groups"][0]


def test_examples(setup, capsys):
    store, args, row = setup
    capsys.readouterr()
    assert meter.main(args + ["inventory", str(EX / "guidance.txt")]) == 0
    actual_inventory = json.loads(capsys.readouterr().out)
    expected_inventory = json.loads((EX / "inventory.json").read_bytes())
    expected_inventory["checkout"]["revision"] = meter.git_bytes("rev-parse", "HEAD").decode().strip()
    assert actual_inventory == expected_inventory
    assert record(setup) == 0
    assert record(setup) == 2
    actual = report(setup)
    assert actual == json.loads((EX / "report.json").read_bytes())["groups"][0]
    assert {key: actual["retrieved"][key] for key in meter.coverage([])} == dict(
        events=3, unique_bytes=15, cumulative_bytes=30, overlap_bytes=15, repeat_fetches=1)
    assert actual["retrieved"]["missing_attempts"] == 0
    assert actual["attached"]["missing_attempts"] == 1
    assert actual["retrieved"]["utility"] == {
        "necessary": {"events": 2, "cumulative_bytes": 20},
        "avoidable": {"events": 1, "cumulative_bytes": 10},
        "unknown": {"events": 0, "cumulative_bytes": 0},
    }
    assert actual["attached"]["utility"]["unknown"] == {"events": 1, "cumulative_bytes": 6}
    assert actual["attached"]["provenance"]["agent_self_report"]["events"] == 1
    for origin in ("instrumented", "human_record", "retrospective_inference"):
        assert actual["retrieved"]["provenance"][origin]["events"] == 1
    assert actual["total_tokens_per_accepted"] == 250
    assert (store / "report.txt").read_text() == (EX / "report.txt").read_text()
    before = (store / "report.json").read_bytes()
    report(setup)
    assert (store / "report.json").read_bytes() == before


def test_profile_binding(setup):
    store, args, row = setup
    profile = next(store.glob("profile-*"))
    modified = json.loads(profile.read_bytes())
    next(iter(modified["entries"].values()))["bytes"] += 1
    profile.write_bytes(meter.encoded(modified))
    assert record(setup) == 2


def test_inventory_checkout_identity_and_comparison(tmp_path, monkeypatch):
    monkeypatch.setattr(meter, "ROOT", tmp_path)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    guide = tmp_path / "PRIVATE-LOCATOR.txt"
    guide.write_bytes("café tea".encode())
    meter.git_bytes("add", "--", guide.name)
    commit_args = ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm")
    meter.git_bytes(*commit_args, "initial")
    profile, checkout = meter.inventory([guide])
    assert checkout["revision"] == meter.git_bytes("rev-parse", "HEAD").decode().strip()
    locator = next(iter(profile["entries"]))
    assert checkout["entries"][locator]["comparison"] == "same_bytes"
    assert checkout["entries"][locator]["working_tree"]["utf8_words"] == 2
    assert b"PRIVATE-LOCATOR" not in meter.encoded(checkout)
    guide.write_bytes("café\u2003tea and toast".encode())
    meter.git_bytes("add", "--", guide.name)
    untracked = tmp_path / "new"
    untracked.write_bytes(b"\xff")
    changed, comparison = meter.inventory([guide, untracked])
    changed_guide = comparison["entries"][locator]
    assert changed["entries"][locator] != profile["entries"][locator]
    assert changed_guide["comparison"] == "different_bytes"
    assert changed_guide["working_tree"]["utf8_words"] == 4
    assert changed_guide["committed"]["utf8_words"] == 2
    new_entry = comparison["entries"][meter.digest(b"new")]
    assert new_entry["comparison"] == "absent_at_head"
    assert new_entry["committed"] is None
    assert new_entry["working_tree"]["utf8_words"] is None
    meter.git_bytes(*commit_args, "changed")
    after, new_checkout = meter.inventory([guide, untracked])
    assert after == changed
    assert new_checkout["revision"] != comparison["revision"]
    assert new_checkout["entries"][locator]["comparison"] == "same_bytes"


def test_v1_receipt_replays_with_unknown_provenance(setup):
    store, _, row = setup
    row["version"] = 1
    for attempt in row["attempts"]:
        for event in attempt["events"]:
            del event["provenance"]
    assert record(setup) == 0
    data = report(setup)
    assert data["retrieved"]["provenance"]["unknown"] == {"events": 3, "cumulative_bytes": 30}
    assert data["attached"]["provenance"]["unknown"] == {"events": 1, "cumulative_bytes": 6}
    assert data["retrieved"]["utility"]["avoidable"]["events"] == 1
    shard = store / f"task-{row['task_id']}.jsonl"
    original = shard.read_bytes()
    row.update(version=2, task_id="3" * 32)
    for attempt in row["attempts"]:
        for event in attempt["events"]:
            event["provenance"] = "instrumented"
    assert record(setup) == 0
    mixed = report(setup)["retrieved"]
    assert mixed["provenance"]["unknown"]["events"] == 3
    assert mixed["provenance"]["instrumented"]["events"] == 3
    assert mixed["unique_bytes"] == 30
    assert mixed["repeat_fetches"] == 2
    assert shard.read_bytes() == original


def test_source_coverage_observed_zero_and_missing(setup):
    store, _, row = setup
    profile_path = next(store.glob("profile-*"))
    profile = json.loads(profile_path.read_bytes())
    other = meter.digest(b"synthetic other locator")
    profile["entries"][other] = {"bytes": 10, "sha256": meter.digest(b"0123456789")}
    row["profile"] = meter.digest(meter.encoded(profile))
    (store / f"profile-{row['profile']}.json").write_bytes(meter.encoded(profile))
    for attempt in row["attempts"]:
        attempt["coverage"]["attached"] = False
    assert record(setup) == 0
    data = report(setup)
    first = row["attempts"][0]["events"][0]["locator"]
    assert data["sources"][first]["retrieved"] == data["retrieved"]
    assert data["sources"][first]["attached"]["unique_bytes"] == 6
    second = data["sources"][other]
    assert second["available_bytes_per_task"] == 10
    assert second["retrieved"]["unique_bytes"] == 0
    assert second["retrieved"]["missing_attempts"] == 0
    assert second["attached"]["unique_bytes"] is None
    assert second["attached"]["utility"]["unknown"]["events"] is None
    assert second["attached"]["missing_attempts"] == 2


def test_missing(setup):
    _, _, row = setup
    a = row["attempts"][0]
    a.update(coverage={"attached": False, "retrieved": False}, events=None, usage=None, broad_scans=None)
    row["attempts"][1]["usage"]["cached_input_tokens"] = None
    assert record(setup) == 0
    data = report(setup)
    assert data["input_tokens"] == {"observed_sum": 120, "missing": 1}
    assert data["uncached_input_tokens"] == {"observed_sum": None, "missing": 2}
    assert data["total_tokens_per_accepted"] is None
    assert data["retrieved"]["missing_attempts"] == 1


def test_abandoned(setup):
    _, _, row = setup
    row.update(verdict="abandoned", safeguards=dict.fromkeys(meter.SAFEGUARDS, ["unknown", "unknown"]))
    row["attempts"][-1].update(outcome="abandoned", failure="cancelled")
    assert record(setup) == 0
    data = report(setup)
    assert data["total_tokens_per_accepted"] is None
    assert data["safeguards"]["provenance"]["known_outcomes"] == 0
    assert data["safeguards"]["provenance"]["compliance_rate"] is None


@pytest.mark.parametrize("change", ["unknown", "extra", "range", "boolean", "terminal", "open", "negative",
                                    "provenance", "missing_provenance"])
def test_invalid(setup, change):
    store, _, row = setup
    a = row["attempts"][0]
    if change == "unknown":
        row["safeguards"]["security"] = ["unknown", "unknown"]
    elif change == "extra":
        a["prompt"] = "PRIVATE-CANARY"
    elif change == "range":
        a["events"][0]["end"] = 999
    elif change == "boolean":
        a["reviews"] = True
    elif change == "terminal":
        row["verdict"] = "failed"
    elif change == "open":
        row.pop("verdict")
    elif change == "provenance":
        a["events"][0]["provenance"] = "PRIVATE-CANARY"
    elif change == "missing_provenance":
        a["events"][0].pop("provenance")
    else:
        a["usage"]["input_tokens"] = -1
    assert record(setup) == 2
    assert not list(store.glob("task-*"))


def token(n, last):
    def counts(v):
        return dict(input_tokens=v, cached_input_tokens=0, output_tokens=v,
                    reasoning_output_tokens=v, total_tokens=2*v)
    return dict(type="token_count", info=dict(last_usage_includes_reasoning=True, total_token_usage=counts(n), last_token_usage=counts(last)))


@pytest.mark.parametrize("case", ["valid", "duplicate", "reset", "gap", "truncated", "reasoning", "negative", "boundary", "nested"])
def test_import(setup, case, capsys):
    store, args, row = setup
    row["attempts"][0]["usage"] = None
    events = [token(10, 2), dict(type="task_started", turn_id="private-id"), token(14, 4),
              dict(type="task_complete", turn_id="private-id")]
    if case == "duplicate":
        events.insert(3, events[2])
    elif case == "reset":
        events[2] = token(1, 1)
    elif case == "gap":
        events[2] = token(15, 4)
    elif case == "negative":
        events[2] = token(-2, 4)
    elif case == "truncated":
        events.pop()
    elif case == "reasoning":
        events[2]["info"]["last_token_usage"]["reasoning_output_tokens"] = 8
    elif case == "boundary":
        events[3]["turn_id"] = "mismatch"
    elif case == "nested":
        events.insert(2, events[1])
    path = store.parent / "PRIVATE-CANARY.jsonl"
    path.write_bytes(b"".join(meter.encoded(dict(type="event_msg", payload=dict(e, content="PRIVATE-CANARY")))
                              for e in events))
    options = ["--telemetry", str(path), "1", str(len(events)), "1"]
    assert record(setup, *options) == (0 if case == "valid" else 2)
    if case == "valid":
        assert report(setup)["input_tokens"]["observed_sum"] == 124
        row["task_id"] = "2"*32
        assert record(setup, *options) == 2
    output = capsys.readouterr()
    assert "PRIVATE-CANARY" not in output.out + output.err
    assert all(b"PRIVATE-CANARY" not in p.read_bytes() and b"private-id" not in p.read_bytes() for p in store.iterdir())


def test_prohibited_destinations(tmp_path):
    assert meter.main(["--store", str(meter.ROOT / "tools"), "report"]) == 2
    (tmp_path / ".git").touch()
    assert meter.main(["--store", str(tmp_path / "sub"), "report"]) == 2
    assert not (tmp_path / "sub").exists()


def test_linked_receipt(setup):
    store, args, row = setup
    assert record(setup) == 0
    receipt = next(store.glob("task-*"))
    os.link(receipt, store.parent / "link")
    assert meter.main(args+["report"]) == 2


def test_corrupt_store(setup):
    store, args, _ = setup
    (store / "task-bad.jsonl").write_bytes(b"{")
    assert meter.main(args+["report"]) == 2



def test_mixed_cohort(setup):
    store, args, _ = setup
    assert record(setup) == 0
    assert meter.main(args + ["record", str(EX / "abandoned.json")]) == 0
    stats = report(setup)
    assert stats["acceptance_rate"] == 0.5
    assert stats["attempts"] == 3
    assert stats["failure_counts"] == {"review": 1, "timeout": 1}
    assert stats["unresolved_references"] == 1
    assert stats["total_tokens_per_accepted"] is None
    assert stats["retrieved"]["repeat_fetches"] == 1
    assert stats["retrieved"]["missing_attempts"] == 1
    assert stats["safeguards"]["correctness"] == dict(
        applicable=2, not_applicable=0, unknown_applicability=0, completed=1, missed=1,
        unknown_compliance=0, known_outcomes=2, compliance_rate=0.5)
    assert stats["safeguards"]["regression"]["applicable"] == 2
    assert stats["safeguards"]["regression"]["unknown_compliance"] == 1
    assert stats["safeguards"]["regression"]["known_outcomes"] == 1
    assert stats["safeguards"]["acceptance"]["unknown_applicability"] == 1
    assert stats["safeguards"]["acceptance"]["unknown_compliance"] == 1
    assert stats["safeguards"]["security"]["not_applicable"] == 1
    assert stats["safeguards"]["security"]["compliance_rate"] == 1


def test_lock_contention(setup):
    store, _, _ = setup
    with meter.store_lock(store):
        assert record(setup) == 2
        assert not list(store.glob("task-*"))
    assert record(setup) == 0


def test_duplicate_keys(setup):
    store, args, _ = setup
    source = store.parent / "input.json"
    source.write_bytes(b'{"version":1,"version":1}')
    assert meter.main(args + ["record", str(source)]) == 2


def test_two_review_turns(setup):
    store, _, row = setup
    row["attempts"][0]["usage"] = None
    path = store.parent / "synthetic.jsonl"
    events = [token(1, 1), dict(type="task_started", turn_id="a"), token(3, 2),
              dict(type="task_complete", turn_id="a"), dict(type="task_started", turn_id="b"),
              token(6, 3), dict(type="task_complete", turn_id="b")]
    path.write_bytes(b"".join(meter.encoded(dict(type="event_msg", payload=e)) for e in events))
    assert record(setup, "--telemetry", str(path), "1", "4", "1",
                  "--telemetry", str(path), "3", "7", "1") == 0
    stats = report(setup)
    assert stats["input_tokens"]["observed_sum"] == 125
    assert stats["calls"] == {"observed_sum": 1, "missing": 1}
