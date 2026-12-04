"""Private fixture ownership and worker pre-resume boundary; import-safe offline."""

from contextlib import contextmanager
from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha1
from pathlib import Path


SYNC = 0x100000
QUERY = 0x1000
DUP = 0x0040
JOB_ASSIGN_QUERY = 0x0005
JOB_KILL_ON_CLOSE = 0x2000
READINESS_SECONDS = 6
SENDER_SECONDS = 3
CANCELLATION_SECONDS = 5


class AdmissionError(OSError):
    pass


class CreateRejected(AdmissionError):
    """CreateProcessW returned FALSE, so this call returned no process."""


@dataclass(frozen=True)
class Budget:
    clock: object
    case_start: float
    environment_start: float

    @property
    def end(self):
        return min(self.case_start + 30, self.environment_start + 180)

    def active(self):
        return max(0., self.end - 5 - self.clock())

    def require(self, seconds=0):
        available = self.active()
        if available <= 0 or available < seconds:
            raise AdmissionError("active deadline expired")

    def cleanup_end(self):
        return min(self.end, self.clock() + 5)


@dataclass
class Permit:
    role: str
    producer: object
    state: str = "creating"
    handle: object = None
    identity: tuple = ()
    resume_uncertain: bool = False
    child_source: object = None


class Watchdog:
    """Only the watchdog event loop mutates permits. Never share its lock with the controller."""

    def __init__(self, case, budget, api):
        self.case = case
        self.budget = budget
        self.api = api
        self.permits = {}
        self.fenced = False
        self.proof_gap = False
        self.terminal_end = None
        self.force_used = False
        self.temporary = set()
        self.job = api.new_job()
        try:
            api.set_limits(self.job, JOB_KILL_ON_CLOSE)
            if api.limits(self.job) != JOB_KILL_ON_CLOSE or api.account(self.job) != (0, 0):
                raise AdmissionError("job baseline rejected")
        except BaseException:
            api.close(self.job)
            raise

    def begin(self, role, producer):
        self.budget.require()
        if self.fenced:
            raise AdmissionError("case closed")
        if role in ("bridge", "worker"):
            parent_role = {"bridge": "root", "worker": "bridge"}[role]
            if not any(parent.role == parent_role and parent.child_source == producer
                       and producer is not None for parent in self.permits.values()):
                raise AdmissionError("missing retained producer")
        token = len(self.permits) + 1
        self.permits[token] = Permit(role, producer)
        return token

    def permit(self, case, token, state):
        self.budget.require()
        p = self.permits.get(token)
        if self.fenced or case != self.case or p is None or p.state != state:
            raise AdmissionError("stale admission")
        return p

    def register(self, case, token, producer, borrowed, expected):
        p = self.permit(case, token, "creating")
        if p.producer != producer:
            raise AdmissionError("wrong producer")
        # Split the local copy, so both handles refer to the same kernel object
        # even if the remote producer closes and reuses its handle value.
        combined = p.role in ("root", "bridge")
        h = self.api.duplicate(producer, borrowed, QUERY | SYNC | (DUP if combined else 0))
        self.temporary.add(h)
        try:
            ident = self.api.identity(h)
            if (ident != expected or any(i.identity == ident for i in self.permits.values())
                    or self.api.signalled(h) or not self.api.member(h, self.job)):
                raise AdmissionError("unbound live member")
            if combined:
                proof = self.api.duplicate(-1, h, QUERY | SYNC)
                self.temporary.add(proof)
                p.child_source = self.api.duplicate(-1, h, DUP)
                self.api.close(h)
                self.temporary.remove(h)
                h = proof
        except BaseException:
            self.proof_gap = True
            raise
        p.handle, p.identity, p.state = h, ident, "registered"
        self.temporary.remove(h)
        return case, token, ident

    def rejected(self, case, token, producer):
        permit = self.permit(case, token, "creating")
        if permit.producer != producer:
            raise AdmissionError("wrong producer")
        permit.state = "rejected"

    def admit_resume(self, acknowledgement):
        case, token, identity = acknowledgement
        p = self.permit(case, token, "registered")
        if identity != p.identity:
            raise AdmissionError("identity mismatch")
        p.state = "in_flight"
        p.resume_uncertain = True
        return acknowledgement

    def resumed(self, case, token):
        p = self.permit(case, token, "in_flight")
        p.state = "resumed"
        p.resume_uncertain = False

    def fence(self):
        if not self.fenced:
            self.terminal_end = self.budget.cleanup_end()
            self.fenced = True

    def reclaim(self, supervisor):
        self.fence()
        self.force_used = True
        self.api.terminate_job(self.job)
        self.api.stop_creator(supervisor)
        if not self.api.wait_until(supervisor, self.terminal_end):
            self.proof_gap = True
            return False
        self.api.terminate_job(self.job)
        for creator in (p.handle for p in self.permits.values() if p.child_source is not None):
            if not self.api.wait_until(creator, self.terminal_end):
                self.proof_gap = True
                return False
        self.api.terminate_job(self.job)
        for permit in self.permits.values():
            if permit.state == "creating":
                self.proof_gap = True
            if permit.state != "rejected":
                permit.state = "sealed"
        return True

    def close(self):
        if not self.fenced:
            raise AdmissionError("cannot close before terminal transition")
        failures = []
        for handle in list(self.temporary):
            try:
                self.api.close(handle)
                self.temporary.remove(handle)
            except OSError as error:
                failures.append(error)
        for permit in self.permits.values():
            for field in ("child_source", "handle"):
                handle = getattr(permit, field)
                if handle is not None:
                    try:
                        self.api.close(handle)
                        setattr(permit, field, None)
                    except OSError as error:
                        failures.append(error)
        if self.job is not None:
            self.api.close(self.job)
            self.job = None
        if failures:
            raise AdmissionError("retained handle release failed") from failures[0]

    def verify(self):
        self.last_proof = {"empty": False, "covered": False, "exits": 0}
        if not self.fenced:
            return False
        try:
            total, active = self.api.account(self.job)
            members = self.api.member_list(self.job, self.terminal_end)
            self.last_proof.update(total=total, active=active, listed=len(members))
            self.last_proof["empty"] = active == 0 and members == ()
            bound = [p for p in self.permits.values() if p.state != "rejected"]
            identities = {p.identity for p in bound if p.handle is not None}
            self.last_proof["covered"] = not self.proof_gap and total == len(identities) == len(bound)
            for permit in bound:
                if (permit.state in ("resumed", "sealed") and permit.handle is not None
                        and self.api.signalled(permit.handle)
                        and self.api.identity(permit.handle) == permit.identity):
                    self.last_proof["exits"] += 1
            return (self.last_proof["empty"] and self.last_proof["covered"]
                    and self.last_proof["exits"] == len(bound) and self.budget.clock() < self.terminal_end)
        except OSError:
            return False


