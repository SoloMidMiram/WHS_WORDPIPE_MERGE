"""Static design amendment for independent review, CLI-01 slot 2.

The private copied bridge installs two bindings only in the backend module
for one synchronous execute call. Check the loaded backend and execution
module origins against the qualified checkout and hash their bytes against
the pinned Git blobs below. Check the original bridge bytes before copying,
then bind the exact instrumented copy digest in the case manifest. Reject a
different module object, rewritten copy, active observer, second launch, or
concurrent invocation. Save the backend's _winapi and resume objects. Never
mutate the shared _winapi module. Restore both original bindings on every
exit, including partial installation, in a finally block.

Preallocate one capture slot. A module-local delegating _winapi proxy passes
all operations through unchanged. Its CreateProcess calls the original once
with unchanged arguments. Borrow its returned tuple in the slot and return
the same tuple. No IPC, handle ownership transfer, allocation of a registry
entry, or validation after native success in this hook. Missing capture is
detected at resume. A bridge crash here is a watchdog containment failure
path. The original backend still owns the original handles and performs all
existing inner-job checks and termination, wait and close operations.

At the original module-local resume call require a matching captured thread,
one outstanding spawn token, the registered bridge process as producer and
the acknowledged inner checks implied by reaching this call site. Send the
borrowed process handle value over the private case channel. Watchdog holds
the independently verified bridge handle with PROCESS_DUP_HANDLE. It
duplicates a non-inheritable query-limited + synchronize child handle,
checks PID and creation FILETIME on that handle and live outer membership,
and records lineage, spawn token and ownership before acknowledgement.
Require an exact live case/permit/identity acknowledgement inside the
active deadline, consume once, then delegate original resume exactly once
and propagate its return unchanged. On error before delegation raise
OSError at resume so the existing suspended-child cleanup runs. Watchdog
independently seals creators, terminates and queries after creator exit on
loss or ambiguous release. Linearize resume admission at the watchdog's single ordered state transition
from acknowledged to resume-in-flight while case and permit are live. The
terminal fence competes in the same ordering. If it wins, deny admission;
if admission wins, retain the in-flight record even if the OS call races
termination. Neither delivery nor an in-flight record proves an OS call.
The deadline owner can fence independently of a stalled participant; no
lock held across IPC, a native operation or receipt I/O gates its deadline.
No acknowledgement can establish actual exit.

The test controller is a separate deadline owner outside console and job.
It holds watchdog and supervisor process handles and bounded nonblocking
control endpoints. The watchdog owns the sole full anonymous outer job
handle and a terminate/query/synchronize supervisor handle. Only supervisor
gets assign/query job duplicate. Root and sender use creation-time job-list
association and suspended creation, root in a private hidden console and
sender with no window. Acknowledge each separately before resume. Launcher
retains full process/thread through acknowledgement, closes thread after
resume and its process copy after handoff. Copy-side bridge-start gate
retains the PowerShell creator's original bridge handle until verified
duplication, before allowing the bridge past its entry gate. Its handle
also supplies duplicate rights for the worker handoff. No job handles are
inherited. Watchdog keeps each independent process handle until final proof,
then closes all after recording proof or explicit failure. Supervisor closes
its job duplicate before watchdog's final job close. On watchdog loss
controller fences the lane, ends the supervisor, verifies both creators'
exit and requires independent absence proof or isolation. Last-close alone
is insufficient. A stalled writer never owns the clock or extends teardown.

This design leaves native interposition, atomic capture, duplicate rights,
outer/nested accounting, control channel liveness and actual crash timing
unqualified. Any unmatched creation or late registration blocks closure.
"""

SOURCE_BLOBS = {
    "pipeline/execute_stage.py": "25146b9fcd63862508821eaa895adec5e80f487e",
    "wordpipe/execution.py": "d2ea6993ab8a9ee80b0c40d39ec4bbaff5388843",
    "wordpipe/_execution_windows.py": "1d04208fbd1dfe2953b4fefa48fda14d7a23f2c8",
    "tests/test_chain_partial_ingest.py": "58e83a9f8fd4b538103696f4b531709dba257098",
}

