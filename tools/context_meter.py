"""Offline engineering guidance meter. See docs/engineering/CONTEXT_METER_V1.md."""
from contextlib import contextmanager
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
COUNTERS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")
CLASSES = ("routine", "evidence", "merge")
OUTCOMES = ("accepted", "failed", "abandoned")
MODELS = ("gpt-5", "gpt-5-codex", "gpt-5.1-codex", "gpt-5.2", "gpt-6", "gpt-6.2-sol", "gpt-6.2-astra")
SAFEGUARDS = ("correctness", "provenance", "security", "preservation", "regression", "acceptance")
ATTEMPT_METRICS = ("reviews", "broad_scans", "avoidable_iterations")
ORIGINS = ("attached", "retrieved")
UTILITIES = ("necessary", "avoidable", "unknown")
PROVENANCES = ("instrumented", "human_record", "agent_self_report", "retrospective_inference", "unknown")


class Invalid(ValueError):
    pass


def check(condition, message):
    if not condition:
        raise Invalid(message)


def keys(value, names):
    check(isinstance(value, dict) and set(value) == set(names.split()), "unexpected or missing fields")


def number(value):
    check(type(value) is int and value >= 0, "expected nonnegative integer")
    return value


def hex_id(value, length):
    check(isinstance(value, str) and re.fullmatch("[a-f0-9]{%d}" % length, value), "invalid identifier")


def pairs(items):
    result = dict(items)
    check(len(result) == len(items), "duplicate JSON key")
    return result


def decode(data):
    return json.loads(data, object_pairs_hook=pairs)


def encoded(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def safe_directory(directory):
    directory = Path(directory).resolve()
    for parent in (directory, *directory.parents):
        check(parent != ROOT and parent.name.lower() != ".git" and not (parent / ".git").exists()
              and not ((parent / "HEAD").exists() and (parent / "objects").is_dir()), "repository output forbidden")
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def read_local(directory, name):
    path = directory / name
    check(path.resolve() == path and path.stat().st_nlink == 1, "linked input forbidden")
    return decode(path.read_bytes())


def publish(directory, name, data, immutable=False):
    # A fully closed temp file is visible before publication. Competing inserts
    # race on an exclusive hard link, never on a partially written receipt.
    dest = directory / name
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as stream:
        temp = Path(stream.name)
    try:
        temp.write_bytes(data)
        if immutable:
            os.link(temp, dest)
        else:
            os.replace(temp, dest)
    finally:
        temp.unlink(missing_ok=True)


def git_bytes(*args):
    result = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True)
    check(result.returncode == 0, "checkout comparison unavailable")
    return result.stdout


def file_metrics(content):
    try:
        words = len(content.decode("utf-8").split())
    except UnicodeDecodeError:
        words = None
    return {"sha256": digest(content), "bytes": len(content), "utf8_words": words}


def inventory(files):
    revision = git_bytes("rev-parse", "--verify", "HEAD^{commit}").decode("ascii").strip()
    hex_id(revision, 40)
    entries = {}
    comparisons = {}
    for filename in files:
        path = Path(filename).resolve(strict=True)
        check(path.is_relative_to(ROOT) and path.is_file(), "select repository guidance")
        relative = path.relative_to(ROOT).as_posix()
        locator = digest(relative.encode())
        check(locator not in entries, "duplicate guidance")
        content = path.read_bytes()
        working = file_metrics(content)
        entries[locator] = {key: working[key] for key in ("sha256", "bytes")}
        committed = None
        tree = git_bytes("ls-tree", "-z", revision, "--", f":(literal){relative}")
        comparison = "absent_at_head"
        if tree:
            mode, kind, object_id = tree.split(b"\t", 1)[0].split()
            comparison = "non_regular_at_head"
            if kind == b"blob" and mode in (b"100644", b"100755"):
                committed = file_metrics(git_bytes("cat-file", "blob", object_id.decode("ascii")))
                comparison = "same_bytes" if working["sha256"] == committed["sha256"] else "different_bytes"
        comparisons[locator] = dict(working_tree=working, committed=committed, comparison=comparison)
    profile = {"version": 1, "entries": entries}
    return profile, {"revision": revision, "entries": comparisons}