class Capture:
    __slots__ = ("original", "pair")

    def __init__(self, original):
        self.original = original
        self.pair = None

    def __getattr__(self, name):
        return getattr(self.original, name)

    def CreateProcess(self, *args, **kwargs):
        if self.pair is not None:
            raise AdmissionError("second worker creation")
        pair = self.original.CreateProcess(*args, **kwargs)
        self.pair = pair
        return pair


@contextmanager
def worker_interposition(backend, handoff, resumed=None):
    original_api, original_resume = backend._winapi, backend.resume
    if isinstance(original_api, Capture):
        raise AdmissionError("worker observer already installed")
    proxy = Capture(original_api)
    consumed = False

    def resume(thread):
        nonlocal consumed
        pair = proxy.pair
        if consumed or pair is None or pair[1] != thread:
            raise AdmissionError("worker capture mismatch")
        consumed = True
        # handoff is private, bounded, and returns only after ordered admission.
        # Preserve the original backend's OSError reclamation path on IPC failure.
        try:
            handoff(pair[0], pair[2])
        except Exception as exc:
            raise AdmissionError("worker handoff failed") from exc
        result = original_resume(thread)
        if resumed is not None:
            resumed()
        return result

    try:
        backend._winapi, backend.resume = proxy, resume
        yield
    finally:
        backend._winapi, backend.resume = original_api, original_resume


def verify_origin(module, path, blob):
    origin = Path(module.__file__).resolve(strict=True)
    if origin != Path(path).resolve(strict=True):
        raise AdmissionError("origin mismatch")
    data = origin.read_bytes().replace(b"\r\n", b"\n")
    if sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest() != blob:
        raise AdmissionError("origin bytes mismatch")

class Launcher:
    """Supervisor-side operation. All potentially blocking calls live off the deadline owner."""

    def __init__(self, api, watchdog_channel, creator, job_duplicate):
        self.api = api
        self.channel = watchdog_channel
        self.creator = creator
        self.job = job_duplicate

    def launch(self, role, command, inherited_stdio):
        if role not in ("root", "sender"):
            raise AdmissionError("invalid launch role")
        token = self.channel.begin(role, self.creator)
        flags = 0x80000 | 0x4 | (0x10 if role == "root" else 0x08000000)
        # Attribute storage owns temporary writer copies through CreateProcess.
        with ExitStack() as handles:
            with self.api.attributes(job_list=(self.job,), stdio=tuple(inherited_stdio)) as attrs:
                try:
                    process, thread = self.api.create_suspended(command, attrs, flags, hidden=True)
                except CreateRejected:
                    self.channel.rejected(self.channel.case, token, self.creator)
                    raise
                handles.callback(self.api.close, process)
                handles.callback(self.api.close, thread)
            identity = self.api.identity(process)
            if not self.api.member(process, self.job):
                raise AdmissionError("missing creation-time association")
            ack = self.channel.register(self.channel.case, token, self.creator, process, identity)
            if self.channel.admit_resume(ack) != ack:
                raise AdmissionError("resume admission missing")
            self.api.resume(thread)
            self.channel.resumed(self.channel.case, token)
            return identity


class DeadlineOwner:
    """Controller tick. request_stop must be a nonblocking signal; it never waits for receipt I/O."""

    def __init__(self, budget, control):
        self.budget = budget
        self.control = control
        self.stop_at = None
        self.terminal = False

    def tick(self, watchdog_alive, done=False, receipt_committed=False, owners_exited=False):
        if self.terminal:
            return self.terminal
        if (self.stop_at is not None and receipt_committed and owners_exited
                and self.budget.clock() < self.stop_at):
            self.terminal = "sealed"
            self.control.fence_output()
            return self.terminal
        if self.stop_at is None and (not watchdog_alive or done or self.budget.active() == 0):
            self.stop_at = self.budget.cleanup_end()
            self.control.request_stop()
        if not watchdog_alive or (self.stop_at is not None and self.budget.clock() >= self.stop_at):
            self.terminal = "blocked"
            self.control.fence_output()
            self.control.force_lane_stop()
            return "blocked"
        return "cleanup" if self.stop_at is not None else "active"

class NativeHandles:
    """Watchdog-side operations; constructed only inside an admitted Windows case."""

    def __init__(self):
        import ctypes as c
        from ctypes import wintypes as w
        import time

        self.c, self.w, self.clock = c, w, time.monotonic
        dll = c.WinDLL("kernel32", use_last_error=True)
        ptr, handle, uint = c.c_void_p, w.HANDLE, w.DWORD
        signatures = {
            "CreateJobObjectW": (handle, ptr, w.LPCWSTR),
            "SetInformationJobObject": (w.BOOL, handle, c.c_int, ptr, uint),
            "QueryInformationJobObject": (w.BOOL, handle, c.c_int, ptr, uint, ptr),
            "GetProcessId": (uint, handle),
            "GetExitCodeProcess": (w.BOOL, handle, ptr),
            "GetProcessTimes": (w.BOOL, handle, ptr, ptr, ptr, ptr),
            "IsProcessInJob": (w.BOOL, handle, handle, ptr),
            "DuplicateHandle": (w.BOOL, handle, handle, handle, ptr, uint, w.BOOL, uint),
            "WaitForSingleObject": (uint, handle, uint),
            "CloseHandle": (w.BOOL, handle),
            "TerminateJobObject": (w.BOOL, handle, uint),
            "TerminateProcess": (w.BOOL, handle, uint),
        }
        for name, (result, *arguments) in signatures.items():
            fn = getattr(dll, name)
            fn.restype, fn.argtypes = result, arguments
            setattr(self, name, fn)

    def checked(self, result):
        if not result:
            raise self.c.WinError(self.c.get_last_error())
        return result

    def new_job(self):
        return self.checked(self.CreateJobObjectW(None, None))

    def query(self, job, info, buffer):
        self.checked(self.QueryInformationJobObject(job, info, self.c.byref(buffer),
                                                   self.c.sizeof(buffer), None))
        return buffer

    def basic_limits(self):
        c, w = self.c, self.w

        class Basic(c.Structure):
            _fields_ = [("times", c.c_int64 * 2), ("flags", w.DWORD),
                        ("working", c.c_size_t * 2), ("active", w.DWORD),
                        ("affinity", c.c_size_t), ("priority", w.DWORD), ("sched", w.DWORD)]

        class Extended(c.Structure):
            _fields_ = [("basic", Basic), ("io", c.c_uint64 * 6), ("memory", c.c_size_t * 4)]

        return Extended()

    def set_limits(self, job, flags):
        limits = self.basic_limits()
        limits.basic.flags = flags
        self.checked(self.SetInformationJobObject(job, 9, self.c.byref(limits), self.c.sizeof(limits)))

    def limits(self, job):
        return self.query(job, 9, self.basic_limits()).basic.flags

    def account(self, job):
        c, w = self.c, self.w

        class Accounting(c.Structure):
            _fields_ = [("times", c.c_int64 * 4), ("faults", w.DWORD),
                        ("total", w.DWORD), ("active", w.DWORD), ("terminated", w.DWORD)]

        status = self.query(job, 1, Accounting())
        return status.total, status.active

    def member_list(self, job, deadline):
        c = self.c
        capacity = 16
        while self.clock() < deadline and capacity <= 65536:
            class Members(c.Structure):
                _fields_ = [("assigned", self.w.DWORD), ("returned", self.w.DWORD),
                            ("pids", c.c_size_t * capacity)]
            try:
                result = self.query(job, 3, Members())
            except OSError as error:
                if error.winerror != 234:
                    raise
            else:
                if result.assigned == result.returned <= capacity:
                    return tuple(result.pids[:result.returned])
            capacity *= 2
        raise AdmissionError("incomplete PID list")

    def identity(self, handle):
        c = self.c
        times = [c.c_uint64() for _ in range(4)]
        pid = self.checked(self.GetProcessId(handle))
        self.checked(self.GetProcessTimes(handle, *(c.byref(t) for t in times)))
        return pid, times[0].value

    def member(self, process, job):
        inside = self.w.BOOL()
        self.checked(self.IsProcessInJob(process, job, self.c.byref(inside)))
        return bool(inside.value)

    def duplicate(self, producer, borrowed, rights, target=-1):
        copy = self.w.HANDLE()
        self.checked(self.DuplicateHandle(producer, borrowed, target, self.c.byref(copy),
                                          rights, False, 0))
        return copy.value

    def wait(self, handle, ms):
        result = self.WaitForSingleObject(handle, ms)
        if result not in (0, 258):
            raise self.c.WinError(self.c.get_last_error())
        return result == 0

    def signalled(self, handle):
        return self.wait(handle, 0)

    def wait_until(self, handle, deadline):
        return self.wait(handle, max(0, int(1000 * (deadline - self.clock()))))

    def terminate_job(self, job):
        self.checked(self.TerminateJobObject(job, 125))

    def stop_creator(self, process):
        if not self.signalled(process):
            self.checked(self.TerminateProcess(process, 125))

    def close(self, handle):
        self.checked(self.CloseHandle(handle))

