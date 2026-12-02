"""Private review harness. Synthetic source names are keys in memory, never OS paths."""
import hashlib
import json
import os
import re
import unicodedata

from .evaluator import evaluate, ISO, valid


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
    for value,code in [(case["argv"][1] if "--date-override" in case["argv"] else None,"INVALID_ORDER_OVERRIDE"),((policy["default"] or {}).get("value"),"INVALID_ORDER_DEFAULT")]:
        if value is not None and (not re.fullmatch(ISO,value) or not valid(value) or policy["window"] and not policy["window"][0]<=int(value[:4])<=policy["window"][1]):
            raise ValueError(code)


def bind(case,record,policy):
    data=case["sources"][record["path"]].encode()
    entry=next(v for v in case["snapshot"] if v["path"]==record["path"])
    ok=len(data)==entry["length"] and digest(data)==entry["sha256"] and len(data)<=16384
    candidate=text(data,record["candidate"])
    expr=text(data,record["expr"])
    cue=text(data,record["cue"])
    field=text(data,record["field"])
    for key,lines in record["lines"].items():
        a,b=record[key]
        ok &= lines==[1+data[:a].count(b"\n"),1+data[:max(a,b-1)].count(b"\n")]
    for key in ("expr","field","cue","absence"):
        span=record[key]
        if span:
            ok &= record["candidate"][0]<=span[0]<=span[1]<=record["candidate"][1]
    if record["expr"]:
        offset=record["expr"][0]
        parts=[[offset+m.start(),offset+m.end()] for m in re.finditer(rb"[0-9]+|[A-Za-z]+",expr.encode())]
        ok &= parts==record["parts"] and record["field"][0]<=offset<=record["expr"][1]<=record["field"][1]
        ends=[]
        for sep in (" to "," or ","–"):
            if sep in expr:
                a,_,b=expr.partition(sep)
                ends=[[offset,offset+len(a.encode())],[record["expr"][1]-len(b.encode()),record["expr"][1]]]
        ok &= ends==record["ends"]
    role=policy["labels"].get(cue,"unknown")
    adapter=case["adapter"]
    if adapter=="synthetic-expression-a1":
        ok &= candidate==(expr or "[no temporal field]") and not cue
    elif adapter=="raw-heading-a1":
        match=re.fullmatch(r"- \*\*(.*?) - .+:\*\*",candidate)
        ok &= bool(match and match[1]==field and record["absence"]==record["candidate"])
    elif adapter=="insurance-commit-a1":
        role="recorded"
        ok &= candidate==f"## Commit {record['commit']} {expr}" and cue=="Commit" and bool(re.fullmatch("[0-9a-f]{40}",record["commit"]))
    else:
        heading=candidate.splitlines()[0]
        hashes=heading.split(" ",1)[0]
        ok &= len(hashes) in policy["levels"] and hashes=="#"*len(hashes) and cue in policy["labels"] and field==f"{cue}: {expr}" and heading.startswith(hashes+" "+field+" | ")
    claim=(case["fault"] or {}).get("claimed_expression",expr)
    return data,expr,role,ok and expr==claim


def result(case,record,i,policy):
    data,expr,role,ok=bind(case,record,policy)
    out=evaluate(expr,policy,role,verified=ok,locator=i)
    refs=record["assignments"]
    if ok and not expr and refs:
        method=next(k for k in ("period","file","override","default") if k in refs)
        ref=refs[method]
        if method in ("period","file"):
            value=text(data,ref["value"])
            field=text(data,ref["field"])
            prefix="## " if method=="period" else "File date: "
            a,b=ref["field"]
            if field!=prefix+value or ref["value"]!=[a+len(prefix),b] or (a and data[a-1:a]!=b"\n") or data[b:b+1] not in (b"",b"\r",b"\n"):
                return evaluate(expr,policy,verified=False,locator=i)
        elif method=="override":
            value=case["argv"][ref["argv_index"]]
            if text(value.encode(),ref["utf8_span"])!=value:
                return evaluate(expr,policy,verified=False,locator=i)
        else:
            value=text(canonical(policy),ref["value"])
            if ref["manifest"]!=case["policy"] or value!=policy["default"]["value"]:
                return evaluate(expr,policy,verified=False,locator=i)
        decision=evaluate(value,policy)
        accepted=decision["state"]=="A" and decision["selected"] is not None
        out.update(state=decision["state"],selected=decision["selected"],method=method if accepted else None,
                   diagnostics=["ORDER_ASSIGNED_"+method.upper()] if accepted else decision["diagnostics"])
        assignment=dict(role="assigned" if accepted else None,validation="valid" if accepted else "invalid",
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


def ordering(outcomes,case):
    def key(i):
        r=case["registry"][i]
        bounds=outcomes[i]["selected"]
        return (bounds is None,bounds or [],case["snapshot_digest"],r["path"].encode(),*r["candidate"],r["ordinal"])
    return sorted((i for i,o in enumerate(outcomes) if o["state"]=="A"),key=key)


def run(case,policy,scratch,bindings):
    outcomes=[]
    errors=[]
    try:
        admit(case,policy)
        outcomes=[result(case,r,i,policy) for i,r in enumerate(case["registry"])]
    except (ValueError,KeyError,StopIteration,OSError) as error:
        errors.append(str(error) or "INVALID_REGISTRY")
    view=ordering(outcomes,case)
    partial=len(view)!=len(outcomes)
    failed=bool(errors or partial and case["mode"]=="strict")
    terminal=dict(exit=int(failed),status="failure" if failed else "partial" if partial else "success",
                  receipt_count=1,counts=[sum(o["state"]==s for o in outcomes) for s in "ARH"],
                  view=None if failed else view,invocation_diagnostics=errors)
    receipt=dict(profile="time01-option-a-review-v1",publication_eligible=False,bindings=bindings,
                 registry=case["registry"],mode=case["mode"],policy=case["policy"],snapshot=case["snapshot_digest"],
                 original_argv=case["argv"],outcomes=outcomes,terminal=terminal)
    encoded=canonical(receipt)
    temp=scratch/"pending"
    created=False
    try:
        with temp.open("xb") as f:
            created=True
            if len(encoded)>262144:
                raise OSError("receipt size")
            f.write(encoded)
        if (case["fault"] or {}).get("final_write"):
            raise OSError("injected final write failure")
        os.link(temp,scratch/"receipt.json")
    except OSError:
        terminal.update(exit=1,status="missing",view=None,receipt_count=0,invocation_diagnostics=["RECEIPT_WRITE_FAILED"])
    finally:
        if created:
            temp.unlink()
    return outcomes,terminal