def token_counts(value, partial=False):
    keys(value, " ".join(COUNTERS))
    for field in COUNTERS:
        if value[field] is not None or not partial:
            number(value[field])
    for subset, whole in (("cached_input_tokens", "input_tokens"), ("reasoning_output_tokens", "output_tokens")):
        if None not in (value[subset], value[whole]):
            check(value[subset] <= value[whole], "inconsistent token counters")


def telemetry(path, start, end):
    """1-based selected lines: preceding token snapshot, one complete turn."""
    check(1 <= start < end and end-start <= 100000, "invalid telemetry boundary")
    previous = None
    turn = None
    calls = 0
    prior_closed = False
    total = dict.fromkeys(COUNTERS, 0)
    source = Path(path).resolve(strict=True)
    check(not source.as_posix().startswith("//") and source.is_file(), "select a local regular log file")
    with source.open("rb") as stream:
        for index in range(1, end+1):
            line = stream.readline(8*1024*1024+1)
            check(line and len(line) <= 8*1024*1024, "missing or oversized telemetry line")
            if index < start:
                continue
            row = decode(line)
            check(row.get("type") != "session_meta", "cross-session boundary")
            payload = row.get("payload")
            if row.get("type") != "event_msg":
                check(start < index < end, "missing boundary")
                continue
            kind = payload.get("type")
            kind = {"turn_started": "task_started", "turn_complete": "task_complete"}.get(kind, kind)
            if index == end:
                check(kind in ("task_complete", "turn_aborted") and turn and turn == payload.get("turn_id") and calls,
                      "incomplete turn")
                return dict(total, calls=None, source="codex_delta", boundary=[digest(turn.encode())])
            if index == start:
                check(kind == "token_count", "missing preceding cumulative snapshot")
            elif kind == "task_started":
                check(turn is None and isinstance(payload.get("turn_id"), str) and payload["turn_id"],
                      "ambiguous turn start")
                turn = payload["turn_id"]
                continue
            elif kind in ("task_complete", "turn_aborted") and turn is None and not prior_closed:
                prior_closed = True
                continue
            elif kind in ("task_complete", "turn_aborted"):
                raise Invalid("unexpected terminal event")
            elif kind != "token_count":
                continue
            info = payload["info"]
            current = {}
            for key in ("total_token_usage", "last_token_usage"):
                raw = info[key]
                counts = {field: raw[field] for field in COUNTERS}
                token_counts(counts)
                check(number(raw["total_tokens"]) == counts["input_tokens"] + counts["output_tokens"],
                      "unsupported total semantics")
                current[key] = counts
            cumulative = current["total_token_usage"]
            check(all(cumulative[k] >= current["last_token_usage"][k] for k in COUNTERS),
                  "last usage exceeds cumulative usage")
            if previous is not None:
                delta = {field: cumulative[field]-previous[field] for field in COUNTERS}
                check(turn and delta == current["last_token_usage"] and any(delta.values()),
                      "reset, duplicate or missing usage event")
                calls += 1
                for field in COUNTERS:
                    total[field] += delta[field]
            previous = cumulative
    raise Invalid("truncated telemetry")