@dataclass(frozen=True)
class Command:
    application: str
    argv: tuple
    cwd: str
    environment: dict


class NativeLauncher(NativeHandles):
    def __init__(self):
        super().__init__()
        c, w = self.c, self.w
        kernel = c.WinDLL("kernel32", use_last_error=True)
        for name, (result, *args) in {
            "InitializeProcThreadAttributeList": (w.BOOL, c.c_void_p, w.DWORD, w.DWORD, c.c_void_p),
            "UpdateProcThreadAttribute": (w.BOOL, c.c_void_p, w.DWORD, c.c_size_t,
                                          c.c_void_p, c.c_size_t, c.c_void_p, c.c_void_p),
            "DeleteProcThreadAttributeList": (None, c.c_void_p),
            "CreateProcessW": (w.BOOL, w.LPCWSTR, w.LPWSTR, c.c_void_p, c.c_void_p, w.BOOL,
                               w.DWORD, c.c_void_p, w.LPCWSTR, c.c_void_p, c.c_void_p),
            "ResumeThread": (w.DWORD, w.HANDLE),
        }.items():
            fn = getattr(kernel, name)
            fn.restype, fn.argtypes = result, args
            setattr(self, name, fn)

    @contextmanager
    def attributes(self, job_list, stdio):
        from contextlib import ExitStack
        c, w = self.c, self.w
        if len(job_list) != 1 or len(stdio) != 3:
            raise AdmissionError("invalid launch handle inventory")
        size = c.c_size_t()
        if (self.InitializeProcThreadAttributeList(None, 2, 0, c.byref(size))
                or c.get_last_error() != 122 or not size.value):
            raise AdmissionError("unexpected attribute size result")
        storage = c.create_string_buffer(size.value)
        self.checked(self.InitializeProcThreadAttributeList(storage, 2, 0, c.byref(size)))
        with ExitStack() as cleanup:
            cleanup.callback(self.DeleteProcThreadAttributeList, storage)
            jobs = (w.HANDLE * 1)(*job_list)
            inheritable = []
            for handle in stdio:
                copied = w.HANDLE()
                self.checked(self.DuplicateHandle(-1, handle, -1, c.byref(copied), 0, True, 2))
                cleanup.callback(self.close, copied.value)
                inheritable.append(copied.value)
            streams = (w.HANDLE * 3)(*inheritable)
            for key, values in ((0x2000D, jobs), (0x20002, streams)):
                self.checked(self.UpdateProcThreadAttribute(storage, 0, key, values,
                                                            c.sizeof(values), None, None))
            yield storage, streams

    def create_suspended(self, command, attrs, flags, hidden):
        import subprocess
        c, w = self.c, self.w

        class Startup(c.Structure):
            _fields_ = [("cb", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR),
                        ("title", w.LPWSTR), ("geometry", w.DWORD * 7), ("flags", w.DWORD),
                        ("show", w.WORD), ("reserved_size", w.WORD), ("reserved_ptr", c.c_void_p),
                        ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE)]

        class Extended(c.Structure):
            _fields_ = [("startup", Startup), ("list", c.c_void_p)]

        class Info(c.Structure):
            _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE),
                        ("pid", w.DWORD), ("tid", w.DWORD)]

        storage, streams = attrs
        extra, info = Extended(), Info()
        extra.startup.cb = c.sizeof(extra)
        extra.startup.flags = 0x100 | int(hidden)
        extra.startup.stdin, extra.startup.stdout, extra.startup.stderr = streams
        extra.list = c.addressof(storage)
        environment = "\0".join(f"{k}={v}" for k, v in sorted(command.environment.items(),
                                                               key=lambda kv: kv[0].upper()))
        block = c.create_unicode_buffer(environment + "\0\0")
        line = c.create_unicode_buffer(subprocess.list2cmdline(command.argv))
        if not self.CreateProcessW(command.application, line, None, None, True, flags | 0x400,
                                   block, command.cwd, c.byref(extra), c.byref(info)):
            raise CreateRejected(c.get_last_error(), "creation rejected")
        return info.process, info.thread

    def resume(self, thread):
        if self.ResumeThread(thread) != 1:
            raise AdmissionError("unexpected suspended thread state")


ROLES = ("root", "bridge", "worker", "sender")
BOUNDARIES = ("launcher", "readiness_start", "request", "bridge_entry", "worker_ready",
              "sender", "sender_exit", "root_exit", "response", "terminal")
STREAM_MARKERS = (b"Stage 1 : Ingestion", b"Processing: input.md", b"[FAIL]",
                  b"Traceback (most recent call last):", b"ModuleNotFoundError:",
                  b"Bounded execution bridge did not return a terminal record")


