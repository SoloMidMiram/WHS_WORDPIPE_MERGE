"""Private review harness. Synthetic source names are keys in memory, never OS paths."""
import errno
import hashlib
import json
import os
import re
import unicodedata

from .evaluator import evaluate, ISO, MONTH, valid


def canonical(obj):
    return (json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))+"\n").encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def text(data, span):
    if span is None:
        return ""
    a,b=span
    if not (0<=a<=b<=len(data)):
        raise ValueError("INVALID_SPAN")
    return data[a:b].decode()


def admit(case, policy):
    snapshot=case["snapshot"]
    if digest(canonical(snapshot))!=case["snapshot_digest"] or digest(canonical(policy))!=case["policy"]:
        raise ValueError("INVALID_REGISTRY")
    seen=set()
    for entry in snapshot:
        path=entry["path"]
        if path!=unicodedata.normalize("NFC",path) or any(x in path for x in ("\\",":","\0")) or any(x in ("",".","..") or x.endswith((" ",".")) for x in path.split("/")) or path.casefold() in seen:
            raise ValueError("INVALID_PATH")
        seen.add(path.casefold())
    identities=set()
    for record in case["registry"]:
        key=(record["path"],*record["candidate"],record["ordinal"])
        if key in identities:
            raise ValueError("DUPLICATE_LOCATOR")
        identities.add(key)
    argv = case["argv"]
    override = None
    if "--date-override" in argv:
        pos = argv.index("--date-override") + 1
        if argv.count("--date-override") != 1 or pos >= len(argv):
            raise ValueError("INVALID_ORDER_OVERRIDE")
        override = argv[pos]
    default = policy["default"]
    if default is not None and (not default.get("purpose") or not default.get("value")):
        raise ValueError("INVALID_ORDER_DEFAULT")
    for value, code in ((override,"INVALID_ORDER_OVERRIDE"), ((default or {}).get("value"),"INVALID_ORDER_DEFAULT")):
        if value is None:
            continue
        if not isinstance(value, str) or not re.fullmatch(ISO,value) or not valid(value):
            raise ValueError(code)
        if policy["window"] and not policy["window"][0] <= int(value[:4]) <= policy["window"][1]:
            raise ValueError(code + ":TOPIC_YEAR_EXCLUDED")


def inside_fence(data, offset):
    """Track Markdown fences from the beginning of the verified snapshot file."""
    fence = None
    for line in data[:offset].split(b"\n")[:-1]:
        marker = re.fullmatch(rb" {0,3}(`{3,}|~{3,})(.*)", line.removesuffix(b"\r"))
        if not marker:
            continue
        run, tail = marker.groups()
        if fence is None:
            if run.startswith(b"~") or b"`" not in tail:
                fence = run
        elif run.startswith(fence) and not tail.strip(b" \t"):
            fence = None
    return fence is not None


def bind(case,record,policy):
    data = case["sources"][record["path"]].encode()
    entry = next(v for v in case["snapshot"] if v["path"] == record["path"])
    if len(data) != entry["length"] or digest(data) != entry["sha256"] or len(data) > 16384:
        return data, "", "unknown", False
    candidate = text(data, record["candidate"]).encode()
    start, end = record["candidate"]
    adapter = case["adapter"]
    if adapter != "synthetic-expression-a1" and inside_fence(data, start):
        return data, "", "unknown", False
    if adapter in {"raw-heading-a1", "insurance-commit-a1"} and (
        (start and data[start-1:start] != b"\n") or not re.match(rb"(?:\r?\n|$)", data[end:])
    ):
        return data, "", "unknown", False
    field = cue = expression = None
    role = "unknown"
    ok = True
    if adapter == "synthetic-expression-a1":
        if candidate != b"[no temporal field]":
            field = expression = [start, end]
    elif adapter == "insurance-commit-a1":
        m = re.fullmatch(rb"## (Commit) ([0-9a-f]{40}) ([^\r\n]+)", candidate)
        if not m or m[2].decode() != record["commit"]:
            return data, "", role, False
        cue = [start + n for n in m.span(1)]
        expression = field = [start + n for n in m.span(3)]
        role = "recorded"
    else:
        if start and data[start-1:start] != b"\n":
            return data, "", role, False
        if adapter == "raw-heading-a1":
            m = re.fullmatch(rb"- \*\*([^\r\n]*?) - [^\r\n]+:\*\*", candidate)
            if not m:
                return data, "", role, False
            field = [start + n for n in m.span(1)]
        else:
            levels = {"generic-legacy-a1": {2}, "generic-structural-a1": set(range(2, 7)),
                      "insurance-roadmap-a1": {2, 3, 4}, "insurance-digest-a1": {2, 3, 4}}
            heading = candidate.split(b"\n", 1)[0].removesuffix(b"\r")
            m = re.fullmatch(rb"(#+) ([^\r\n]+)", heading)
            if not m or len(m[1]) not in levels.get(adapter, ()) or len(m[1]) not in policy["levels"]:
                return data, "", role, False
            if record.get("metadata") is not None:
                low, high = record["metadata"]
                field = record["field"]
                if not field or not start + len(heading) < low <= field[0] <= field[1] <= high <= end:
                    return data, "", role, False
                if inside_fence(data, field[0]) or data[field[0]-1:field[0]] != b"\n" or not re.match(rb"(?:\r?\n|$)", data[field[1]:]):
                    return data, "", role, False
            else:
                value, sep, title = m[2].partition(b" | ")
                if not sep or not title:
                    return data, "", role, False
                field = [start + m.start(2), start + m.start(2) + len(value)]
        value = text(data, field)
        if "\n" in value or "\r" in value:
            return data, "", role, False
        label, sep, _ = value.partition(": ")
        if sep and label in policy["labels"]:
            cue = [field[0], field[0] + len(label.encode())]
            expression = [cue[1] + 2, field[1]]
            role = policy["labels"][label]
        elif adapter != "raw-heading-a1":
            return data, "", role, False
        elif value:
            expression = field
    expr = text(data, expression)
    expected = dict(candidate=[start, end], field=field, expr=expression, cue=cue,
                    absence=None if expression is not None else [start, end])
    for key, span in expected.items():
        ok &= record[key] == span
    lines = {k: [1 + data[:a].count(b"\n"), 1 + data[:max(a,b-1)].count(b"\n")]
             for k, span in expected.items() if span is not None for a,b in [span]}
    ok &= lines == record["lines"]
    parts, ends = [], []
    if expression:
        offset = expression[0]
        parts = [[offset+m.start(), offset+m.end()] for m in re.finditer(rb"[0-9]+|[A-Za-z]+", expr.encode())]
        for sep in (" to ", " or ", "\u2013"):
            if sep in expr:
                left, _, right = expr.partition(sep)
                ends = [[offset,offset+len(left.encode())],[expression[1]-len(right.encode()),expression[1]]]
    ok &= parts == record["parts"] and ends == record["ends"]
    claim=(case["fault"] or {}).get("claimed_expression",expr)
    return data,expr,role,ok and expr==claim


