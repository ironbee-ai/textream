#!/usr/bin/env python3
"""Who uses the runner's processor and memory while the verification runs.

  sample <dir>   every few seconds: the machine's processor ticks and memory, and each process's
                 processor time and memory, read from the kernel (no `ps`: on a busy runner it
                 took over 30 s). Run as root, to see every user's processes.
  report <dir>   the shares, as Markdown: the screen recording, the build, and the whole run

Temporary, for the test pull request only."""
import ctypes
import json
import os
import sys
import time

SAMPLE_EVERY_S = 5
RUN_FOR_S = 110 * 60
MIN_SLICE_S = 0.01
MIN_FOOTPRINT_MB = 30
TICKS_PER_SECOND = 100
HOST_CPU_LOAD_INFO = 3
HOST_VM_INFO64 = 4
CPU_STATES = 4
RUSAGE_INFO_V2 = 2
PROC_PIDTBSDINFO = 3
BSDINFO_BYTES = 136
PPID_AT = 16
CTL_KERN = 1
KERN_PROCARGS2 = 49
ARGS_BUFFER_BYTES = 256 * 1024
MAX_PIDS = 8192
PATH_BYTES = 4096
ARGS_FOR = ("node", "python", "python3", "python3.15", "Python", "ruby")
ARGS_KEPT = 220
WATCHED = ("ironbee-sim-recorder", "xcodebuild")
TOP_PROCESSES = 16
TIMELINE_EVERY_S = 30
MB = 1024 * 1024
RECORDER = "IronBee's screen recorder"
BUILD_TOOLS = (
    "xcodebuild", "swift-frontend", "swift-driver", "swiftc", "clang", "clang++", "ld", "SWBBuildService",
    "XCBBuildService", "actool", "ibtool", "ibtoold", "codesign", "lipo", "dsymutil", "libtool", "swift-plugin-server",
    "AssetCatalogSimulatorAgent", "intentbuilderc", "momc", "mapc", "swift-build", "cc",
)
XCODE_COMMANDS = ("simctl", "devicectl", "xcrun", "xcode-select", "xctrace")
VM_COUNTERS = ("pageins", "pageouts", "swapins", "swapouts", "compressions", "decompressions")


class RusageV2(ctypes.Structure):
    _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [(name, ctypes.c_uint64) for name in (
        "user_time", "system_time", "pkg_idle_wkups", "interrupt_wkups", "pageins", "wired_size", "resident_size",
        "phys_footprint", "proc_start_abstime", "proc_exit_abstime", "child_user_time", "child_system_time",
        "child_pkg_idle_wkups", "child_interrupt_wkups", "child_pageins", "child_elapsed_abstime",
        "diskio_bytesread", "diskio_byteswritten")]


class VmStatistics64(ctypes.Structure):
    _fields_ = [
        ("free_count", ctypes.c_uint32), ("active_count", ctypes.c_uint32), ("inactive_count", ctypes.c_uint32),
        ("wire_count", ctypes.c_uint32), ("zero_fill_count", ctypes.c_uint64), ("reactivations", ctypes.c_uint64),
        ("pageins", ctypes.c_uint64), ("pageouts", ctypes.c_uint64), ("faults", ctypes.c_uint64),
        ("cow_faults", ctypes.c_uint64), ("lookups", ctypes.c_uint64), ("hits", ctypes.c_uint64),
        ("purges", ctypes.c_uint64), ("purgeable_count", ctypes.c_uint32), ("speculative_count", ctypes.c_uint32),
        ("decompressions", ctypes.c_uint64), ("compressions", ctypes.c_uint64), ("swapins", ctypes.c_uint64),
        ("swapouts", ctypes.c_uint64), ("compressor_page_count", ctypes.c_uint32), ("throttled_count", ctypes.c_uint32),
        ("external_page_count", ctypes.c_uint32), ("internal_page_count", ctypes.c_uint32),
        ("total_uncompressed_pages_in_compressor", ctypes.c_uint64),
    ]


class SwapUsage(ctypes.Structure):
    _fields_ = [("total", ctypes.c_uint64), ("avail", ctypes.c_uint64), ("used", ctypes.c_uint64),
                ("pagesize", ctypes.c_uint32), ("encrypted", ctypes.c_uint32)]