class Trace:
    """Fixed typed slots. Raw handles, paths, output and process identifiers stay private."""

    def __init__(self, context):
        self.events = context.RawArray("q", [-1] * len(BOUNDARIES))
        self.identities = context.RawArray("B", 32 * len(ROLES))
        self.exits = context.RawArray("q", [-1] * len(ROLES))
        self.uncertain = context.RawArray("B", len(ROLES))
        self.streams = context.RawArray("q", 4)
        self.account = context.RawArray("q", [-1] * 6)
        self.forced = context.RawValue("B", 0)
        self.phase_end = context.RawValue("d", 0)
        self.output_open = context.RawValue("B", 1)
        self.terminal_end = context.RawValue("d", 0)
        self.verified = context.RawValue("B", 0)
        self.bridge_digest = context.RawArray("B", 32)
        self.interpreters = context.RawArray("i", [-1, -1])

    def mark(self, label, budget):
        index = BOUNDARIES.index(label)
        if self.events[index] < 0:
            self.events[index] = round((budget.clock() - budget.case_start) * 1000000)

    def bind(self, role, identity, key):
        import hmac
        index = ROLES.index(role) * 32
        self.identities[index:index+32] = hmac.digest(key, f"{identity[0]}:{identity[1]}".encode(), "sha256")

    def snapshot(self):
        members = {}
        for index, role in enumerate(ROLES):
            digest = bytes(self.identities[index*32:index*32+32])
            members[role] = {"identity_hmac_sha256": digest.hex() if any(digest) else None,
                             "exit_code": self.exits[index] if self.exits[index] >= 0 else None,
                             "resume_uncertain": bool(self.uncertain[index])}
        return {"members": members, "forced": bool(self.forced.value),
                "instrumented_bridge_sha256": bytes(self.bridge_digest).hex() if any(self.bridge_digest) else None,
                "interpreter_matches_pytest": dict(zip(("test_path", "bridge_request"), self.interpreters)),
                "boundary_us": dict(zip(BOUNDARIES, self.events)),
                "streams": {role: {"observed_bytes": self.streams[2*i],
                                   "fixed_marker_bits": self.streams[2*i+1]}
                            for i, role in enumerate(("stdout", "stderr"))},
                "accounting": dict(zip(("total", "active", "listed", "covered", "empty", "exits"), self.account)),
                "verified": bool(self.verified.value)}

    def proof(self, owner):
        self.forced.value = owner.force_used
        proof = getattr(owner, "last_proof", {})
        for i, key in enumerate(("total", "active", "listed", "covered", "empty", "exits")):
            self.account[i] = int(proof.get(key, -1))
        for p in owner.permits.values():
            i = ROLES.index(p.role)
            self.uncertain[i] = p.resume_uncertain
            if (p.handle is not None and owner.api.signalled(p.handle)
                    and owner.api.identity(p.handle) == p.identity):
                code = owner.api.w.DWORD()
                owner.api.checked(owner.api.GetExitCodeProcess(p.handle, owner.api.c.byref(code)))
                self.exits[i] = code.value


def _positive(evidence):
    roles = evidence["members"]
    hashes = [member["identity_hmac_sha256"] for member in roles.values()]
    marks = evidence["boundary_us"]
    root_exit = roles["root"]["exit_code"]
    return (evidence["verified"] and not evidence["forced"] and all(hashes) and len(set(hashes)) == 4
            and all(m["exit_code"] is not None and not m["resume_uncertain"] for m in roles.values())
            and roles["sender"]["exit_code"] == 0 and root_exit is not None and root_exit != 0
            and evidence["accounting"] == dict(total=4, active=0, listed=0, covered=1, empty=1, exits=4)
            and evidence["instrumented_bridge_sha256"] and all(t >= 0 for t in marks.values())
            and 0 <= marks["worker_ready"] - marks["readiness_start"] <= READINESS_SECONDS * 1000000
            and 0 <= marks["sender_exit"] - marks["worker_ready"] <= SENDER_SECONDS * 1000000
            and 0 <= marks["root_exit"] - marks["worker_ready"] <= CANCELLATION_SECONDS * 1000000
            and marks["launcher"] <= marks["request"] <= marks["bridge_entry"] <= marks["worker_ready"]
            and marks["worker_ready"] <= marks["sender"] <= marks["terminal"]
            and marks["bridge_entry"] <= marks["response"] <= marks["terminal"])


class Mailbox:
    """One writer per side. Every bounded frame authenticates the case, role and sequence."""

    def __init__(self, directory, case, role, key, budget):
        self.directory, self.case, self.role = Path(directory), case, role
        self.key, self.budget, self.sequence = key, budget, 0
        self.phase_end = None

    def require(self):
        self.budget.require()
        if self.phase_end is not None and self.budget.clock() >= self.phase_end:
            raise AdmissionError("phase deadline expired")

    def path(self, side):
        return self.directory / f"{self.role}-{self.sequence}-{side}"

    def signature(self, side, payload):
        import hmac
        data = f"{self.case}|{self.role}|{self.sequence}|{side}|{payload}".encode("ascii")
        return hmac.digest(self.key, data, "sha256").hex()

    def publish(self, side, payload):
        if len(payload) > 400:
            raise AdmissionError("frame oversized")
        target = self.path(side)
        staging = target.with_suffix(".tmp")
        with staging.open("xb") as stream:
            stream.write((self.signature(side, payload) + " " + payload).encode("ascii"))
        # Windows rename fails if the destination already exists.
        staging.rename(target)

    def read(self, side):
        import hmac
        try:
            with self.path(side).open("rb") as stream:
                frame = stream.read(513)
        except FileNotFoundError:
            return None
        if len(frame) > 512:
            raise AdmissionError("frame oversized")
        mac, _, payload = frame.decode("ascii").partition(" ")
        if not hmac.compare_digest(mac, self.signature(side, payload)):
            raise AdmissionError("channel authentication failed")
        return payload

    def call(self, operation, *values):
        import time
        self.sequence += 1
        self.require()
        self.publish("req", " ".join(map(str, (operation, *values))))
        while True:
            self.require()
            answer = self.read("ack")
            if answer is not None:
                self.require()
                return answer
            time.sleep(.005)


class SupervisorChannel:
    def __init__(self, mailbox):
        self.mailbox, self.case = mailbox, mailbox.case

    def begin(self, role, creator):
        return int(self.mailbox.call("begin", role))

    def register(self, case, token, producer, borrowed, expected):
        reply = self.mailbox.call("bind", token, borrowed, *expected)
        if tuple(map(int, reply.split())) != (token, *expected):
            raise AdmissionError("registration reply mismatch")
        return case, token, expected

    def admit_resume(self, acknowledgement):
        case, token, identity = acknowledgement
        reply = self.mailbox.call("admit", token, *identity)
        if tuple(map(int, reply.split())) != (token, *identity):
            raise AdmissionError("resume reply mismatch")
        return acknowledgement

    def resumed(self, case, token):
        if self.mailbox.call("resumed", token) != "ok":
            raise AdmissionError("resume result missing")

    def rejected(self, case, token, creator):
        self.mailbox.call("rejected", token)