def validate(receipt, profile):
    keys(receipt, "version task_id task_class revision base profile scope model cache verdict safeguards attempts unresolved report_words report_chars")
    version = receipt["version"]
    check(type(version) is int and version in (1, 2), "unsupported receipt")
    for field, size in (("task_id", 32), ("scope", 64), ("revision", 40), ("base", 40), ("profile", 64)):
        hex_id(receipt[field], size)
    check(receipt["profile"] == digest(encoded(profile)), "profile digest mismatch")
    check(receipt["task_class"] in CLASSES and receipt["verdict"] in OUTCOMES, "invalid task")
    if receipt["model"] not in (*MODELS, None):
        hex_id(receipt["model"], 64)
    check(receipt["cache"] in ("warm", "cold", "mixed", None), "unsupported cache condition")
    for field in ("report_words", "report_chars"):
        if receipt[field] is not None:
            number(receipt[field])
    keys(receipt["safeguards"], " ".join(SAFEGUARDS))
    for pair in receipt["safeguards"].values():
        check(pair in (["yes", "pass"], ["yes", "fail"], ["yes", "unknown"],
                       ["no", "inapplicable"], ["unknown", "unknown"]), "invalid safeguard")
        if receipt["verdict"] == "accepted":
            check(pair[1] in ("pass", "inapplicable"), "acceptance coverage incomplete")
    check(isinstance(receipt["unresolved"], list), "missing unresolved evidence list")
    for reference in receipt["unresolved"]:
        hex_id(reference, 64)
    attempts = receipt["attempts"]
    check(isinstance(attempts, list) and attempts, "missing attempts")
    for i, attempt in enumerate(attempts):
        keys(attempt, "outcome failure reviews broad_scans avoidable_iterations coverage events usage")
        check(attempt["outcome"] in OUTCOMES and (i == len(attempts)-1 or attempt["outcome"] != "accepted"),
              "invalid attempt sequence")
        check(attempt["failure"] in ("validation", "timeout", "cancelled", "review", "other", "unknown", None)
              and (attempt["failure"] is None) == (attempt["outcome"] == "accepted"), "missing failure classification")
        for field in ATTEMPT_METRICS:
            if attempt[field] is not None:
                number(attempt[field])
        usage = attempt["usage"]
        if usage is not None:
            keys(usage, "source calls boundary " + " ".join(COUNTERS))
            check(usage["source"] in ("aggregate", "codex_delta"), "unsupported usage source")
            if usage["source"] == "codex_delta":
                check(isinstance(usage["boundary"], list) and usage["boundary"], "missing telemetry boundaries")
                for identity in usage["boundary"]:
                    hex_id(identity, 64)
            else:
                check(usage["boundary"] is None, "unexpected telemetry boundary")
            if usage["calls"] is not None:
                number(usage["calls"])
            token_counts({key: usage[key] for key in COUNTERS}, partial=usage["source"] == "aggregate")
        keys(attempt["coverage"], " ".join(ORIGINS))
        check(all(type(v) is bool for v in attempt["coverage"].values()), "invalid coverage flags")
        events = attempt["events"]
        if events is None:
            check(not any(attempt["coverage"].values()), "missing events marked complete")
            continue
        check(isinstance(events, list), "invalid events")
        for event in events:
            fields = "locator start end decision origin utility"
            keys(event, fields if version == 1 else fields + " provenance")
            hex_id(event["locator"], 64)
            entry = profile["entries"][event["locator"]]
            check(number(event["start"]) < number(event["end"]) <= entry["bytes"], "invalid byte interval")
            number(event["decision"])
            check(event["origin"] in ORIGINS and event["utility"] in UTILITIES, "invalid retrieval")
            check(event.get("provenance", "unknown") in PROVENANCES, "invalid observation provenance")
    check(receipt["verdict"] == attempts[-1]["outcome"], "terminal verdict mismatch")


def coverage(events):
    intervals = {}
    seen = set()
    repeated = cumulative = unique = 0
    for e in events:
        start, end = e["start"], e["end"]
        intervals.setdefault(e["locator"], []).append((start, end))
        identity = (e["locator"], start, end, e["decision"])
        repeated += identity in seen
        seen.add(identity)
        cumulative += end-start
    for ranges in intervals.values():
        previous = 0
        for start, end in sorted(ranges):
            unique += max(0, end-max(previous, start))
            previous = max(previous, end)
    return dict(events=len(events), cumulative_bytes=cumulative, unique_bytes=unique, overlap_bytes=cumulative-unique,
                repeat_fetches=repeated)


def retrieval_summary(task_events, missing):
    measured = [coverage(events) for events in task_events]
    result = {key: sum(m[key] for m in measured) if measured else None for key in coverage([])}
    result["missing_attempts"] = missing
    for field, choices in (("utility", UTILITIES), ("provenance", PROVENANCES)):
        breakdown = {choice: dict(events=0, cumulative_bytes=0) for choice in choices}
        for events in task_events:
            for event in events:
                counts = breakdown[event.get(field, "unknown")]
                counts["events"] += 1
                counts["cumulative_bytes"] += event["end"] - event["start"]
        result[field] = breakdown if measured else {
            choice: dict(events=None, cumulative_bytes=None) for choice in choices
        }
    return result