def field_result(case,record,i,policy):
    data,expr,role,ok=bind(case,record,policy)
    out=evaluate(expr,policy,role,verified=ok,locator=i)
    refs=record["assignments"]
    if ok and record["absence"] is not None and refs:
        precedence = ["period","file","override","default"]
        if policy["precedence"] != precedence or set(refs) - set(precedence):
            raise ValueError("INVALID_ASSIGNMENT_REFS")
        method = next(k for k in precedence if k in refs)
        ref=refs[method]
        if isinstance(ref, list):
            if len(ref) < 2 or not all(isinstance(item, dict) for item in ref):
                raise ValueError("INVALID_ASSIGNMENT_REFS")
            out.update(state="H", diagnostics=["ORDER_SELECTION_AMBIGUOUS"])
            return out
        if method in ("period","file"):
            value=text(data,ref["value"])
            field=text(data,ref["field"])
            prefix="## " if method=="period" else "File date: "
            a,b=ref["field"]
            if method == "period" and (case["adapter"] != "raw-heading-a1" or not re.fullmatch(MONTH + r" [0-9]{4}", value, re.I | re.ASCII)):
                return evaluate(expr,policy,verified=False,locator=i)
            if inside_fence(data, a) or "\n" in field or "\r" in field or field!=prefix+value or ref["value"]!=[a+len(prefix),b] or (a and data[a-1:a]!=b"\n") or not re.match(rb"(?:\r?\n|$)",data[b:]):
                return evaluate(expr,policy,verified=False,locator=i)
        elif method=="override":
            value=case["argv"][ref["argv_index"]]
            if ref["argv_index"] != case["argv"].index("--date-override")+1 or ref["utf8_span"] != [0,len(value.encode())]:
                return evaluate(expr,policy,verified=False,locator=i)
        else:
            value=text(canonical(policy),ref["value"])
            default_fragment = b'"default":' + canonical(policy["default"]).rstrip(b"\n")
            manifest = canonical(policy)
            value_offset = manifest.index(default_fragment) + default_fragment.index(b'"value":"') + 9
            if ref["value"] != [value_offset,value_offset+len(value.encode())] or ref["manifest"]!=case["policy"] or value!=policy["default"]["value"]:
                return evaluate(expr,policy,verified=False,locator=i)
        # Composite event dates cannot supply inherited ordering, even when
        # their bounds would otherwise cross or fall outside the topic window.
        decision = evaluate(value, policy, assignment=True)
        if decision["state"] == "A" and (decision["shape"] != "single" or decision["selected"] is None):
            decision.update(state="H", selected=None, diagnostics=["UNSUPPORTED_ASSIGNMENT"])
        accepted=decision["state"]=="A" and decision["selected"] is not None
        out.update(state=decision["state"],topic=decision["topic"],selected=decision["selected"],method=method if accepted else None,
                   diagnostics=["ORDER_ASSIGNED_"+method.upper()] if accepted else decision["diagnostics"])
        assignment=dict(role="assigned" if accepted else None,validation="valid" if accepted else decision["validation"],
                        selected_ref=out["method"],inspected_ref=method,reference=ref,policy_sha256=case["policy"],
                        candidate_snapshot=case["snapshot_digest"],candidate_path=record["path"],candidate_span=record["candidate"],
                        candidate_ordinal=record["ordinal"],bounds=out["selected"],occurrence=None,fallback=False)
        year=re.search(r"\b0000\b",value)
        if not accepted and year and method in ("period","file"):
            start=ref["value"][0]+len(value[:year.start()].encode())
            assignment["invalid_component"]=dict(text=year[0],component="year",span=[start,start+4],reason="outside Gregorian 0001..9999")
        out["assignment_result"]=assignment
    if "--date-override" in case["argv"] and out["method"]!="override":
        out["diagnostics"].append("ORDER_OVERRIDE_UNUSED")
    return out