def _serve(box, owner, supervisor, trace=None):
    request = box.read("req")
    if request is None:
        return
    op, *args = request.split()
    role = box.role
    allowed = {"supervisor": ("root", "sender"), "root": ("bridge",), "bridge": ("worker",)}
    if role == "supervisor":
        producer = supervisor
    else:
        matches = [p for p in owner.permits.values() if p.role == role and p.child_source]
        if len(matches) != 1 or matches[0].state != "resumed":
            # The producer can reach its entry gate before its parent's reply.
            return
        producer = matches[0].child_source
    if op == "entry" and role == "bridge" and not args:
        if trace:
            trace.mark("bridge_entry", owner.budget)
        result = "go"
    elif op in ("request", "response") and role == "root" and not args:
        trace.mark(op, owner.budget)
        result = "ok"
    elif op == "interpreter" and role == "bridge" and args in (["0"], ["1"]):
        trace.interpreters[1] = int(args[0])
        result = "ok"
    elif op == "status" and role == "supervisor" and args in (["root"], ["sender"]):
        permit, = [p for p in owner.permits.values() if p.role == args[0]]
        if not owner.api.signalled(permit.handle):
            result = "running"
        else:
            code = owner.api.w.DWORD()
            owner.api.checked(owner.api.GetExitCodeProcess(permit.handle, owner.api.c.byref(code)))
            result = str(code.value)
    elif op == "begin" and len(args) == 1 and args[0] in allowed[role]:
        if any(p.role == args[0] for p in owner.permits.values()):
            raise AdmissionError("duplicate launch")
        result = str(owner.begin(args[0], producer))
    else:
        token, *fields = map(int, args)
        permit = owner.permits[token]
        if permit.producer != producer or permit.role not in allowed[role]:
            raise AdmissionError("invalid producer lineage")
        if op == "bind" and len(fields) == 3:
            handle, *identity = fields
            owner.register(owner.case, token, producer, handle, tuple(identity))
            if trace:
                trace.bind(permit.role, tuple(identity), owner.trace_key)
                if permit.role in ("root", "sender"):
                    trace.mark("launcher" if permit.role == "root" else "sender", owner.budget)
            result = " ".join(map(str, (token, *identity)))
        elif op == "admit" and len(fields) == 2:
            owner.admit_resume((owner.case, token, tuple(fields)))
            result = " ".join(map(str, (token, *fields)))
        elif op == "resumed" and not fields:
            owner.resumed(owner.case, token)
            result = "ok"
        elif op == "rejected" and not fields:
            owner.rejected(owner.case, token, producer)
            result = "ok"
        else:
            raise AdmissionError("unsupported operation")
    box.publish("ack", result)
    box.sequence += 1


def _bridge_execute(execute, argv, policy, budget, box):
    import wordpipe.execution as execution
    import wordpipe._execution_windows as backend
    root = Path(__file__).resolve().parents[1]
    verify_origin(execution, root / "wordpipe/execution.py", "d2ea6993ab8a9ee80b0c40d39ec4bbaff5388843")
    verify_origin(backend, root / "wordpipe/_execution_windows.py", "1d04208fbd1dfe2953b4fefa48fda14d7a23f2c8")
    if execute is not execution.execute:
        raise AdmissionError("unexpected execution binding")
    api = NativeHandles()
    channel = SupervisorChannel(box)
    token = channel.begin("worker", None)

    def handoff(handle, pid):
        identity = api.identity(handle)
        if identity[0] != pid:
            raise AdmissionError("worker identity mismatch")
        ack = channel.register(box.case, token, None, handle, identity)
        channel.admit_resume(ack)
        budget.require()

    with worker_interposition(backend, handoff, lambda: channel.resumed(box.case, token)):
        return execute(argv, policy)


def _bridge_gate(directory):
    import hashlib
    import os
    import sys
    import time
    if hashlib.sha256(Path(sys.argv[0]).read_bytes()).hexdigest() != os.environ.pop("WHS_FIXTURE_DIGEST"):
        raise AdmissionError("loaded bridge bytes mismatch")
    case, start, environment, key = os.environ.pop("WHS_FIXTURE_BRIDGE").split(":")
    budget = Budget(time.monotonic, float(start), float(environment))
    box = Mailbox(directory, case, "bridge", bytes.fromhex(key), budget)
    if box.call("entry") != "go":
        raise AdmissionError("bridge entry denied")
    return budget, box


