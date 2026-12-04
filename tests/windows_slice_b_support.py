"""Private fixture ownership and worker pre-resume boundary; import-safe offline."""

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha1
from pathlib import Path


SYNC = 0x100000
QUERY = 0x1000
DUP = 0x0040
JOB_ASSIGN_QUERY = 0x0005
JOB_KILL_ON_CLOSE = 0x2000


class AdmissionError(OSError):
    pass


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
        h = self.api.duplicate(producer, borrowed, QUERY | SYNC |
                               (DUP if p.role in ("root", "bridge") else 0))
        try:
            ident = self.api.identity(h)
            if (ident != expected or any(i.identity == ident for i in self.permits.values())
                    or self.api.signalled(h) or not self.api.member(h, self.job)):
                raise AdmissionError("unbound live member")
            if p.role in ("root", "bridge"):
                proof = self.api.duplicate(-1, h, QUERY | SYNC)
                try:
                    p.child_source = self.api.duplicate(-1, h, DUP)
                except BaseException:
                    self.api.close(proof)
                    raise
                self.api.close(h)
                h = proof
        except BaseException:
            self.api.close(h)
            self.proof_gap = True
            raise
        p.handle, p.identity, p.state = h, ident, "registered"
        return case, token, ident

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
            permit.state = "sealed"
        return True

    def close(self):
        if not self.fenced:
            raise AdmissionError("cannot close before terminal transition")
        for permit in self.permits.values():
            for field in ("child_source", "handle"):
                handle = getattr(permit, field)
                if handle is not None:
                    self.api.close(handle)
                    setattr(permit, field, None)
        if self.job is not None:
            self.api.close(self.job)
            self.job = None

    def verify(self):
        if not self.fenced or self.proof_gap:
            return False
        try:
            total, active = self.api.account(self.job)
            if active or self.api.member_list(self.job, self.terminal_end) != ():
                return False
            if total != len(self.permits):
                return False
            for permit in self.permits.values():
                if (permit.state not in ("resumed", "sealed") or permit.handle is None
                        or not self.api.signalled(permit.handle)
                        or self.api.identity(permit.handle) != permit.identity):
                    return False
            return self.budget.clock() < self.terminal_end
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
def worker_interposition(backend, handoff):
    original_api, original_resume = backend._winapi, backend.resume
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
        return original_resume(thread)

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
        with self.api.attributes(job_list=(self.job,), stdio=tuple(inherited_stdio)) as attrs:
            process, thread = self.api.create_suspended(command, attrs, flags, hidden=True)
        try:
            identity = self.api.identity(process)
            if not self.api.member(process, self.job):
                raise AdmissionError("missing creation-time association")
            ack = self.channel.register(self.channel.case, token, self.creator, process, identity)
            if self.channel.admit_resume(ack) != ack:
                raise AdmissionError("resume admission missing")
            self.api.resume(thread)
            self.channel.resumed(self.channel.case, token)
            return identity
        finally:
            self.api.close(thread)
            self.api.close(process)


class DeadlineOwner:
    """Controller tick. request_stop must be a nonblocking signal; it never waits for receipt I/O."""

    def __init__(self, budget, control):
        self.budget = budget
        self.control = control
        self.stop_at = None
        self.terminal = False

    def tick(self, watchdog_alive, done=False):
        if self.terminal:
            return "sealed"
        if self.stop_at is None and (not watchdog_alive or done or self.budget.active() == 0):
            self.stop_at = self.budget.cleanup_end()
            self.control.request_stop()
        if not watchdog_alive or (self.stop_at is not None and self.budget.clock() >= self.stop_at):
            self.terminal = True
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
        self.checked(self.CreateProcessW(command.application, line, None, None, True, flags | 0x400,
                                         block, command.cwd, c.byref(extra), c.byref(info)))
        return info.process, info.thread

    def resume(self, thread):
        if self.ResumeThread(thread) != 1:
            raise AdmissionError("unexpected suspended thread state")