def retrieval_by_origin(rows, origin, sources):
    measured = []
    source_events = {locator: [] for locator in sources}
    missing = 0
    for row in rows:
        attempts = row["attempts"]
        incomplete = sum(not a["coverage"][origin] for a in attempts)
        missing += incomplete
        events = [event for a in attempts for event in (a["events"] or []) if event["origin"] == origin]
        if events or incomplete < len(attempts):
            measured.append(events)
        by_source = {}
        for event in events:
            by_source.setdefault(event["locator"], []).append(event)
        for locator in sources:
            if locator in by_source or incomplete < len(attempts):
                source_events[locator].append(by_source.get(locator, []))
    for locator, events in source_events.items():
        sources[locator][origin] = retrieval_summary(events, missing)
    return retrieval_summary(measured, missing)


def safeguard_summary(rows, category):
    pairs = [row["safeguards"][category] for row in rows]
    completed = pairs.count(["yes", "pass"])
    missed = pairs.count(["yes", "fail"])
    known = completed + missed
    return dict(applicable=completed + missed + pairs.count(["yes", "unknown"]),
                not_applicable=pairs.count(["no", "inapplicable"]),
                unknown_applicability=pairs.count(["unknown", "unknown"]),
                completed=completed, missed=missed,
                unknown_compliance=sum(compliance == "unknown" for _, compliance in pairs),
                known_outcomes=known, compliance_rate=completed / known if known else None)


def summary(rows, entries):
    attempts = [a for r in rows for a in r["attempts"]]
    accepted = sum(r["verdict"] == "accepted" for r in rows)
    result = dict(tasks=len(rows), accepted=accepted, attempts=len(attempts), retries=len(attempts)-len(rows),
                  acceptance_rate=accepted/len(rows) if rows else None)
    def metric(values):
        known = [v for v in values if v is not None]
        return {"observed_sum": sum(known) if known else None, "missing": len(values)-len(known)}
    for field in (*COUNTERS, "calls", "uncached_input_tokens"):
        values = []
        for a in attempts:
            u = a["usage"]
            if u is None:
                values.append(None)
            elif field == "uncached_input_tokens":
                values.append(None if None in (u["input_tokens"], u["cached_input_tokens"])
                              else u["input_tokens"]-u["cached_input_tokens"])
            else:
                values.append(u[field])
        result[field] = metric(values)
    for field in ATTEMPT_METRICS:
        result[field] = metric([a[field] for a in attempts])
    for field in ("report_chars", "report_words"):
        result[field] = metric([r[field] for r in rows])
    result["failure_counts"] = {}
    for a in attempts:
        if a["failure"]:
            key = a["failure"]
            result["failure_counts"][key] = result["failure_counts"].get(key, 0)+1
    result["safeguards"] = {category: safeguard_summary(rows, category) for category in SAFEGUARDS}
    sources = {locator: {"available_bytes_per_task": entry["bytes"]} for locator, entry in entries.items()}
    for origin in ORIGINS:
        result[origin] = retrieval_by_origin(rows, origin, sources)
    result["sources"] = sources
    for field in ("input_tokens", "uncached_input_tokens"):
        result[field+"_per_accepted"] = (result[field]["observed_sum"]/accepted
                                        if accepted and not result[field]["missing"] else None)
    for name, field in (("total_tokens_per_accepted", "input_tokens"), ("uncached_plus_output_per_accepted", "uncached_input_tokens")):
        result[name] = ((result[field]["observed_sum"]+result["output_tokens"]["observed_sum"])/accepted
                        if accepted and not (result[field]["missing"] or result["output_tokens"]["missing"]) else None)
    return result


@contextmanager
def store_lock(directory):
    lock = directory / ".meter.lock"
    handle = lock.open("xb")
    try:
        yield
    finally:
        handle.close()
        lock.unlink()


def boundaries(row):
    return [identity for a in row["attempts"] if a["usage"] for identity in (a["usage"]["boundary"] or [])]


