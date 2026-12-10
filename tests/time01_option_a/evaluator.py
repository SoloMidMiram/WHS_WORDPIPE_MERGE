"""Temporal interpretation of a single verified private expression."""
import calendar
import re
from datetime import date

MONTHS = "January February March April May June July August September October November December".split()
MONTH = "(?:" + "|".join(MONTHS) + ")"
ISO = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"


def day(year, month, number):
    return f"{year:04d}-{month:02d}-{number:02d}"


def valid(value):
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def evaluate(original, policy, role="unknown", *, verified=True, locator=0, assignment=False):
    expr = original.strip(" \t")
    out = dict(expression=original, semantic_role=role, occurrence=None, locator=locator,
               shape="single", supplied="", precision="none", knowledge="unresolved",
               validation="ambiguous", topic="disabled", selected=None, method=None,
               state="H", diagnostics=[], publication_eligible=False)

    def finish(state, validation, code="", supplied="", precision="day", bounds=None):
        out.update(state=state, validation=validation, supplied=supplied, precision=precision,
                   diagnostics=[code] if code else [], knowledge="supported" if state=="A" else "unresolved")
        if state=="A":
            out.update(selected=bounds, method="expression" if bounds else "unplaced")
            window = policy["window"]
            if window:
                if not bounds:
                    topic = "indeterminate"
                elif int(bounds[1][:4]) < window[0] or int(bounds[0][:4]) > window[1]:
                    topic = "outside"
                elif int(bounds[0][:4]) < window[0] or int(bounds[1][:4]) > window[1]:
                    topic = "crossing"
                else:
                    topic = "allowed"
                out["topic"] = topic
                if topic != "allowed":
                    out.update(selected=None, method=None,state="R" if topic=="outside" else "H",
                               diagnostics=["TOPIC_YEAR_"+("EXCLUDED" if topic=="outside" else topic.upper())])
            if role=="occurred" and validation=="valid":
                out["occurrence"]=original
        return out

    def single(value, code=""):
        if not valid(value):
            return finish("R","invalid","INVALID_CALENDAR",value)
        return finish("A","valid",code,value,bounds=[value,value])

    if not verified:
        return finish("H","unverified","SOURCE_UNVERIFIED",precision="none")
    if not expr:
        out.update(shape="absent",knowledge="unknown",validation="absent",state="R",diagnostics=["MISSING_EVENT_DATE"])
        return out
    if role=="recorded" and policy["field"].startswith("registered commit"):
        m=re.fullmatch(r"("+ISO+r")T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.[0-9]{1,9})?(Z|[+-]([0-9]{2}):([0-9]{2}))",expr)
        if m and valid(m[1]) and int(m[2])<24 and max(int(m[3]),int(m[4]))<60 and (m[5]=="Z" or (int(m[6]),int(m[7]))<=(14,0) and int(m[7])<60):
            return finish("A","valid",supplied=expr,precision="timestamp",bounds=[m[1],m[1]])
        return finish("R","invalid","INVALID_CALENDAR",expr,"timestamp")
    if re.fullmatch(ISO,expr):
        return single(expr)
    pair=re.fullmatch("("+ISO+") (to|or) ("+ISO+")",expr)
    short=re.fullmatch("("+MONTH+r") ([0-9]{1,2}), ([0-9]{4})–([0-9]{1,2})",expr,re.I|re.ASCII)
    if pair or short:
        if pair:
            first,kind,last=pair.groups()
        else:
            month=MONTHS.index(short[1].capitalize())+1
            first,last=[day(int(short[3]),month,int(short[i])) for i in (2,4)]
            kind="to"
        out["shape"]="interval" if kind=="to" else "alternatives"
        supplied=first+("/" if kind=="to" else "|")+last
        if not all(map(valid,(first,last))):
            return finish("R","invalid","INVALID_CALENDAR",supplied)
        if assignment:
            return finish("H","valid","UNSUPPORTED_ASSIGNMENT",supplied)
        if kind=="or":
            if first!=last:
                return finish("H","ambiguous","CONFLICTING_DATES",supplied)
            out["shape"]="single"
            return single(first,"DUPLICATE_ALTERNATIVE")
        if first>last:
            return finish("R","invalid","REVERSED_INTERVAL",supplied)
        return finish("A","valid","INTERVAL_SHARED_COMPONENTS" if short else "TEMPORAL_INTERVAL",supplied,bounds=[first,last])
    numeric=re.fullmatch(r"([0-9]{1,2})/([0-9]{1,2})/([0-9]{4})",expr)
    if numeric:
        a,b,y=map(int,numeric.groups())
        choices={"MDY":day(y,a,b),"DMY":day(y,b,a)}
        if policy["numeric"]:
            return single(choices[policy["numeric"]])
        days=list(dict.fromkeys(v for v in choices.values() if valid(v)))
        if len(days)==1:
            return single(days[0],"NUMERIC_ORDER_UNIQUE")
        if days:
            out.update(shape="alternatives",source_expression_count=1)
            return finish("H","ambiguous","NUMERIC_ORDER_AMBIGUOUS","|".join(days))
        return finish("R","invalid","INVALID_CALENDAR",expr)
    partial=re.fullmatch(r"([0-9]{4})(?:-([0-9]{2}))?",expr)
    named=re.fullmatch("("+MONTH+r")(?: ([0-9]{4})| ([0-9]{1,2})(?:, ([0-9]{4}))?)?",expr,re.I|re.ASCII)
    reported=re.fullmatch("reported ("+MONTH+")",expr,re.ASCII|re.I) if expr.startswith("reported ") else None
    if not (partial or named or reported):
        return finish("H","ambiguous","UNSUPPORTED_EXPRESSION",precision="none")
    if partial:
        year=int(partial[1]); month=int(partial[2]) if partial[2] else None
        number=None
    else:
        month=MONTHS.index((named or reported)[1].capitalize())+1
        year=int(named[2] or named[4]) if named and (named[2] or named[4]) else None
        number=int(named[3]) if named and named[3] else None
    if year is None:
        component=f"--{month:02d}"+(f"-{number:02d}" if number is not None else "")
        precision="month-day" if number is not None else "month"
        if number is not None and not valid(day(2000,month,number)):
            return finish("R","invalid","INVALID_CALENDAR",component,precision)
        return finish("A","incomplete","MISSING_YEAR",component,precision)
    if number is not None:
        return single(day(year,month,number))
    component=f"{year:04d}"+(f"-{month:02d}" if month is not None else "")
    precision="year-month" if month is not None else "year"
    if year<1 or month is not None and not 1<=month<=12:
        return finish("R","invalid","INVALID_CALENDAR",component,precision)
    lower=day(year,month or 1,1)
    upper=day(year,month or 12,calendar.monthrange(year,month or 12)[1])
    return finish("A","incomplete","PARTIAL_PRECISION",component,precision,[lower,upper])