def result(case, record, i, policy):
    primary = field_result(case, record, i, policy)
    if not record.get("additional_fields"):
        return primary
    claims = [primary]
    for fields in record["additional_fields"]:
        permitted = {"expr","cue","field","metadata","lines","parts","ends","absence"}
        if not set(fields) <= permitted:
            raise ValueError("INVALID_REGISTERED_FIELD")
        claims.append(field_result(case, {**record, **fields}, i, policy))
    roles = {}
    for claim in claims:
        # Supplied components are canonical for validated expressions. Retain
        # spelling for unresolved values with no canonical representation.
        value = (claim["shape"], claim["precision"], claim["supplied"] or claim["expression"])
        roles.setdefault(claim["semantic_role"], set()).add(value)
    selected = record.get("ordering_field")
    if any(c["validation"] == "unverified" for c in claims):
        reason = "SOURCE_UNVERIFIED"
    elif any(len(values) > 1 for values in roles.values()):
        reason = "CONFLICTING_DATES"
    elif selected is None and len({tuple(c["selected"]) for c in claims if c["selected"]}) > 1:
        reason = "ORDER_SELECTION_AMBIGUOUS"
    else:
        if selected is None:
            selected = next((idx for idx,c in enumerate(claims) if c["selected"]), 0)
        if type(selected) is not int or not 0 <= selected < len(claims):
            raise ValueError("INVALID_ORDERING_FIELD")
        return {**claims[selected], "claims": claims}
    return {**primary, "claims":claims, "state":"H", "method":None, "selected":None,
            "occurrence":None, "diagnostics":[reason]}


def ordering(outcomes,case):
    def key(i):
        r=case["registry"][i]
        bounds=outcomes[i]["selected"]
        return (bounds is None,bounds or [],case["snapshot_digest"],r["path"].encode(),*r["candidate"],r["ordinal"])
    return sorted((i for i,o in enumerate(outcomes) if o["state"]=="A"),key=key)


def evaluate_case(case,policy):
    outcomes=[]
    errors=[]
    try:
        admit(case,policy)
        outcomes=[result(case,r,i,policy) for i,r in enumerate(case["registry"])]
    except (ValueError,KeyError,StopIteration,OSError,TypeError,IndexError) as error:
        errors.append(str(error) or "INVALID_REGISTRY")
    view=ordering(outcomes,case)
    partial=len(view)!=len(outcomes)
    failed=bool(errors or partial and case["mode"]=="strict")
    terminal=dict(exit=int(failed),status="failure" if failed else "partial" if partial else "success",
                  receipt_count=1,counts=[sum(o["state"]==s for o in outcomes) for s in "ARH"],
                  view=None if failed else view,invocation_diagnostics=errors)
    return outcomes, terminal


def run(case, policy, scratch, bindings):
    outcomes, terminal = evaluate_case(case, policy)
    receipt=dict(profile="time01-option-a-review-v1",publication_eligible=False,bindings=bindings,
                 registry=case["registry"],mode=case["mode"],policy=case["policy"],snapshot=case["snapshot_digest"],
                 original_argv=case["argv"],outcomes=outcomes,terminal=terminal)
    encoded=canonical(receipt)
    temp = scratch / "pending"
    destination = scratch / "receipt.json"
    staged = reserved = False
    try:
        with temp.open("xb") as stream:
            staged = True
            if len(encoded) > 262144:
                raise OSError("receipt size")
            stream.write(encoded)

        # Only our empty reservation may be replaced. Readers require complete
        # JSON at the canonical path and matching invocation bindings.
        with destination.open("xb"):
            reserved = True
        if (case["fault"] or {}).get("final_write") == "EIO":
            try:
                os.link(temp, temp)
            except FileExistsError as collision:
                raise OSError(errno.EIO, "simulated receipt I/O error") from collision
        os.replace(temp, destination)
    except OSError:
        errors = ["RECEIPT_WRITE_FAILED"]
        for owned, path, failure in ((staged, temp, "RECEIPT_CLEANUP_FAILED"),
                                     (reserved, destination, "RECEIPT_ROLLBACK_FAILED")):
            if owned:
                try:
                    path.unlink()
                except OSError:
                    # Quarantine in place. The stage is never authoritative
                    # and the reservation contains zero bytes.
                    errors.append(failure)
        terminal.update(exit=1, status="missing", view=None, receipt_count=0,
                        invocation_diagnostics=errors)
    return outcomes, terminal