# Each input is an ordered fake-boundary transcript. Each run starts fresh at
# t=0 ms, case C, baseline(total=0, active=0), no PID-list truncation, no
# notifications, no outstanding permits. BOUND(n,p,t) means a separately
# issued permit n, verified producer and original live member handle with
# PID p and FILETIME t, duplicated to watchdog and acknowledged. FINAL(t)
# supplies total t, active=0, complete empty PID list and closed admission
# with no unresolved permits. SIGNALLED reports same-handle zero-wait and
# identity recheck success for the named permits only. These compound input
# observations do not themselves imply any expected disposition. RESET
# restarts the described case with the same initial state.
SCRIPTS = (
    (1, "startup and handoff",
     ("PERMIT root=1", "CREATE suspended job-list=outer stdio=allowlist", "BOUND(1,11,101)",
      "ROOT_RESUME", "BOUND(2,12,102) bridge", "PERMIT worker=3", "CAPTURE(proc=33,thread=34)",
      "INNER_CHECK ok", "DUP(33)->43", "IDENTITY(43)=13,103", "MEMBER(43)=yes",
      "ACK(C,3,13,103)", "RESUME(34)"),
     ("root resumed after registration", "worker resume calls=1", "thread closed once",
      "watchdog retains 3 independent handles")),
    (2, "rejected create",
     ("PERMIT 1", "CREATE job-list error=unsupported", "RESET", "PERMIT 1",
      "CREATE job-list error=nested-job-rejected"),
     ("both attempts admission failed", "resume calls=0", "no fallback create")),
    (3, "creator lost during create",
     ("PERMIT 1", "CREATE enter", "heartbeat expired", "job terminate first",
      "late suspended creation", "supervisor signalled", "job terminate second", "FINAL(1)",
      "RESET", "BOUND(1,11,101)", "ACK delivered", "terminal fence revokes permit 1",
      "resume admission denied", "creator signalled", "job terminate and requery",
      "SIGNALLED(1)", "FINAL(1)", "RESET", "BOUND(1,11,101)", "ACK delivered",
      "resume admission committed for permit 1", "OS resume call races terminal fence",
      "resume result unavailable", "job terminate first", "creator signalled",
      "job terminate and requery", "SIGNALLED(1)", "FINAL(1)"),
     ("first: permit sealed after creator exit; resume calls=0; coverage unverified",
      "second: revocation before admission; resume calls=0; independently verified exit",
      "third: committed admission tracked in-flight; OS resume outcome uncertain",
      "third: seal after creator exit; verify absence only after terminate/requery and handle proof",
      "third: verified exit leaves OS resume outcome uncertain")),
    (4, "loss at handoff",
     ("PERMIT 1", "CREATE returned suspended", "supervisor exits before identity ack",
      "job drained", "FINAL(1)"),
     ("admission closed", "creator exit seals permit", "resume calls=0", "contained unverified")),
    (5, "watchdog loss",
     ("PERMIT 1", "watchdog exits closing full job handle", "supervisor holds duplicate",
      "controller seals lane", "supervisor exits closing duplicate", "absence query unavailable"),
     ("backstop only at last close", "no positive exit proof", "blocked isolate runner")),
    (6, "nested orphan",
     ("BOUND(1,11,101) root", "BOUND(2,12,102) nested child of 1",
      "BOUND(3,13,103) grandchild of 2", "child exits before grandchild",
      "nested observation repeats (3,13,103)", "SIGNALLED(1,2,3)", "FINAL(3)"),
     ("distinct members=3", "verified exits=3", "coverage verified")),
    (7, "PID reuse",
     ("BOUND(1,14,104)", "SIGNALLED(1)", "BOUND(2,14,105)", "SIGNALLED(1,2)", "FINAL(2)"),
     ("distinct members=2", "verified exits=2", "coverage verified")),
    (8, "unmatched total",
     ("BOUND(1,11,101)", "SIGNALLED(1)", "FINAL(2)"),
     ("verified exits=1", "unmatched creations=1", "coverage unverified")),
    (9, "notification gap",
     ("BOUND(1,11,101)", "completion packets=[]", "SIGNALLED(1)", "FINAL(1)"),
     ("verified exits=1", "coverage verified")),
    (10, "handle proof faults",
     ("PERMIT 1", "CREATE suspended", "capture slot missing at resume", "FINAL(1)", "RESET",
      "PERMIT 1", "CAPTURE(33,34)", "INNER_CHECK ok", "identity expected=13,103 actual=13,104",
      "FINAL(1)", "RESET", "PERMIT 1", "CAPTURE(33,34)", "INNER_CHECK ok", "DUP ok",
      "MEMBER yes", "watchdog registered (1,13,103) retained duplicate=43",
      "ACK reply lost after registration", "ack deadline elapsed", "creator exited",
      "job terminated and requeried", "SIGNALLED(1)", "FINAL(1)", "RESET", "BOUND(1,11,101)",
      "retained handle query denied", "FINAL(1)"),
     ("first three worker resume calls=0", "fail closed at resume and reclaim suspended worker",
      "first and second: missing independent identity leaves coverage unverified",
      "third: watchdog retains handle 43 through independent signalled identity proof",
      "third: registration verified; reply lost; zero resume; handoff failed despite verified exit",
      "fourth exit and coverage unverified despite clean active count")),
    (11, "absolute cutoff",
     ("environment start=-152000ms", "case start=0ms", "active phase stalls",
      "t=23000ms close admission", "receipt writer stalls", "t=28000ms deadline",
      "t=28001ms late receipt case=C"),
     ("active cutoff=23000ms", "cleanup cutoff=28000ms", "receipt uncommitted",
      "late write rejected", "qualification failed")),
    (12, "sender and cancellation",
     ("root hidden private console", "supervisor/watchdog outside console",
      "readiness at 5900ms", "BOUND(2,12,102) sender no-window", "attach root console",
      "suppress own handler", "broadcast Ctrl+C at 6000ms", "sender exits at 6100ms",
      "no cancelled terminal by readiness+5000ms", "job forcibly terminated",
      "later stages absent"),
     ("readiness window=6000ms", "sender limit=3000ms", "cancellation limit=5000ms",
      "forced kill distinct from cancellation", "positive assertion failed")),
)

