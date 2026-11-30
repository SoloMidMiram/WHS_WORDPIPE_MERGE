import json
import os
from pathlib import Path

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
    assert meter.main(args + ["inventory", str(EX / "guidance.txt")]) == 0
    assert json.loads(capsys.readouterr().out) == json.loads((EX / "inventory.json").read_bytes())
    assert record(setup) == 0
    assert record(setup) == 2
    actual = report(setup)
    assert actual == json.loads((EX / "report.json").read_bytes())["groups"][0]
    assert actual["retrieved"] == dict(events=3, unique_bytes=15, cumulative_bytes=30, overlap_bytes=15,
                                       repeat_fetches=1, missing_attempts=0)
    assert actual["total_tokens_per_accepted"] == 250
    assert (store / "report.txt").read_text() == (EX / "report.txt").read_text()
    before = (store / "report.json").read_bytes()
    report(setup)
    assert (store / "report.json").read_bytes() == before


def test_profile_binding(setup, monkeypatch, tmp_path):
    store, args, row = setup
    monkeypatch.setattr(meter, "ROOT", tmp_path)
    file = tmp_path / "guide"
    file.write_bytes(b"a")
    identity = meter.inventory([file])
    file.write_bytes(b"b")
    assert meter.inventory([file]) != identity
    profile = next(store.glob("profile-*"))
    profile.write_bytes(meter.encoded(identity))
    assert record(setup) == 2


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
    assert report(setup)["total_tokens_per_accepted"] is None


@pytest.mark.parametrize("change", ["unknown", "extra", "range", "boolean", "terminal", "open", "negative"])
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