class Timebase(ctypes.Structure):
    _fields_ = [("numer", ctypes.c_uint32), ("denom", ctypes.c_uint32)]


class Kernel:
    def __init__(self):
        self.lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
        self.lib.mach_host_self.restype = ctypes.c_uint
        self.host = self.lib.mach_host_self()
        base = Timebase()
        self.lib.mach_timebase_info(ctypes.byref(base))
        self.seconds_per_unit = base.numer / base.denom / 1e9
        self.page = os.sysconf("SC_PAGE_SIZE")
        self.pids = (ctypes.c_int * MAX_PIDS)()
        self.path = ctypes.create_string_buffer(PATH_BYTES)
        self.bsd = ctypes.create_string_buffer(BSDINFO_BYTES)

    def sysctl_int(self, name):
        value, size = ctypes.c_uint64(0), ctypes.c_size_t(8)
        self.lib.sysctlbyname(name, ctypes.byref(value), ctypes.byref(size), None, 0)
        return value.value

    def ticks(self):
        """(user, system, idle, nice) ticks since boot, all cores together."""
        info, count = (ctypes.c_uint * CPU_STATES)(), ctypes.c_uint(CPU_STATES)
        if self.lib.host_statistics(self.host, HOST_CPU_LOAD_INFO, ctypes.byref(info), ctypes.byref(count)) != 0:
            return None
        return [int(value) for value in info]

    def memory(self):
        """The machine's memory in MB, and its paging counters since boot, in pages."""
        vm = VmStatistics64()
        count = ctypes.c_uint(ctypes.sizeof(vm) // 4)
        if self.lib.host_statistics64(self.host, HOST_VM_INFO64, ctypes.byref(vm), ctypes.byref(count)) != 0:
            return None
        swap, size = SwapUsage(), ctypes.c_size_t(ctypes.sizeof(SwapUsage))
        self.lib.sysctlbyname(b"vm.swapusage", ctypes.byref(swap), ctypes.byref(size), None, 0)
        pages = lambda n: round(n * self.page / MB)  # noqa: E731
        return {
            "freeMB": pages(vm.free_count + vm.speculative_count),
            "fileCacheMB": pages(vm.external_page_count),
            "wiredMB": pages(vm.wire_count),
            "compressorMB": pages(vm.compressor_page_count),
            "swapUsedMB": round(swap.used / MB),
            "counters": {name: getattr(vm, name) for name in VM_COUNTERS},
        }

    def processes(self):
        """{ pid: (own processor seconds, its ended children's, MB of memory, parent pid, executable path) }"""
        found = {}
        count = self.lib.proc_listallpids(self.pids, ctypes.sizeof(self.pids))
        for pid in self.pids[:max(count, 0)]:
            usage = RusageV2()
            if pid <= 0 or self.lib.proc_pid_rusage(pid, RUSAGE_INFO_V2, ctypes.byref(usage)) != 0:
                continue
            length = self.lib.proc_pidpath(pid, self.path, PATH_BYTES)
            path = self.path.raw[:length].decode("utf-8", "replace") if length > 0 else "?"
            parent = 0
            if self.lib.proc_pidinfo(pid, PROC_PIDTBSDINFO, ctypes.c_uint64(0), self.bsd, BSDINFO_BYTES) == BSDINFO_BYTES:
                parent = int.from_bytes(self.bsd.raw[PPID_AT:PPID_AT + 4], "little")
            found[pid] = (
                (usage.user_time + usage.system_time) * self.seconds_per_unit,
                (usage.child_user_time + usage.child_system_time) * self.seconds_per_unit,
                usage.phys_footprint / MB, parent, path,
            )
        return found

    def args(self, pid):
        try:
            raw, size = ctypes.create_string_buffer(ARGS_BUFFER_BYTES), ctypes.c_size_t(ARGS_BUFFER_BYTES)
            mib = (ctypes.c_int * 3)(CTL_KERN, KERN_PROCARGS2, pid)
            if self.lib.sysctl(mib, 3, raw, ctypes.byref(size), None, 0) != 0:
                return ""
            count = int.from_bytes(raw.raw[:4], "little")
            words = [word.decode("utf-8", "replace") for word in raw.raw[4:size.value].split(b"\0") if word]
            # The executable's path comes first, then the arguments.
            return " ".join(words[1:1 + count])[:ARGS_KEPT]
        except Exception:  # noqa: BLE001
            return ""


def sample(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    kernel = Kernel()
    with open(os.path.join(out_dir, "machine.json"), "w") as info:
        json.dump({
            "cores": kernel.sysctl_int(b"hw.ncpu"), "memoryBytes": kernel.sysctl_int(b"hw.memsize"),
            "pageBytes": kernel.page, "sampleEverySeconds": SAMPLE_EVERY_S, "root": os.geteuid() == 0,
        }, info)
    began = time.time()
    before, ticks_before, memory_before, at_before = kernel.processes(), kernel.ticks(), kernel.memory(), time.time()
    args = {}
    with open(os.path.join(out_dir, "samples.jsonl"), "a") as samples:
        while time.time() - began < RUN_FOR_S and not os.path.exists(os.path.join(out_dir, "stop")):
            time.sleep(SAMPLE_EVERY_S)
            try:
                asked = time.time()
                now, ticks, memory, at = kernel.processes(), kernel.ticks(), kernel.memory(), time.time()
                slices, ended = [], {}
                for pid, (spent, _kids, footprint, _parent, path) in now.items():
                    earlier = before.get(pid)
                    # A pid that is new, or one whose time went back (the pid was given again), starts at 0.
                    used = spent - earlier[0] if earlier is not None and spent >= earlier[0] else spent
                    if used < MIN_SLICE_S and footprint < MIN_FOOTPRINT_MB:
                        continue
                    if os.path.basename(path) in ARGS_FOR and pid not in args:
                        args[pid] = kernel.args(pid)
                    slices.append([path, pid, round(used, 2), args.get(pid, ""), round(footprint)])
                # What an ended child had used when it was last seen is already counted: only the rest is new.
                for pid, (spent, kids, _footprint, parent, _path) in before.items():
                    if pid not in now:
                        ended[parent] = ended.get(parent, 0.0) + spent + kids
                children = []
                for pid, (_spent, kids, _footprint, _parent, path) in now.items():
                    earlier = before.get(pid)
                    grown = kids - earlier[1] if earlier is not None and kids >= earlier[1] else kids
                    unseen = grown - ended.get(pid, 0.0)
                    if unseen >= MIN_SLICE_S:
                        if os.path.basename(path) in ARGS_FOR and pid not in args:
                            args[pid] = kernel.args(pid)
                        children.append([path, pid, round(unseen, 2), args.get(pid, "")])
                alive = sorted({os.path.basename(entry[4]) for entry in now.values()} & set(WATCHED))
                row = {
                    "t": round(at, 2), "dt": round(at - at_before, 2), "took": round(at - asked, 2),
                    "procs": slices, "children": children, "alive": alive, "count": len(now),
                }
                if ticks is not None and ticks_before is not None:
                    # The counters are 32 bits wide: a difference is taken inside them.
                    row["ticks"] = [(a - b) % (1 << 32) for a, b in zip(ticks, ticks_before)]
                if memory is not None and memory_before is not None:
                    row["memory"] = {key: value for key, value in memory.items() if key != "counters"}
                    row["paged"] = {name: memory["counters"][name] - memory_before["counters"][name] for name in VM_COUNTERS}
                samples.write(json.dumps(row) + "\n")
                samples.flush()
                before, ticks_before, memory_before, at_before = now, ticks, memory, at
            except Exception as error:  # noqa: BLE001 - one bad sample must not end the measurement
                print("a sample failed: %r" % (error,), flush=True)


def who(path, args):
    name = os.path.basename(path)
    if name == "ironbee-sim-recorder":
        return RECORDER
    if "measure-cpu.py" in args:
        return "this measurement"
    if "/CoreSimulator/Devices/" in path or "/Containers/Bundle/Application/" in path:
        if "Runner" in name or "xctest" in name.lower():
            return "simulator: IronBee's test runner"
        return "simulator: the app under test"
    if "simruntime" in path or "/CoreSimulator/Volumes/" in path or "/CoreSimulator/Profiles/" in path:
        return "simulator: iOS itself"
    if "CoreSimulator" in path or name in ("launchd_sim", "simdiskimaged", "Simulator"):
        return "simulator: the Mac's services for it"
    if name in BUILD_TOOLS:
        return "Xcode build"
    if name in XCODE_COMMANDS:
        return "simctl / devicectl commands"
    if name == "node":
        return "IronBee CLI and device bridge (node)" if "ironbee" in args.lower() else "node (other)"
    if name.startswith("Runner.") or "actions-runner" in path or "/runner/runners/" in path:
        return "GitHub's runner agent"
    if name in ("WindowServer", "kernel_task"):
        return "macOS: " + name
    if name in ("mds", "mds_stores", "mdworker", "mdworker_shared", "mdsync", "spotlightknowledged", "corespotlightd"):
        return "macOS: Spotlight indexing"
    return "macOS: everything else"


def whose_children(path, args):
    """The group of programs that started and ended between two samples, by who started them."""
    parent = who(path, args)
    if parent == "IronBee CLI and device bridge (node)":
        return "commands the device bridge ran (simctl, devicectl, xcrun)"
    if parent in ("Xcode build", "simulator: iOS itself", "simulator: the Mac's services for it"):
        return parent
    return "short-lived programs started by " + os.path.basename(path)


def table(header, rows):
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join(["---"] + ["---:"] * (len(header) - 1)) + "|"]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return "\n".join(lines) + "\n"


def used_by_group(rows):
    groups, programs = {}, {}
    for row in rows:
        for path, _pid, used, args, _footprint in row["procs"]:
            group = who(path, args)
            groups[group] = groups.get(group, 0.0) + used
            key = (os.path.basename(path), group)
            programs[key] = programs.get(key, 0.0) + used
        for path, _pid, used, args in row["children"]:
            group = whose_children(path, args)
            groups[group] = groups.get(group, 0.0) + used
            key = ("(ended within %d s, started by %s)" % (SAMPLE_EVERY_S, os.path.basename(path)), group)
            programs[key] = programs.get(key, 0.0) + used
    return groups, programs


def busy_of(rows):
    """(busy, user, system, idle) shares of the machine's time, or None."""
    ticked = [row["ticks"] for row in rows if "ticks" in row]
    every = sum(sum(tick) for tick in ticked)
    if every <= 0:
        return None
    user, system, idle, nice = (sum(tick[i] for tick in ticked) for i in range(CPU_STATES))
    return (every - idle) / every, (user + nice) / every, system / every, idle / every


def stretch(title, rows, cores):
    """One stretch of the run: the machine's use, who used it, the busiest programs, and its memory."""
    seconds = sum(row["dt"] for row in rows)
    if seconds <= 0:
        return "### " + title + "\n\nNo sample falls in it.\n"
    capacity = seconds * cores
    out = ["### " + title, ""]
    shares = busy_of(rows)
    if shares is not None:
        out.append(
            "%.0f s on %d cores. The machine was busy %.0f%% of the time (user %.0f%%, system %.0f%%), idle %.0f%%.\n"
            % (seconds, cores, 100 * shares[0], 100 * shares[1], 100 * shares[2], 100 * shares[3])
        )
    groups, programs = used_by_group(rows)
    seen = sum(groups.values())
    shown = [
        [group, "%.1f" % used, "%.0f%%" % (100 * used / seconds), "%.1f%%" % (100 * used / capacity)]
        for group, used in sorted(groups.items(), key=lambda item: -item[1])
    ]
    if shares is not None and shares[0] * capacity > seen:
        rest = shares[0] * capacity - seen
        shown.append(["not attributed", "%.1f" % rest, "%.0f%%" % (100 * rest / seconds), "%.1f%%" % (100 * rest / capacity)])
    out.append(table(["who", "processor seconds", "of one core", "of the machine"], shown))
    busiest = sorted(programs.items(), key=lambda item: -item[1])[:TOP_PROCESSES]
    out.append(table(
        ["program", "group", "processor seconds", "of one core"],
        [[name, group, "%.1f" % used, "%.0f%%" % (100 * used / seconds)] for (name, group), used in busiest],
    ))
    remembered = [row for row in rows if "memory" in row]
    if remembered:
        paged = {name: sum(row["paged"][name] for row in remembered) for name in VM_COUNTERS}
        out.append(
            "Memory: free %d to %d MB, compressed %d to %d MB, swap used %d to %d MB. In this stretch: %d pages compressed, "
            "%d decompressed, %d swapped out, %d swapped in, %d read from disk.\n" % (
                min(row["memory"]["freeMB"] for row in remembered), max(row["memory"]["freeMB"] for row in remembered),
                min(row["memory"]["compressorMB"] for row in remembered), max(row["memory"]["compressorMB"] for row in remembered),
                min(row["memory"]["swapUsedMB"] for row in remembered), max(row["memory"]["swapUsedMB"] for row in remembered),
                paged["compressions"], paged["decompressions"], paged["swapouts"], paged["swapins"], paged["pageins"],
            )
        )
        held = {}
        for row in rows:
            for path, _pid, _used, args, footprint in row["procs"]:
                group = who(path, args)
                held[group] = held.get(group, 0.0) + footprint / len(rows)
        out.append(table(
            ["who", "memory, MB (average, programs of %d MB and up or that ran)" % MIN_FOOTPRINT_MB],
            [[group, "%.0f" % megabytes] for group, megabytes in sorted(held.items(), key=lambda item: -item[1])[:8]],
        ))
    late = max(row["dt"] for row in rows) - SAMPLE_EVERY_S
    out.append("The measurement itself woke at most %.1f s late, and one sample took at most %.2f s.\n" % (
        late, max(row.get("took", 0) for row in rows)))
    return "\n".join(out)


def timeline(rows):
    """The recording, in slices: how busy the machine was, the recorder's share, and who else."""
    cut, part, began = [], [], None
    for row in rows:
        began = row["t"] if began is None else began
        part.append(row)
        if row["t"] - began >= TIMELINE_EVERY_S:
            cut.append(part)
            part, began = [], None
    if part:
        cut.append(part)
    out = []
    for part in cut:
        seconds = sum(row["dt"] for row in part)
        groups, _programs = used_by_group(part)
        shares = busy_of(part)
        recorder = groups.pop(RECORDER, 0.0)
        others = ", ".join("%s %.0f%%" % (group, 100 * used / seconds) for group, used in sorted(groups.items(), key=lambda item: -item[1])[:3])
        remembered = [row for row in part if "memory" in row]
        out.append([
            time.strftime("%H:%M:%S", time.gmtime(part[0]["t"] - part[0]["dt"])),
            "%.0f%%" % (100 * shares[0]) if shares else "?",
            "%.0f%%" % (100 * shares[2]) if shares else "?",
            "%.0f%%" % (100 * recorder / seconds),
            max(row["memory"]["swapUsedMB"] for row in remembered) if remembered else "?",
            sum(row["paged"]["compressions"] + row["paged"]["decompressions"] for row in remembered) if remembered else "?",
            "%.1f" % (max(row["dt"] for row in part) - SAMPLE_EVERY_S),
            others,
        ])
    return table(
        ["from (UTC)", "machine busy", "of it system", "recorder, of one core", "swap MB", "pages (de)compressed",
         "sampler late, s", "the three biggest others, of one core"], out)


def report(out_dir):
    with open(os.path.join(out_dir, "stop"), "w"):
        pass
    with open(os.path.join(out_dir, "machine.json")) as info:
        machine = json.load(info)
    cores = machine["cores"]
    with open(os.path.join(out_dir, "samples.jsonl")) as samples:
        rows = [json.loads(line) for line in samples if line.strip()]
    print("## Who used the processor\n")
    print("%d cores, %.0f GB of memory, a sample every %d s, %d samples%s.\n" % (
        cores, machine["memoryBytes"] / 2**30, SAMPLE_EVERY_S, len(rows),
        "" if machine.get("root") else " (not as root: only this user's processes are seen)"))
    recording = [row for row in rows if "ironbee-sim-recorder" in row["alive"]]
    print(stretch("While the screen was recorded", recording, cores))
    if recording:
        print("#### The recording, %d s at a time\n" % TIMELINE_EVERY_S)
        print(timeline(recording))
    print(stretch("While xcodebuild ran", [row for row in rows if "xcodebuild" in row["alive"]], cores))
    print(stretch("The whole run", rows, cores))


if __name__ == "__main__":
    (sample if sys.argv[1] == "sample" else report)(sys.argv[2])