# Offline boundaries retain object identities separately from handle values so
# a reused PID cannot stand in for proof from the retained process object.
import re
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import windows_slice_b_support as fixture


class FakeKernel:
    def __init__(self):
        self.objects = {}
        self.signals = set()
        self.closed = []
        self.resumes = []
        self.terminations = []
        self.total = 0
        self.denied = False
        self.create_error = None
        self.creates = 0

    def new_job(self):
        return 900

    def set_limits(self, job, limits):
        self.limit = limits

    def limits(self, job):
        return self.limit

    def account(self, job):
        return self.total, 0

    def member_list(self, job, deadline):
        return ()

    def duplicate(self, source, handle, rights):
        new = 43 if handle == 33 else 1000 + len(self.objects)
        assert new not in self.objects
        self.objects[new] = self.objects[handle]
        return new

    def identity(self, handle):
        if self.denied:
            raise OSError("query denied")
        assert handle not in self.closed
        return self.objects[handle]

    def signalled(self, handle):
        return self.objects[handle] in self.signals

    def member(self, handle, job):
        return handle in self.objects and job == 900

    def close(self, handle):
        assert handle not in self.closed
        self.closed.append(handle)

    def terminate_job(self, job):
        self.terminations.append(job)

    def stop_creator(self, creator):
        self.terminations.append(creator)

    def wait_until(self, creator, deadline):
        return creator == 88 or self.signalled(creator)

    def attributes(self, job_list, stdio):
        assert job_list == (900,) and stdio == (5, 6, 7)
        return nullcontext((job_list, stdio))

    def create_suspended(self, command, attrs, flags, hidden):
        assert hidden and flags == 0x80014
        self.creates += 1
        if self.create_error:
            raise fixture.CreateRejected(self.create_error)
        return 21, 22

    def resume(self, thread):
        self.resumes.append(thread)
        return 1


