"""Sample Windows GPU counters without changing any desktop or driver settings."""
import contextlib
import ctypes as c
import csv
import subprocess
import os
import re
import threading
import time
import uuid
from collections import defaultdict


class Value(c.Structure):
    _fields_ = [('status', c.c_uint32), ('number', c.c_double)]


class Item(c.Structure):
    _fields_ = [('name', c.c_wchar_p), ('value', Value)]


def radeon():
    """Use IDXGIAdapter::GetDesc to match the physical device to its PDH LUID."""
    class Desc(c.Structure):
        _fields_ = [('name', c.c_wchar * 128), ('pci', c.c_uint32 * 4),
                    ('vram', c.c_size_t), ('system', c.c_size_t), ('shared', c.c_size_t),
                    ('lo', c.c_uint32), ('hi', c.c_uint32)]

    def method(obj, slot, *args):
        table = c.cast(obj, c.POINTER(c.POINTER(c.c_void_p))).contents
        return c.WINFUNCTYPE(c.c_long, c.c_void_p, *args)(table[slot])

    factory = c.c_void_p()
    iid = uuid.UUID('7b7166ec-21c7-44ae-b21a-c9ae321ae369').bytes_le
    dxgi = c.WinDLL('dxgi.dll')
    if dxgi.CreateDXGIFactory(iid, c.byref(factory)):
        raise OSError('Cannot open DXGI factory')
    try:
        for index in range(32):
            adapter = c.c_void_p()
            if method(factory, 7, c.c_uint, c.c_void_p)(factory, index, c.byref(adapter)):
                break
            try:
                info = Desc()
                if method(adapter, 8, c.c_void_p)(adapter, c.byref(info)):
                    continue
                if 'RX 7900 XTX' in info.name:
                    return f'luid_0x{info.hi:08x}_0x{info.lo:08x}_phys_0', info.vram
            finally:
                method(adapter, 2)(adapter)
    finally:
        method(factory, 2)(factory)
    raise OSError('RX 7900 XTX not found through DXGI')


class Counters:
    paths = {
        'adapter': r'\GPU Adapter Memory(*)\Dedicated Usage',
        'local': r'\GPU Process Memory(*)\Dedicated Usage',
        'shared': r'\GPU Process Memory(*)\Shared Usage',
        'engine': r'\GPU Engine(*)\Utilization Percentage',
    }

    def __init__(self):
        self.api = c.WinDLL('pdh.dll')
        self.query = c.c_void_p()
        self.check(self.api.PdhOpenQueryW(None, 0, c.byref(self.query)))
        self.handles = {}
        for key, path in self.paths.items():
            handle = c.c_void_p()
            self.check(self.api.PdhAddEnglishCounterW(self.query, path, 0, c.byref(handle)))
            self.handles[key] = handle
        self.collect()

    @staticmethod
    def check(status):
        if status:
            raise OSError(f'PDH status 0x{status & 0xffffffff:08x}')

    def collect(self):
        self.check(self.api.PdhCollectQueryData(self.query))

    def values(self, key):
        read = self.api.PdhGetFormattedCounterArrayW
        size, count = c.c_uint32(), c.c_uint32()
        handle = self.handles[key]
        for _ in range(3):
            status = read(handle, 0x200, c.byref(size), c.byref(count), None)
            if status & 0xffffffff == 0xc0000bba and key == 'engine':
                return {}  # A new rate counter can have no previous reading.
            if status & 0xffffffff != 0x800007d2:  # PDH_MORE_DATA
                self.check(status)
            buf = c.create_string_buffer(size.value)
            status = read(handle, 0x200, c.byref(size), c.byref(count), buf)
            if status & 0xffffffff == 0xc0000bba and key == 'engine':
                return {}
            if status & 0xffffffff != 0x800007d2:
                self.check(status)
                break
        else:
            raise OSError('GPU counter list kept changing')
        items = c.cast(buf, c.POINTER(Item))
        return {items[i].name: items[i].value.number for i in range(count.value)
                if items[i].value.status in (0, 1)}

    def close(self):
        self.api.PdhCloseQuery(self.query)


def process_id(name):
    match = re.match(r'pid_(\d+)_', name)
    return int(match[1]) if match else -1


