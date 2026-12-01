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