def numbers(event):
    return tuple(map(int, re.findall(r"-?\d+", event)))


def parts(script):
    segments = [[]]
    for event in script:
        if event == "RESET":
            segments.append([])
        else:
            segments[-1].append(event)
    return segments


def run_segment(events):
    api = FakeKernel()
    now = [0.]
    environment = next((numbers(s)[0] / 1000 for s in events if s.startswith("environment")), 0)
    budget = fixture.Budget(lambda: now[0], 0, environment)
    owner = fixture.Watchdog("C", budget, api)
    control = Mock()
    clock = fixture.DeadlineOwner(budget, control)
    acks = {}
    reclaimed = []
    worker_events = []
    errors = []
    verified = None
    outcome = None
    signal_at = None
    ready_at = None
    sender_exit = None
    console = set()
    retained_job = {"watchdog", "supervisor"}
    backstop = []
    root_launch = "ROOT_RESUME" in events
    for event in events:
        if event.startswith("PERMIT") and not (root_launch and "root" in event or
                                                 any("job-list error" in s for s in events)):
            worker = "worker" in event
            producer = owner.permits[2].child_source if worker else 88
            assert owner.begin("worker" if worker else "sender", producer) == numbers(event)[0]
        elif event.startswith("CREATE job-list error"):
            api.create_error = event.split("=")[-1]
            with pytest.raises(fixture.CreateRejected):
                fixture.Launcher(api, owner, 88, owner.job).launch("root", (), (5, 6, 7))
        elif event.startswith("BOUND"):
            token, pid, stamp = numbers(event.split(")")[0])
            identity = pid, stamp
            if root_launch and token == 1:
                api.objects[21] = identity
                assert fixture.Launcher(api, owner, 88, owner.job).launch("root", (), (5, 6, 7)) == identity
                continue
            parent = owner.permits.get(token - 1)
            role = ("bridge" if "bridge" in event or "nested child" in event else
                    "worker" if "grandchild" in event else "root" if "root" in event else "sender")
            producer = parent.child_source if role in ("bridge", "worker") else 88
            actual = owner.begin(role, producer)
            # Sender-only transcript uses logical token 2 for its first observed member.
            borrowed = 100 + token
            api.objects[borrowed] = identity
            ack = owner.register("C", actual, producer, borrowed, identity)
            acks[token] = ack
            if "ACK delivered" not in events:
                owner.admit_resume(ack)
                owner.resumed("C", actual)
        elif event in ("CAPTURE(proc=33,thread=34)", "CAPTURE(33,34)", "INNER_CHECK ok",
                       "DUP(33)->43", "DUP ok", "IDENTITY(43)=13,103", "MEMBER(43)=yes",
                       "MEMBER yes", "ACK(C,3,13,103)", "RESUME(34)", "capture slot missing at resume",
                       "identity expected=13,103 actual=13,104",
                       "watchdog registered (1,13,103) retained duplicate=43",
                       "ACK reply lost after registration"):
            worker_events.append(event)
            if event.startswith(("RESUME(", "identity expected", "ACK reply lost", "capture slot missing")):
                token = max(owner.permits)
                permit = owner.permits[token]
                original = SimpleNamespace(CreateProcess=lambda: (33, 34, 13, 0))
                backend = SimpleNamespace(_winapi=original, resume=api.resume)
                def handoff(handle, pid):
                    observed = (numbers(event)[-2:] if event.startswith("identity expected") else (pid, 103))
                    api.objects[handle] = observed
                    ack = owner.register("C", token, permit.producer, handle, (pid, 103))
                    if event.startswith("ACK reply lost"):
                        raise OSError("ack lost")
                    owner.admit_resume(ack)
                try:
                    with fixture.worker_interposition(backend, handoff, lambda: owner.resumed("C", token)):
                        if any(s.startswith("CAPTURE") for s in worker_events):
                            backend._winapi.CreateProcess()
                        backend.resume(34)
                except fixture.AdmissionError as exc:
                    errors.append(exc)
                    reclaimed.append(token)
                assert backend._winapi is original
        elif event.startswith(("heartbeat expired", "terminal fence", "OS resume call races", "ack deadline")):
            owner.fence()
        elif event.startswith("resume admission denied"):
            with pytest.raises(fixture.AdmissionError):
                owner.admit_resume(acks[1])
        elif event.startswith("resume admission committed"):
            owner.admit_resume(acks[1])
        elif event.startswith("SIGNALLED"):
            for token in numbers(event):
                api.signals.add(owner.permits[token].identity)
        elif event.startswith("retained handle query denied"):
            api.denied = True
        elif event.startswith("FINAL"):
            api.total, = numbers(event)
            if any(s.startswith(("creator signalled", "supervisor signalled", "supervisor exits before",
                                 "creator exited")) for s in events):
                owner.reclaim(88)
            else:
                owner.fence()
            verified = owner.verify()
        elif event == "root hidden private console":
            console.add("root")
        elif event == "supervisor/watchdog outside console":
            assert console.isdisjoint({"supervisor", "watchdog"})
        elif event.startswith("readiness at"):
            ready_at = numbers(event)[0]
        elif event == "attach root console":
            assert "root" in console and any(p.role == "sender" for p in owner.permits.values())
            console.add("sender")
        elif event == "suppress own handler":
            assert "sender" in console
            console.remove("sender")
        elif event.startswith("broadcast Ctrl+C"):
            assert console == {"root"} and ready_at is not None
            signal_at = numbers(event)[0]
        elif event.startswith("sender exits at"):
            sender_exit = numbers(event)[0]
        elif event.startswith("no cancelled terminal"):
            now[0] = (ready_at + numbers(event)[0]) / 1000
            assert signal_at is not None and sender_exit <= now[0] * 1000
        elif event == "supervisor holds duplicate":
            assert retained_job == {"supervisor"}
        elif event == "supervisor exits closing duplicate":
            retained_job.remove("supervisor")
            backstop.append(not retained_job)
        elif event.startswith("watchdog exits"):
            retained_job.remove("watchdog")
            backstop.append(not retained_job)
            outcome = clock.tick(False)
        elif event.startswith("t="):
            now[0] = numbers(event)[0] / 1000
            outcome = clock.tick(True, receipt_committed="late receipt" in event, owners_exited=True)
        elif event == "job forcibly terminated":
            owner.reclaim(88)
        elif event in ("PERMIT root=1", "PERMIT 1"):
            assert root_launch or any("job-list error" in step for step in events)
            assert not owner.permits
        elif event == "CREATE suspended job-list=outer stdio=allowlist":
            assert root_launch
        elif event == "ROOT_RESUME":
            assert owner.permits[1].state == "resumed" and api.resumes == [22]
        elif event in ("CREATE enter", "CREATE returned suspended", "CREATE suspended"):
            assert owner.permits[1].state == "creating"
        elif event == "late suspended creation":
            assert owner.fenced and owner.permits[1].state == "creating"
        elif event == "ACK delivered":
            assert acks[1] == ("C", 1, (11, 101))
        elif event == "resume result unavailable":
            assert owner.fenced and owner.permits[1].resume_uncertain
        elif event in ("job terminate first", "job terminate second", "job terminate and requery",
                       "job terminated and requeried"):
            assert owner.fenced
        elif event in ("creator signalled", "supervisor signalled", "creator exited",
                       "supervisor exits before identity ack"):
            owner.fence()
        elif event == "job drained":
            assert owner.fenced
        elif event == "controller seals lane":
            control.fence_output.assert_called_once_with()
        elif event == "absence query unavailable":
            assert not retained_job and outcome == "blocked"
        elif event == "child exits before grandchild":
            api.signals.add(owner.permits[2].identity)
            assert not api.signalled(owner.permits[3].handle)
        elif event.startswith("nested observation repeats"):
            token, pid, stamp = numbers(event)
            assert api.identity(owner.permits[token].handle) == (pid, stamp)
        elif event == "completion packets=[]":
            assert not api.signals
        elif event.startswith("environment start="):
            assert budget.environment_start * 1000 == numbers(event)[0]
        elif event == "case start=0ms":
            assert budget.case_start == 0
        elif event == "active phase stalls":
            assert clock.tick(True) == "active"
        elif event == "receipt writer stalls":
            assert outcome == "cleanup"
        elif event == "later stages absent":
            assert owner.force_used
        else:
            raise AssertionError(f"Unknown frozen event {event!r}")
    return SimpleNamespace(api=api, owner=owner, control=control, clock=clock, verified=verified,
                           reclaimed=reclaimed, errors=errors, outcome=outcome,
                           ready_at=ready_at, signal_at=signal_at, sender_exit=sender_exit,
                           final_time=now[0], backstop=backstop)