def desktop_processes():
    # Keep the real DWM readings in every row. The Windows compositor cannot
    # be stopped for the benchmark. No foreground or compute job qualifies.
    path = os.path.join(os.environ['SystemRoot'], 'System32', 'tasklist.exe')
    raw = subprocess.check_output([path, '/fi', 'IMAGENAME eq dwm.exe', '/fo', 'csv', '/nh'],
                                  timeout=8, creationflags=subprocess.CREATE_NO_WINDOW)
    return {int(r[1]) for r in csv.reader(raw.decode('mbcs', errors='replace').splitlines())
            if len(r) >= 2 and r[0].casefold() == 'dwm.exe' and r[1].isdigit()}


def compositor_3d(name, pids):
    return process_id(name) in pids and name.lower().endswith('_engtype_3d')


def reserved_by_process(row, exclude=None):
    usage=defaultdict(float)
    for name,size in row['local'].items():
        pid=process_id(name)
        if pid>0 and pid!=exclude:
            usage[pid]+=size
    return usage


def other_engine_peak(usage, desktop_pids, worker=None):
    """Sum processes on each physical engine before choosing the busiest."""
    engines=defaultdict(float)
    for name,pct in usage.items():
        if process_id(name)!=worker and not compositor_3d(name,desktop_pids):
            engines[re.sub(r'^pid_\d+_', '', name)]+=pct
    return max(engines.values(),default=0)


def pressure_flags(parser):
    parser.add_argument('--reserve-mib',type=int,default=0,
                        help='Stop this worker if spare dedicated GPU memory stays below this many MiB for two seconds')
    parser.add_argument('--stop-busy-pct',type=int,default=0,
                        help='Stop this worker at this percent of sustained background GPU use on one engine')


def pressure_options(parser, args):
    if args.reserve_mib<0 or not 0<=args.stop_busy_pct<=100:
        parser.error('Use nonnegative --reserve-mib and --stop-busy-pct from 0 to 100')
    if args.reserve_mib or args.stop_busy_pct:
        args.telemetry=True


def pressure_limits(args):
    return dict(reserve_mib=getattr(args,'reserve_mib',0),busy_pct=getattr(args,'stop_busy_pct',0))


RETRYABLE = {"a competing GPU allocation", "the GPU memory reserve", "sustained background GPU use"}


class WorkerInterrupted(RuntimeError):
    """The monitor explicitly released our measured child process."""
    def __init__(self, reason):
        self.reason=reason
        self.retryable=reason in RETRYABLE
        super().__init__(f'Benchmark interrupted by {reason}. '
                         'Wait for the card to be free and use a new results directory.')


class MemoryGuard:
    """End just our measured subprocess if another client starts using the card."""

    def __init__(self, proc, mib, seconds=2.0, *, shared_mib=0, reserve_mib=0,
                 busy_pct=0, capacity=0, desktop_pids=()):
        if (min(mib,shared_mib,reserve_mib,busy_pct)<0 or busy_pct>100 or
                not (mib or shared_mib or reserve_mib or busy_pct)):
            raise ValueError('Set at least one positive GPU threshold')
        if reserve_mib and (reserve_mib<<20)>=capacity:
            raise ValueError('Reserve must be smaller than GPU capacity')
        self.ceiling=capacity-(reserve_mib<<20) if reserve_mib else None
        self.desktop_pids=desktop_pids
        self.busy_pct=busy_pct
        self.busy_since=None
        self.low_since=None
        self.proc=proc  # the Popen object for this run, never a PID from PDH
        self.threshold=mib<<20
        self.shared_threshold=shared_mib<<20
        self.shared_since=None
        self.reason=""
        self.seconds=seconds
        self.since={}
        self.interrupted=False

    def update(self, now, row):
        if self.interrupted:
            return
        usage=reserved_by_process(row,self.proc.pid)
        self.since={pid:self.since.get(pid,now) for pid,size in usage.items()
                    if self.threshold and size>=self.threshold}
        if self.shared_threshold:
            shared=sum(v for k,v in row['shared'].items() if process_id(k)==self.proc.pid)
            if shared < self.shared_threshold:
                self.shared_since=None
            elif self.shared_since is None:
                self.shared_since=now
        # PID reservations can overlap. Use the adapter counter for
        # physical headroom instead of summing per-process allocations.
        if self.ceiling is not None:
            if sum(row['adapter'].values())<=self.ceiling:
                self.low_since=None
            elif self.low_since is None:
                self.low_since=now
        if self.busy_pct:
            peak=other_engine_peak(row['engine'],self.desktop_pids,self.proc.pid)
            if peak<self.busy_pct:
                self.busy_since=None
            elif self.busy_since is None:
                self.busy_since=now
        if any(now-t>=self.seconds for t in self.since.values()):
            self.reason="a competing GPU allocation"
        elif self.shared_since is not None and now-self.shared_since>=self.seconds:
            self.reason="the worker's shared GPU memory limit"
        elif self.low_since is not None and now-self.low_since>=self.seconds:
            self.reason="the GPU memory reserve"
        elif self.busy_since is not None and now-self.busy_since>=self.seconds:
            self.reason="sustained background GPU use"
        else:
            return
        if self.proc.poll() is None:
            self.interrupted=True
            self.proc.terminate()