def run(args):
    directory = safe_directory(args.store)
    with store_lock(directory):
        return operate(args, directory)


def operate(args, directory):
    if args.command == "inventory":
        profile, checkout = inventory(args.files)
        identity = digest(encoded(profile))
        publish(directory, "profile-"+identity+".json", encoded(profile))
        return {"profile": identity, **profile, "checkout": checkout}
    def profile_for(row):
        identity = row["profile"]
        hex_id(identity, 64)
        profile = read_local(directory, "profile-"+identity+".json")
        keys(profile, "version entries")
        check(type(profile["version"]) is int and profile["version"] == 1 and profile["entries"], "invalid inventory")
        for locator, entry in profile["entries"].items():
            hex_id(locator, 64)
            keys(entry, "sha256 bytes")
            hex_id(entry["sha256"], 64)
            number(entry["bytes"])
        return profile
    if args.command == "record":
        row = decode(Path(args.receipt).read_bytes())
        check(not boundaries(row), "supply imported telemetry through explicit boundaries")
        for path, start, end, attempt in args.telemetry or []:
            index = int(attempt)-1
            check(0 <= index < len(row["attempts"]), "invalid target attempt")
            usage = telemetry(path, int(start), int(end))
            previous = row["attempts"][index]["usage"]
            if previous is None:
                row["attempts"][index]["usage"] = usage
            else:
                check(previous["source"] == "codex_delta", "attempt already has supplied usage")
                previous["boundary"].extend(usage["boundary"])
                for field in COUNTERS:
                    previous[field] += usage[field]
        validate(row, profile_for(row))
        claimed = boundaries(row)
        if claimed:
            for existing in directory.glob("task-*.jsonl"):
                claimed.extend(boundaries(read_local(directory, existing.name)))
            check(len(set(claimed)) == len(claimed), "duplicate telemetry boundary")
        publish(directory, "task-"+row["task_id"]+".jsonl", encoded(row), immutable=True)
        return {"recorded": row["task_id"]}
    groups = {}
    observed = set()
    for path in sorted(directory.glob("task-*.jsonl")):
        row = read_local(directory, path.name)
        validate(row, profile_for(row))
        check(path.name == "task-"+row["task_id"]+".jsonl", "receipt identity mismatch")
        for identity in boundaries(row):
            check(identity not in observed, "duplicate telemetry boundary")
            observed.add(identity)
        group = tuple(row[key] for key in ("task_class", "scope", "profile", "model", "cache"))
        groups.setdefault(group, []).append(row)
    reports = []
    lines = []
    for group, rows in groups.items():
        report = dict(zip(("task_class", "scope", "profile", "model", "cache"), group))
        profile = profile_for(rows[0])
        report["available_bytes"] = sum(e["bytes"] for e in profile["entries"].values())
        report.update(summary(rows, profile["entries"]))
        reports.append(report)
        report["unresolved_references"] = sum(len(r["unresolved"]) for r in rows)
        ratio = report["total_tokens_per_accepted"]
        lines.append(f"{group[0]} [{group[1][:8]}/{group[2][:8]}]: {report['accepted']}/{report['tasks']} accepted, {report['attempts']} attempts; "
                     f"tokens/accepted {ratio if ratio is not None else 'unavailable'}, "
                     f"missing usage attempts {report['input_tokens']['missing']}, "
                     f"open evidence references {report['unresolved_references']}")
    data = {"version": 2, "groups": reports}
    publish(directory, "report.json", encoded(data))
    publish(directory, "report.txt", ("\n".join(lines or ["No closed tasks."])+"\n").encode())
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("inventory").add_argument("files", nargs="+")
    record = commands.add_parser("record")
    record.add_argument("receipt")
    record.add_argument("--telemetry", nargs=4, action="append", metavar=("FILE", "FIRST", "LAST", "ATTEMPT"))
    commands.add_parser("report")
    args = parser.parse_args(argv)
    try:
        result = run(args)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError) as error:
        print(str(error) if isinstance(error, Invalid) else "invalid input or unavailable storage", file=sys.stderr)
        return 2
    print(encoded(result).decode().rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