def _instrument(chain, directory, case, root_key):
    import hashlib
    helper_dir = Path(__file__).resolve().parent
    bridge = chain.with_name("execute_stage.py")
    source = bridge.read_text(encoding="utf-8")
    data = source.encode()
    digest = sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
    if digest != "25146b9fcd63862508821eaa895adec5e80f487e":
        raise AdmissionError("copied bridge origin mismatch")
    entry = "def main() -> int:\n"
    execute = "result = execute(argv, policy)"
    if source.count(entry) != 1 or source.count(execute) != 1:
        raise AdmissionError("copied bridge binding mismatch")
    source = source.replace(entry, entry +
        f"    sys.path.insert(0, {str(helper_dir)!r})\n"
        "    import windows_slice_b_support as fixture\n"
        f"    if Path(fixture.__file__).resolve() != Path({str(Path(__file__).resolve())!r}):\n"
        "        raise OSError('fixture support origin mismatch')\n"
        f"    budget, box = fixture._bridge_gate({str(directory)!r})\n"
        f"    sys.path.insert(0, {str(helper_dir.parent)!r})\n")
    argv = 'argv = request["argv"]'
    if source.count(argv) != 1:
        raise AdmissionError("copied request boundary mismatch")
    source = source.replace(argv, argv + '\n    match = bool(argv) and os.path.normcase(argv[0]) == os.path.normcase(os.environ.pop("WHS_FIXTURE_PYTHON"))\n'
                            '    if box.call("interpreter", int(match)) != "ok":\n        raise OSError("interpreter receipt lost")')
    bridge.write_bytes(source.replace(execute, "result = fixture._bridge_execute(execute, argv, policy, budget, box)").encode())
    # Ctrl+C can interrupt PowerShell waits. The watchdog retains the bridge
    # independently as soon as its original creator supplies a valid handle.
    ps = r'''
$script:whsSeq = 0
function Invoke-WHSFrame([string]$body) {
    $script:whsSeq++
    $seq = $script:whsSeq
    $mac = [Security.Cryptography.HMACSHA256]::new()
    $mac.Key = [Convert]::FromBase64String('KEY')
    $ascii = [Text.Encoding]::ASCII
    $prefix = 'CASE|root|' + $seq + '|'
    $dir = 'DIRECTORY'
    try {
        $digest = [BitConverter]::ToString($mac.ComputeHash($ascii.GetBytes($prefix + 'req|' + $body))).Replace('-','').ToLowerInvariant()
        $path = [IO.Path]::Combine($dir, "root-$seq-req")
        [IO.File]::WriteAllText($path + '.tmp', $digest + ' ' + $body, $ascii)
        [IO.File]::Move($path + '.tmp', $path)
        $ack = [IO.Path]::Combine($dir, "root-$seq-ack")
        $timer = [Diagnostics.Stopwatch]::StartNew()
        while (-not [IO.File]::Exists($ack)) {
            if ($timer.ElapsedMilliseconds -ge 25000) { throw 'Fixture admission timeout' }
            [Threading.Thread]::Sleep(5)
        }
        if ([IO.FileInfo]::new($ack).Length -gt 512) { throw 'Fixture frame oversized' }
        $parts = [IO.File]::ReadAllText($ack, $ascii).Split(@(' '), 2)
        $check = [BitConverter]::ToString($mac.ComputeHash($ascii.GetBytes($prefix + 'ack|' + $parts[1]))).Replace('-','').ToLowerInvariant()
        if ($check -cne $parts[0]) { throw 'Fixture frame authentication failed' }
        return $parts[1]
    } finally { $mac.Dispose() }
}
if (-not [IO.File]::Exists($requestPath) -or (Invoke-WHSFrame 'request') -cne 'ok') { throw 'Fixture request unavailable' }
$whsToken = [int](Invoke-WHSFrame 'begin bridge')
$bridge = [Diagnostics.Process]::Start($startInfo)
$whsIdentity = "$($bridge.Id) $($bridge.StartTime.ToUniversalTime().ToFileTimeUtc())"
$whsAck = "$whsToken $whsIdentity"
if ((Invoke-WHSFrame "bind $whsToken $($bridge.Handle.ToInt64()) $whsIdentity") -cne $whsAck) { throw 'Fixture registration mismatch' }
if ((Invoke-WHSFrame "admit $whsAck") -cne $whsAck) { throw 'Fixture gate mismatch' }
if ((Invoke-WHSFrame "resumed $whsToken") -cne 'ok') { throw 'Fixture gate lost' }
'''
    import base64
    ps = ps.replace("KEY", base64.b64encode(root_key).decode()).replace("CASE", case)
    ps = ps.replace("DIRECTORY", str(directory).replace("'", "''"))
    mark = "$bridge = [Diagnostics.Process]::Start($startInfo)"
    source = chain.read_text(encoding="utf-8-sig")
    if source.count(mark) != 1:
        raise AdmissionError("copied PowerShell binding mismatch")
    response = '$exitCode = $terminal.native_exit_code'
    if source.count(response) != 1:
        raise AdmissionError("copied response boundary mismatch")
    source = source.replace(response, "if ((Invoke-WHSFrame 'response') -cne 'ok') { throw 'Fixture response lost' }\n        " + response)
    chain.write_text(source.replace(mark, ps), encoding="utf-8-sig")
    return hashlib.sha256(bridge.read_bytes()).hexdigest()


def _supervisor(chain, raw, output, shell, directory, case, starts, key, bridge_key, shared, root_key):
    import hashlib
    import msvcrt
    import os
    import shutil
    import signal
    import sys
    import threading
    import time
    from collections import deque
    job, stopped, done, _, heartbeat, _, supervisor_signals, trace = shared
    signal.signal(signal.SIGINT, lambda *_: setattr(supervisor_signals, "value", 1))
    budget = Budget(time.monotonic, *starts)
    api = NativeLauncher()
    box = Mailbox(directory, case, "supervisor", key, budget)
    def pulse():
        heartbeat.value = time.monotonic()
        budget.require()
        if stopped.value:
            raise AdmissionError("controller stopped")
    try:
        directory.mkdir()
        manifest_digest = _instrument(chain, directory, case, root_key)
        trace.bridge_digest[:] = bytes.fromhex(manifest_digest)
        if hashlib.sha256(chain.with_name("execute_stage.py").read_bytes()).hexdigest() != manifest_digest:
            raise AdmissionError("instrumented bridge changed")
        while not job.value:
            pulse()
            time.sleep(.005)
        launcher = Launcher(api, SupervisorChannel(box), None, job.value)
        env = os.environ.copy()
        env["WHS_FIXTURE_PYTHON"] = sys.executable
        trace.interpreters[0] = int(os.path.normcase(shutil.which("python.exe") or "") == os.path.normcase(sys.executable))
        env["WHS_FIXTURE_DIGEST"] = manifest_digest
        env["WHS_FIXTURE_BRIDGE"] = ":".join(map(str, (case, *starts, bridge_key.hex())))
        cwd = str(raw.parent)
        argv = (shell, "-NoProfile", "-File", str(chain), "-InputDir", str(raw),
                "-OutputDir", str(output), "-AllowPartialIngest")
        # Drain continuously. Never retain more than one bounded tail per stream.
        with ExitStack() as stack:
            null = stack.enter_context(open(os.devnull, "rb"))
            stdio = [msvcrt.get_osfhandle(null.fileno())]
            readers = []
            for _ in range(2):
                read_fd, write_fd = os.pipe()
                reader = stack.enter_context(os.fdopen(read_fd, "rb", buffering=0))
                writer = stack.enter_context(os.fdopen(write_fd, "wb", buffering=0))
                stdio.append(msvcrt.get_osfhandle(writer.fileno()))
                tail = deque(maxlen=2048)
                def drain(stream=reader, buffer=tail, index=len(readers)):
                    while chunk := stream.read(4096):
                        scan = bytes(buffer) + chunk
                        trace.streams[2 * index] += len(chunk)
                        trace.streams[2 * index + 1] |= sum(1 << i for i, marker in enumerate(STREAM_MARKERS)
                                                            if marker in scan)
                        buffer.extend(chunk)
                thread = threading.Thread(target=drain, daemon=True)
                thread.start()
                readers.append((writer, thread))
            root = launcher.launch("root", Command(shell, argv, cwd, env), stdio)
            budget.require(READINESS_SECONDS)
            trace.mark("readiness_start", budget)
            limit = time.monotonic() + READINESS_SECONDS
            box.phase_end = trace.phase_end.value = limit
            while not (raw.parent / "worker-ready").exists():
                pulse()
                if time.monotonic() >= limit or box.call("status", "root") != "running":
                    raise AdmissionError("readiness failed")
                time.sleep(.01)
            box.require()
            trace.mark("worker_ready", budget)
            start = time.monotonic()
            budget.require(CANCELLATION_SECONDS)
            box.phase_end = trace.phase_end.value = start + SENDER_SECONDS
            sender = ("import ctypes,time;k=ctypes.WinDLL('kernel32',use_last_error=True);"
                      "k.FreeConsole();"
                      f"assert k.AttachConsole({root[0]});"
                      "assert k.SetConsoleCtrlHandler(None,True);"
                      "assert k.GenerateConsoleCtrlEvent(0,0);time.sleep(.1)")
            launcher.launch("sender", Command(sys.executable, (sys.executable, "-S", "-c", sender),
                                              cwd, os.environ.copy()), stdio)
            for role, seconds in (("sender", SENDER_SECONDS), ("root", CANCELLATION_SECONDS)):
                box.require()
                box.phase_end = trace.phase_end.value = start + seconds
                while True:
                    pulse()
                    status = box.call("status", role)
                    if time.monotonic() - start > seconds:
                        raise AdmissionError("cancellation deadline expired")
                    if status != "running":
                        if (role == "sender") != (status == "0"):
                            raise AdmissionError("unexpected process exit")
                        trace.mark(role + "_exit", budget)
                        break
                    time.sleep(.01)
            for writer, _ in readers:
                writer.close()
            for _, thread in readers:
                thread.join(budget.active())
                if thread.is_alive():
                    raise AdmissionError("stream drain stalled")
        if supervisor_signals.value:
            raise AdmissionError("signal reached supervisor")
        _assert_cancelled(output)
        box.require()
        trace.mark("terminal", budget)
        trace.phase_end.value = 0
        done.value = 1
    finally:
        if job.value:
            api.close(job.value)