@contextlib.contextmanager
def yield_when_busy(monitor, mib, *, shared_mib=0, reserve_mib=0, busy_pct=0):
    """Attach to one benchmark child. Never acquire handles from counter IDs."""
    if not (mib or shared_mib or reserve_mib or busy_pct):
        yield None
        return
    if (min(mib,shared_mib,reserve_mib,busy_pct)<0 or busy_pct>100 or
            monitor is None or monitor.guard is not None):
        raise ValueError('A valid GPU threshold needs a dedicated monitor')
    if reserve_mib and (reserve_mib<<20)>=monitor.capacity:
        raise ValueError('Reserve must be smaller than GPU capacity')
    guard=None

    def attach(proc):
        nonlocal guard
        if guard is not None:
            raise RuntimeError('Multiple benchmark processes for one monitor')
        guard=MemoryGuard(proc,mib,shared_mib=shared_mib,reserve_mib=reserve_mib,busy_pct=busy_pct,
                          capacity=monitor.capacity if reserve_mib else 0,
                          desktop_pids=monitor.desktop_pids if busy_pct else ())
        monitor.guard=guard

    try:
        yield attach
    finally:
        monitor.guard=None
        if guard is not None and guard.interrupted:
            raise WorkerInterrupted(guard.reason)


class Monitor:
    """Track a single discrete adapter. Refuse ambiguous multi-GPU telemetry."""

    def __init__(self, *, period_ms=200):
        if type(period_ms) is not int or not 25 <= period_ms <= 1000:
            raise ValueError("GPU sample interval must be an integer in [25, 1000] ms")
        self.period_ms = period_ms
        self.luid, self.capacity = radeon()
        self.desktop_pids = desktop_processes()
        self.pdh = Counters()
        self.rows = []
        self._names = {}
        self.halt = threading.Event()
        self.failure = None
        self.guard = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _sample(self):
        # A dense million-token run can collect tens of thousands of
        # snapshots. Share repeated counter names and unchanged tables
        # across those snapshots. Published rows are read-only.
        previous = self.rows[-1][1] if self.rows else {}
        row = {}
        for field in self.pdh.paths:
            values = {}
            for name, value in self.pdh.values(field).items():
                if field == "engine" and not value > 0.01:
                    continue
                if field in ("local", "shared") and not value:
                    continue
                if self.luid in name.lower():
                    values[self._names.setdefault(name, name)] = value
            row[field] = previous[field] if previous.get(field) == values else values
        if len(row["adapter"]) != 1:
            raise RuntimeError(f"Expected one GPU, saw {list(row['adapter'])}")
        return row

    def _run(self):
        try:
            while not self.halt.wait(self.period_ms / 1000):
                self.pdh.collect()
                row = self._sample()
                now=time.perf_counter()
                self.rows.append((now, row))
                guard=self.guard
                if guard is not None:
                    guard.update(now,row)
        except Exception as error:
            self.failure = error

    def summary(self, pid, since=0, *, resident=False):
        if self.failure:
            raise self.failure
        rows = [row for t, row in self.rows if t >= since]
        if resident:
            rows=[row for row in rows if any(process_id(k)==pid and v>0 for k,v in row['local'].items())]
        if not rows:
            raise RuntimeError('No GPU samples')
        peak = max(sum(r['adapter'].values()) for r in rows)
        def memory(field):
            return max(sum(v for k, v in r[field].items() if process_id(k) == pid) for r in rows)
        others = defaultdict(float)
        gpu = 0
        for row in rows:
            for name, usage in row['engine'].items():
                if process_id(name) == pid:
                    gpu = max(gpu, usage)
                else:
                    others[name] += usage / len(rows)
        return dict(samples=len(rows), capacity_bytes=self.capacity, peak_bytes=round(peak),
                    process_bytes=round(memory('local')), shared_bytes=round(memory('shared')),
                    max_engine_pct=round(gpu, 2),
                    compositor_pids=sorted(self.desktop_pids),
                    compositor_avg_pct=round(sum(v for k, v in others.items() if compositor_3d(k, self.desktop_pids)), 3),
                    other_avg_pct={k: round(v, 3) for k, v in others.items() if v >= 0.01})

    def close(self):
        self.halt.set()
        self.thread.join()
        self.pdh.close()