@pytest.mark.parametrize("number,title,script,expected", SCRIPTS, ids=[s[1] for s in SCRIPTS])
def test_frozen_offline_contract(number, title, script, expected):
    runs = [run_segment(events) for events in parts(script)]
    first = runs[0]
    if number == 1:
        assert first.api.resumes == [22, 34] and first.api.closed.count(22) == 1
        handles = [p.handle for p in first.owner.permits.values()]
        assert len(set(handles)) == 3 and set(handles).isdisjoint(first.api.closed)
    elif number == 2:
        for run in runs:
            assert run.api.creates == 1 and not run.api.resumes
            assert run.owner.permits[1].state == "rejected"
    elif number == 3:
        assert [r.verified for r in runs] == [False, True, True]
        assert [r.owner.permits[1].resume_uncertain for r in runs] == [False, False, True]
        for run in runs:
            assert run.api.terminations == [900, 88, 900, 900]
            assert run.owner.permits[1].state == "sealed"
        assert all(not run.api.resumes for run in runs[:2])
    elif number == 4:
        assert first.owner.fenced and first.owner.permits[1].state == "sealed"
        assert not first.api.resumes and first.verified is False
    elif number == 5:
        assert first.backstop == [False, True] and first.outcome == "blocked"
        first.control.force_lane_stop.assert_called_once_with()
        first.control.fence_output.assert_called_once_with()
    elif number in (6, 7, 8, 9):
        members = {p.identity for p in first.owner.permits.values()}
        assert len(members) == {6: 3, 7: 2, 8: 1, 9: 1}[number]
        assert members == first.api.signals
        assert first.api.total - len(members) == int(number == 8)
        assert first.verified is (number != 8)
    elif number == 10:
        assert [r.verified for r in runs] == [False, False, True, False]
        for run in runs[:3]:
            assert run.reclaimed == [1] and not run.api.resumes
        assert runs[2].owner.permits[1].handle == 43 and 43 not in runs[2].api.closed
    elif number == 11:
        assert first.clock.stop_at == 28 and first.outcome == "blocked"
        first.control.request_stop.assert_called_once_with()
        first.control.fence_output.assert_called_once_with()
    else:
        assert number == 12 and first.owner.force_used
        assert next(iter(first.owner.permits.values())).role == "sender"

        assert fixture.READINESS_SECONDS * 1000 == 6000
        assert fixture.SENDER_SECONDS * 1000 == 3000
        assert fixture.CANCELLATION_SECONDS * 1000 == 5000
        assert first.ready_at <= fixture.READINESS_SECONDS * 1000
        assert first.ready_at <= first.signal_at <= first.sender_exit <= first.ready_at + fixture.SENDER_SECONDS * 1000
        assert round(first.final_time * 1000) == first.ready_at + fixture.CANCELLATION_SECONDS * 1000
