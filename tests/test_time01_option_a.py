"""One bounded comparison against the accepted private freeze."""
import base64
import hashlib
import json
import lzma
import os
import re

import pytest
from pathlib import Path

from time01_option_a.review_harness import canonical, digest, evaluate_case, run


def check_history(gold):
    proof=Path(os.environ["TIME01_C24_PROOF"])
    observations=(proof/"observations.json").read_bytes()
    assert digest(observations)==gold["observations_sha256"]
    header=f"blob {len(observations)}\0".encode()
    assert hashlib.sha1(header+observations).hexdigest()==gold["observations_blob"]
    assert json.loads(observations)["identity"]==gold["exact_identity_rows"]
    for name in ("base.ls-tree","candidate.ls-tree"):
        assert (proof/name).read_text(encoding="utf-8-sig").splitlines()==gold["pinned_entries"]
    ledger=Path(os.environ["TIME01_LEDGER"]).read_bytes()
    binding=gold["assigned_date_handoff"]
    assert len(ledger)==binding["bytes"] and digest(ledger)==binding["sha256"]
    records=json.loads(ledger)
    assert len(records)==binding["rows"]
    assert all(r["ordering_date"]==binding["ordering_date"] and r["incident_date"]=="unknown"
               and r["source_event_id"] and r["source_locator"] for r in records)


def test_frozen_option_a():
    names = ("TIME01_SCRATCH", "TIME01_CANDIDATE", "TIME01_LEDGER", "TIME01_C24_PROOF")
    if not any(k.startswith("TIME01_") for k in os.environ):
        pytest.skip("private TIME-01 qualification requires explicit inputs")
    if not all(os.environ.get(name) for name in names):
        pytest.fail("incomplete TIME-01 qualification environment")
    if not re.fullmatch("[0-9a-f]{40}", os.environ["TIME01_CANDIDATE"]):
        pytest.fail("invalid candidate commit")
    if not Path(os.environ["TIME01_LEDGER"]).is_file() or not Path(os.environ["TIME01_C24_PROOF"]).is_dir():
        pytest.fail("missing historical proof input")
    root=Path(os.environ["TIME01_SCRATCH"])
    root.mkdir()
    path=Path(__file__).with_name("time01_option_a")/"fixtures.json"
    fixture=path.read_bytes().replace(b"\r\n",b"\n")
    fingerprint=digest(fixture)
    assert fingerprint=="5fc8cd6a7831550da215e7c02b231aefb15eaae5b346acd44481fc493136ac59" and len(fixture)<=16384
    envelope=json.loads(fixture)
    decoder=lzma.LZMADecompressor()
    bundle=decoder.decompress(base64.b85decode(envelope["payload"]),max_length=262145)
    assert decoder.eof and not decoder.unused_data and len(bundle)<=262144 and digest(bundle)==envelope["payload_sha256"]
    first,*chunks=bundle.splitlines(keepends=True)
    index=json.loads(first)
    vectors={}
    for (name,expected),chunk in zip(index["shards"].items(),chunks,strict=True):
        assert len(chunk)<=16384 and digest(chunk)==expected
        data=json.loads(chunk)
        if name=="adapter-policies.json":
            policies=data["configured_by_sha256"]
        else:
            for v in data:
                assert v["id"] not in vectors
                vectors[v["id"]]=v
    assert len(vectors)==45 and set(vectors)==set(index["vectors"])
    for label in index["vectors"]:
        row=dict(vectors[label])
        expected=row.pop("gold")
        terminal=row.pop("terminal")
        assert digest(canonical(dict(gold=expected,terminal=terminal)))==row["expectation_sha256"]
        if "golden" in row:
            check_history(row.pop("golden"))
        scratch=root/label
        scratch.mkdir()
        bindings=dict(base=index["base"],candidate=os.environ["TIME01_CANDIDATE"],fixture=fingerprint,
                      expectation=row["expectation_sha256"])
        if "--date-override" in row["argv"]:
            request=dict(argv=row["argv"],policy=row["policy"],snapshot=row["snapshot_digest"])
            bindings["override_request"]=digest(canonical(request))
            assert bindings["override_request"]==index["override_request_binding"]["expected_by_vector"][label]
        prior=(row["fault"] or {}).get("prior_file",{})
        for name,value in prior.items():
            (scratch/name).write_bytes(value.encode())
        before=canonical(row)
        actual,status=run(row,policies[row["policy"]],scratch,bindings)
        assert canonical(row)==before
        assert actual==expected,label
        assert status==terminal,label
        assert all(o["publication_eligible"] is False for o in actual)
        repeated, comparison = evaluate_case(json.loads(before), json.loads(canonical(policies[row["policy"]])))
        assert repeated == actual, label
        if status["receipt_count"]:
            assert comparison == status, label
        for name,value in prior.items():
            assert (scratch/name).read_bytes()==value.encode()
        assert sorted(p.name for p in scratch.iterdir())==sorted([*prior]+(["receipt.json"] if status["receipt_count"] else []))
        if status["receipt_count"]:
            receipt=json.loads((scratch/"receipt.json").read_bytes())
            assert receipt["terminal"]==terminal and receipt["outcomes"]==expected and receipt["bindings"]==bindings