def contention(stats):
    """Return minimum spare MiB and the busiest non-desktop engine's mean load.

    Sum processes sharing a physical engine. Other engines can run concurrently.
    Exclude only the desktop compositor's own 3D activity.
    """
    peak=other_engine_peak(stats['other_avg_pct'],stats['compositor_pids'])
    return dict(spare_mib=(stats['capacity_bytes']-stats['peak_bytes']) // 1048576,
                busy_pct=round(peak,3))


def check_quiet(monitor, need_mib, *, samples=9, timeout=10, wait=0, yield_mib=0):
    """Before allocating buffers, optionally wait for a quiet sample window."""
    deadline = time.monotonic() + timeout
    while len(monitor.rows) < samples:
        if monitor.failure:
            raise monitor.failure
        if time.monotonic() >= deadline:
            raise RuntimeError('GPU preflight did not get enough samples')
        time.sleep(0.05)
    # A process can hold several GiB while idle. Apply the same limit
    # before loading as during the run, so we do not start a worker
    # that the memory guard would immediately stop.
    deadline = time.monotonic() + wait
    check = contention(monitor.summary(-1))
    while True:
        occupied = yield_mib and any(
            max(reserved_by_process(row).values(),default=0)>=yield_mib<<20
            for _,row in monitor.rows[-samples:])
        if not occupied and check['spare_mib']>=need_mib and check['busy_pct']<=5:
            break
        if time.monotonic()>=deadline:
            detail=f", other client at or above {yield_mib} MiB" if occupied else ""
            raise RuntimeError(f"Radeon busy before launch, {check['spare_mib']} MiB free "
                               f"(requested {need_mib}), other engine at {check['busy_pct']}% (limit 5%){detail}")
        time.sleep(.2)
        check = contention(monitor.summary(-1, monitor.rows[-samples][0]))
    return check


@contextlib.contextmanager
def measurement(*, telemetry=False, idle_mib=0, idle_wait=0, yield_mib=0):
    """Check a fresh counter window before entering a benchmark process."""
    if min(idle_mib, idle_wait, yield_mib) < 0 or (idle_wait and not idle_mib):
        raise ValueError("Invalid preflight settings")
    if not (telemetry or idle_mib):
        yield None, {}
        return
    with contextlib.closing(Monitor()) as monitor:
        info = check_quiet(monitor, idle_mib, wait=idle_wait, yield_mib=yield_mib) if idle_mib else {}
        yield monitor, info


def queue_flags(parser):
    pressure_flags(parser)
    parser.add_argument('--telemetry',action='store_true',help='Record Windows GPU counters during each queue')
    parser.add_argument('--idle-mib',type=int,default=0,help='MiB free on an idle card before each timed launch')
    parser.add_argument('--idle-wait',type=int,default=0,help='Seconds to wait for --idle-mib')
    parser.add_argument('--yield-mib',type=int,default=0,help='Stop our worker if another process uses this much VRAM')


def queue_options(parser, args):
    pressure_options(parser,args)
    if min(args.idle_mib,args.idle_wait,args.yield_mib)<0 or (args.idle_wait and not args.idle_mib):
        parser.error('Use nonnegative GPU thresholds and specify --idle-mib with --idle-wait')
    if args.idle_mib or args.yield_mib:
        args.telemetry=True