def _watchdog(supervisor_handle, directory, case, starts, keys, shared):
    import signal
    import time
    job_copy, stop, done, receipt, heartbeat, terminal_at, _, trace = shared
    signals = []
    signal.signal(signal.SIGINT, lambda *_: signals.append(True))
    budget = Budget(time.monotonic, *starts)
    api = NativeHandles()
    supervisor = supervisor_handle.detach()
    owner = None
    try:
        budget.require()
        if stop.value:
            raise AdmissionError("lane already closed")
        owner = Watchdog(case, budget, api)
        owner.trace_key = keys["supervisor"]
        boxes = [Mailbox(directory, case, role, key, budget) for role, key in keys.items()]
        for box in boxes:
            box.sequence = 1
        job_copy.value = api.duplicate(-1, owner.job, JOB_ASSIGN_QUERY, supervisor)
        while not stop.value and not done.value:
            budget.require()
            if api.signalled(supervisor) or signals:
                raise AdmissionError("creator lost")
            if heartbeat.value and time.monotonic() - heartbeat.value > 3:
                raise AdmissionError("creator heartbeat expired")
            for box in boxes:
                if trace.phase_end.value and time.monotonic() >= trace.phase_end.value:
                    raise AdmissionError("independent phase deadline expired")
                _serve(box, owner, supervisor, trace)
            time.sleep(.002)
        owner.fence()
        terminal_at.value = owner.terminal_end
        trace.terminal_end.value = owner.terminal_end
        if not done.value or not api.wait_until(supervisor, owner.terminal_end):
            raise AdmissionError("creator did not finish")
        if {p.role for p in owner.permits.values()} != {"root", "sender", "bridge", "worker"}:
            raise AdmissionError("incomplete chain registration")
        if not owner.verify() or signals:
            raise AdmissionError("independent cleanup proof failed")
        trace.proof(owner)
        owner.close()
        if time.monotonic() >= owner.terminal_end:
            raise AdmissionError("terminal deadline expired")
        trace.verified.value = int(bool(trace.output_open.value))
        receipt.value = 1
    except BaseException:
        if owner is not None and owner.job is not None:
            owner.fence()
            terminal_at.value = owner.terminal_end
            trace.terminal_end.value = owner.terminal_end
            trace.forced.value = 1
            try:
                proven = owner.reclaim(supervisor) and owner.verify()
                trace.proof(owner)
            finally:
                owner.close()
            receipt.value = -2 if proven else -1
        raise
    finally:
        api.close(supervisor)


def _assert_cancelled(output):
    import json
    summary = json.loads((output / "run.json").read_text(encoding="utf-8"))
    if summary["status"] != "failed" or summary["stages"][2]["status"] != "not_run":
        raise AdmissionError("later-stage suppression failed")
    stage, = (output / "exec-01").rglob("*.json")
    terminal = json.loads(stage.read_text(encoding="utf-8"))
    if terminal["outcome"] != "cancelled" or terminal["cleanup"] != "verified":
        raise AdmissionError("cancelled terminal proof missing")


def _run_controller(chain, raw, output, shell, starts, case, trace):
    """Controller stays outside the fixture console and never services a participant RPC."""
    import multiprocessing as mp
    from multiprocessing.reduction import DupHandle
    import secrets
    import threading
    import time
    budget = Budget(time.monotonic, *starts)
    budget.require()
    context = mp.get_context("spawn")
    directory = raw.parent / "ownership"
    keys = {role: secrets.token_bytes(32) for role in ("supervisor", "root", "bridge")}
    job, stop, done, receipt = [context.RawValue(kind, 0) for kind in ("Q", "B", "B", "i")]
    heartbeat, terminal_at = [context.RawValue("d", 0) for _ in range(2)]
    shared = (job, stop, done, receipt, heartbeat, terminal_at, context.RawValue("B", 0), trace)
    supervisor = context.Process(target=_supervisor, args=(
        chain, raw, output, shell, directory, case, starts, keys["supervisor"], keys["bridge"], shared,
        keys["root"]), daemon=True)
    processes = []
    initialized = threading.Event()
    startup_failed = threading.Event()

    def start_participant(process):
        budget.require()
        if stop.value:
            raise AdmissionError("lane closed during startup")
        process.start()
        processes.append(process)
        if stop.value:
            process.terminate()
            raise AdmissionError("late participant")

    def bootstrap():
        try:
            start_participant(supervisor)
            handle = DupHandle(supervisor.sentinel, 1 | QUERY | SYNC | DUP)
            watchdog = context.Process(target=_watchdog, args=(handle, directory, case, starts, keys, shared),
                                       daemon=True)
            start_participant(watchdog)
        except BaseException:
            startup_failed.set()
        finally:
            initialized.set()
    class Control:
        def request_stop(self):
            stop.value = 1
        def fence_output(self):
            trace.output_open.value = 0
        def force_lane_stop(self):
            for process in tuple(processes):
                if process.is_alive():
                    process.terminate()
    control = Control()
    controller = DeadlineOwner(budget, control)
    thread = threading.Thread(target=bootstrap, daemon=True)
    try:
        thread.start()
        while True:
            if not mp.parent_process().is_alive() or not trace.output_open.value:
                raise AdmissionError("outer observer lost or closed")
            if trace.phase_end.value and time.monotonic() >= trace.phase_end.value:
                control.request_stop()
                if controller.stop_at is None:
                    controller.stop_at = budget.cleanup_end()
            if terminal_at.value:
                cut = terminal_at.value
                controller.stop_at = cut if controller.stop_at is None else min(controller.stop_at, cut)
            alive = not initialized.is_set() or (not startup_failed.is_set() and processes[-1].is_alive())
            exited = initialized.is_set() and len(processes) == 2 and all(p.exitcode == 0 for p in processes)
            valid = receipt.value == 1 and exited and _positive(trace.snapshot())
            state = controller.tick(alive, bool(done.value), valid, exited)
            if state == "sealed":
                return
            if state == "blocked" or receipt.value < 0:
                raise AdmissionError("fixture blocked; independent ownership receipt failed")
            time.sleep(.005)
    finally:
        control.request_stop()
        control.force_lane_stop()
        deadline = min(controller.stop_at or budget.cleanup_end(), budget.end)
        thread.join(max(0, deadline - time.monotonic()))
        if thread.is_alive():
            raise AdmissionError("isolate runner; bootstrap exit unverified")
        for process in processes:
            process.join(max(0, deadline - time.monotonic()))
            if process.exitcode is None:
                raise AdmissionError("isolate runner; participant exit unverified")
            process.close()