def interval(monitor,pid,since,before):
    """Summarize only samples from the period this child was resident."""
    if monitor is None:
        return {}
    result={}
    point=monitor.summary(pid,since,resident=True)
    result.update(gpu_samples=point['samples'],peak_dedicated_mib=round(point['process_bytes']/2**20,1),
                  peak_shared_mib=round(point['shared_bytes']/2**20,1),
                  peak_adapter_mib=round(point['peak_bytes']/2**20,1),
                  other_engine_pct=contention(point)['busy_pct'])
    if before:
        result.update(before_spare_mib=before['spare_mib'],before_other_pct=before['busy_pct'])
    return result


@contextlib.contextmanager
def queue_measurement(args):
    """Observe one worker, excluding preparatory tokenization and verification.

    Only samples with local allocations for this child count. A subsequent --plan
    process or a long wait for launch must never dilute the other-engine mean.
    """
    result={}
    if not args.telemetry:
        yield None,result
        return
    with measurement(telemetry=True,idle_mib=args.idle_mib,idle_wait=args.idle_wait,
                     yield_mib=args.yield_mib) as (monitor,before):
        with yield_when_busy(monitor,args.yield_mib,**pressure_limits(args)) as guard:
            worker=None
            def attach(proc):
                nonlocal worker
                if worker is not None:
                    raise RuntimeError('Multiple workers in one queue measurement')
                if guard:
                    guard(proc)
                worker=(proc.pid,time.perf_counter())

            yield attach,result
            if worker is None:
                raise RuntimeError('No monitored queue worker')
            pid,since=worker
            result.update(interval(monitor,pid,since,before))


def run_child(command, *, on_start=None, input=None, timeout, check=False, **kwargs):
    """subprocess.run for binary benchmark pipes, with a worker start callback."""
    if on_start is None:
        return subprocess.run(command,input=input,timeout=timeout,check=check,**kwargs)
    if input is not None:
        kwargs['stdin']=subprocess.PIPE
    with subprocess.Popen(command,**kwargs) as child:
        try:
            on_start(child)
            out,err=child.communicate(input=input,timeout=timeout)
        except BaseException:
            if child.poll() is None:
                child.kill()
            child.communicate()
            raise
        result = subprocess.CompletedProcess(command,child.returncode,out,err)
        if check:
            result.check_returncode()
        return result


def plan_summary(stats, plan=None):
    """Process-free timing diagnostics from an idle snapshot and an optional CLI plan."""
    data = contention(stats)
    data["quiet"] = data["busy_pct"] <= 5
    if plan is not None:
        size = plan.get("device_estimate_bytes") if isinstance(plan, dict) else None
        if type(size) is not int or size <= 0:
            raise ValueError("Expected positive device_estimate_bytes from Perigee --plan")
        data["estimate_mib"] = (size + 1048575) // 1048576
        data["headroom_mib"] = data["spare_mib"] - data["estimate_mib"]
    return data


def main():
    import argparse
    import json
    import math
    import sys

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=2, help="Sampling interval from 1 to 60 seconds")
    parser.add_argument("--summary", action="store_true", help="Print aggregate GPU data only")
    parser.add_argument("--plan", action="store_true", help="Read Perigee --plan JSON from stdin and estimate VRAM left")
    args = parser.parse_args()
    if not math.isfinite(args.seconds) or not 1 <= args.seconds <= 60:
        parser.error("Use --seconds from 1 to 60")
    plan = None
    if args.plan:
        try:
            plan = json.load(sys.stdin)
        except ValueError:
            parser.error("Pipe one Perigee --plan result to stdin")
        if not isinstance(plan, dict):
            parser.error("Expected a Perigee plan object")
    monitor = Monitor()
    try:
        time.sleep(args.seconds)
        stats = monitor.summary(os.getpid())
    finally:
        monitor.close()
    if args.summary or args.plan:
        try:
            print(json.dumps(plan_summary(stats, plan)))
        except ValueError as e:
            parser.error(str(e))
    else:
        print(stats)


if __name__ == '__main__':
    main()