def _bounded_json(path, limit):
    import json
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise AdmissionError("record oversized")
    return json.loads(data)


def _binding(lane):
    import hashlib
    import re
    source = Path(__file__).resolve().parent
    permission = _bounded_json(lane / "admission.json", 8192)
    names = ("test_chain_partial_ingest.py", "test_windows_slice_b_contract.py", "windows_slice_b_support.py")
    fingerprints = {name: hashlib.sha256((source/name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                    for name in names}
    if (permission.get("case") != "ctrl_c_positive" or permission.get("files") != fingerprints
            or permission.get("environment") not in ("isolated_windows", "hosted_windows_311")
            or not all(re.fullmatch(r"[0-9a-f]{40}", str(permission.get(k))) for k in ("candidate", "tree"))
            or not re.fullmatch(r"[0-9a-f]{32}", str(permission.get("attempt")))):
        raise AdmissionError("missing or mismatched independent admission")
    return {k: permission[k] for k in ("attempt", "environment", "case", "candidate", "tree", "files")}


def _persist(path, record):
    import hashlib
    import json
    import os
    data = json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    if len(data) > 16384:
        raise AdmissionError("receipt oversized")
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    with path.open("rb") as stream:
        if stream.read(16385) != data:
            raise AdmissionError("receipt readback mismatch")
    return hashlib.sha256(data).hexdigest()


def run_windows_case(chain, raw, output, shell, starts):
    """A persistent one-shot host reservation precedes controller startup.

    Only the observer writes review receipts. Child processes can write private
    scratch or shared observations but cannot promote them. A stopped or lost
    observer leaves the reservation in force across subsequent pytest sessions.
    """
    import multiprocessing as mp
    import threading
    import time
    import winreg
    import pytest

    budget = Budget(time.monotonic, *starts)
    context = mp.get_context("spawn")
    trace = Trace(context)
    prepared = threading.Event()
    sealed = threading.Event()
    aborted = threading.Event()
    stopped = threading.Event()
    not_admitted = threading.Event()
    accepted = []
    participants = []

    def current_end():
        phase = trace.phase_end.value
        return min(budget.end, trace.terminal_end.value or budget.end, phase + 5 if phase else budget.end)

    def live():
        return not aborted.is_set() and time.monotonic() < current_end()

    def observe():
        binding = None
        owns_reservation = False
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders") as key:
                common, _ = winreg.QueryValueEx(key, "Common AppData")
            lane = Path(common) / "WHS" / "SliceB"
            reservation = lane / "reserved"
            if reservation.exists():
                return
            if not (lane / "admission.json").is_file():
                not_admitted.set()
                return
            # mkdir is exclusive and never recycled by this implementation.
            reservation.mkdir()
            owns_reservation = True
            binding = _binding(lane)
            _persist(reservation / "initial.json", {"schema": "slice-b-initial-v1", "binding": binding,
                     "disposition": "quarantined_until_observer_verifies", "proof": trace.snapshot()})
            if not live():
                return
            case = binding["attempt"]
            process = context.Process(target=_run_controller, args=(chain, raw, output, shell, starts, case, trace))
            process.start()
            participants.append(process)
            prepared.set()
            previous = None
            samples = 0
            while process.is_alive() and live():
                process.join(.005)
                values = tuple(trace.events)
                if previous != values and samples < len(BOUNDARIES) + 1 and live():
                    _persist(reservation / f"boundary-{samples}.json", {"attempt": case, "proof": trace.snapshot()})
                    previous, samples = values, samples + 1
            if process.is_alive():
                process.terminate()
                process.join(max(0, current_end() - time.monotonic()))
            exited = process.exitcode
            if exited is not None:
                process.close()
            evidence = trace.snapshot()
            eligible = exited == 0 and live() and _positive(evidence)
            disposition = ("verified_cancellation" if eligible else
                           "forced_verified_absence" if evidence["forced"] and
                           evidence["accounting"] == dict(total=4, active=0, listed=0, covered=1, empty=1, exits=4)
                           else "unverified")
            record = {"schema": "slice-b-observation-v1", "binding": binding,
                      "qualification_requires_matching_outer_observer_seal": True,
                      "qualified_base": "49748a6a10b096713bc1873db1aaf179912a1721",
                      "accepted_parent": "bb239c3a699dfc896e6ebb5a31c65c3283562952",
                      "expectation_source_sha256": binding["files"]["test_windows_slice_b_contract.py"],
                      "disposition": disposition, "controller_exit": exited, "proof": evidence,
                      "limits_ms": {"ready": 6000, "sender": 3000, "cancellation": 5000,
                                    "cleanup": 5000, "case": 30000, "environment": 180000}}
            digest = _persist(reservation / "observation.json", record)
            if eligible and live():
                _persist(reservation / "observer-receipt.json", {"attempt": case, "observation_sha256": digest,
                         "result": "eligible", "requires_timely_outer_seal": True})
            if eligible and live():
                # Only the outer thread can accept a verified durable observation.
                accepted.append((case, digest))
                prepared.set()
                while live() and not sealed.wait(.002):
                    pass
        except Exception:
            if owns_reservation and binding is not None:
                try:
                    _persist(reservation / "failure.json", {"schema": "slice-b-failure-v1",
                             "attempt": binding["attempt"], "disposition": "unverified", "proof": trace.snapshot()})
                except OSError:
                    pass
        finally:
            stopped.set()

    thread = threading.Thread(target=observe, daemon=True)
    thread.start()
    while live() and not stopped.is_set():
        if accepted and prepared.is_set():
            # No child or I/O thread receives the seal capability. A late write
            # can produce only a provisional observation in a quarantined lane.
            case, digest = accepted[0]
            if live():
                sealed.set()
                print(f"Slice B observer sealed attempt {case} observation SHA256 {digest}")
                return
        time.sleep(.002)
    aborted.set()
    trace.output_open.value = 0
    for process in participants:
        try:
            if process.is_alive():
                process.terminate()
        except ValueError:
            pass  # Observer already closed this exited controller.
    if not_admitted.is_set():
        pytest.skip("native Slice B requires separately provisioned lane admission")
    pytest.exit("Slice B lane quarantined; preserve reservation and observer evidence", returncode=2)
