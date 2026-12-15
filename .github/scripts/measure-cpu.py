#!/usr/bin/env python3
"""Who uses the runner's processor while the verification runs.

  sample <dir>   every few seconds: the machine's processor ticks and each process's processor time
  report <dir>   the shares, as Markdown: the whole run, the build, and the screen recording

Temporary, for the test pull request only."""
import ctypes
import ctypes.util
import json
import os
import subprocess
import sys
import time

SAMPLE_EVERY_S = 5
RUN_FOR_S = 110 * 60
MIN_SLICE_S = 0.01
TICKS_PER_SECOND = 100
HOST_CPU_LOAD_INFO = 3
CPU_STATES = 4
ARGS_FOR = ("node", "python", "python3", "Python", "ruby", "bash", "sh", "zsh")
ARGS_KEPT = 220
WATCHED = ("ironbee-sim-recorder", "xcodebuild")
TOP_PROCESSES = 14
TIMELINE_EVERY_S = 30
BUILD_TOOLS = (
    "xcodebuild", "swift-frontend", "swift-driver", "swiftc", "clang", "clang++", "ld", "SWBBuildService",
    "XCBBuildService", "actool", "ibtool", "ibtoold", "codesign", "lipo", "dsymutil", "libtool", "swift-plugin-server",
    "AssetCatalogSimulatorAgent", "intentbuilderc", "momc", "mapc", "swift-build", "cc", "builtin-copy",
)
XCODE_COMMANDS = ("simctl", "devicectl", "xcrun", "xcode-select", "xctrace")


def machine_ticks():
    """(user, system, idle, nice) ticks since boot, all cores together; None when it cannot be read."""
    try:
        libc = ctypes.CDLL(ctypes.util.find_library("c"))
        libc.mach_host_self.restype = ctypes.c_uint
        info = (ctypes.c_uint * CPU_STATES)()
        count = ctypes.c_uint(CPU_STATES)
        if libc.host_statistics(libc.mach_host_self(), HOST_CPU_LOAD_INFO, ctypes.byref(info), ctypes.byref(count)) != 0:
            return None
        return [int(value) for value in info]
    except Exception:  # noqa: BLE001 - the sampler goes on without the machine's totals
        return None


def seconds_of(text):
    """ps's processor time ([[h:]m:]s.cc) in seconds."""
    total = 0.0
    for part in text.split(":"):
        total = total * 60 + float(part)
    return total


def processes():
    """{ pid: (processor seconds so far, executable path) }"""
    listed = subprocess.run(["ps", "-A", "-ww", "-o", "pid=,time=,comm="], capture_output=True, timeout=30)
    found = {}
    for line in listed.stdout.decode("utf-8", "replace").splitlines():
        fields = line.split(None, 2)
        if len(fields) < 3:
            continue
        try:
            found[int(fields[0])] = (seconds_of(fields[1]), fields[2].strip())
        except ValueError:
            continue
    return found


def args_of(pid):
    try:
        asked = subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "args="], capture_output=True, timeout=10)
        return asked.stdout.decode("utf-8", "replace").strip()[:ARGS_KEPT]
    except Exception:  # noqa: BLE001
        return ""


def sample(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    cores = int(subprocess.run(["sysctl", "-n", "hw.ncpu"], capture_output=True).stdout or b"0")
    memory = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True).stdout or b"0")
    with open(os.path.join(out_dir, "machine.json"), "w") as info:
        json.dump({"cores": cores, "memoryBytes": memory, "sampleEverySeconds": SAMPLE_EVERY_S}, info)
    began = time.time()
    before, ticks_before, at_before = processes(), machine_ticks(), time.time()
    args = {}
    with open(os.path.join(out_dir, "samples.jsonl"), "a") as samples:
        while time.time() - began < RUN_FOR_S and not os.path.exists(os.path.join(out_dir, "stop")):
            time.sleep(SAMPLE_EVERY_S)
            now, ticks, at = processes(), machine_ticks(), time.time()
            slices = []
            for pid, (spent, path) in now.items():
                earlier = before.get(pid)
                # A pid that is new, or one whose time went back (the pid was given again), starts at 0.
                used = spent - earlier[0] if earlier is not None and earlier[1] == path and spent >= earlier[0] else spent
                if used < MIN_SLICE_S:
                    continue
                if os.path.basename(path) in ARGS_FOR and pid not in args:
                    args[pid] = args_of(pid)
                slices.append([path, pid, round(used, 2), args.get(pid, "")])
            alive = sorted({os.path.basename(path) for _, path in now.values()} & set(WATCHED))
            row = {"t": round(at, 2), "dt": round(at - at_before, 2), "procs": slices, "alive": alive}
            if ticks is not None and ticks_before is not None:
                # The counters are 32 bits wide: a difference is taken inside them.
                row["ticks"] = [(a - b) % (1 << 32) for a, b in zip(ticks, ticks_before)]
            samples.write(json.dumps(row) + "\n")
            samples.flush()
            before, ticks_before, at_before = now, ticks, at


def who(path, args):
    name = os.path.basename(path)
    if name == "ironbee-sim-recorder":
        return "IronBee's screen recorder"
    if "measure-cpu.py" in args or name in ("ps",):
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


def table(header, rows):
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join(["---"] + ["---:"] * (len(header) - 1)) + "|"]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return "\n".join(lines) + "\n"


def stretch(title, rows, cores):
    """One stretch of the run: the machine's use, who used it, and the busiest programs."""
    seconds = sum(row["dt"] for row in rows)
    if seconds <= 0:
        return "### " + title + "\n\nNo sample falls in it.\n"
    capacity = seconds * cores
    out = ["### " + title, ""]
    ticked = [row["ticks"] for row in rows if "ticks" in row]
    busy = None
    if ticked:
        user, system, idle, nice = (sum(tick[i] for tick in ticked) for i in range(CPU_STATES))
        every = user + system + idle + nice
        if every > 0:
            busy = (user + system + nice) / TICKS_PER_SECOND
            out.append(
                "%.0f s on %d cores. The machine was busy %.0f%% of the time (user %.0f%%, system %.0f%%), idle %.0f%%.\n"
                % (seconds, cores, 100 * (every - idle) / every, 100 * (user + nice) / every, 100 * system / every, 100 * idle / every)
            )
    groups, programs = {}, {}
    for row in rows:
        for path, _pid, used, args in row["procs"]:
            group = who(path, args)
            groups[group] = groups.get(group, 0.0) + used
            key = (os.path.basename(path), group)
            programs[key] = programs.get(key, 0.0) + used
    seen = sum(groups.values())
    shown = [
        [group, "%.1f" % used, "%.0f%%" % (100 * used / seconds), "%.1f%%" % (100 * used / capacity)]
        for group, used in sorted(groups.items(), key=lambda item: -item[1])
    ]
    if busy is not None and busy > seen:
        rest = busy - seen
        shown.append(["not seen: programs that lived under %d s" % SAMPLE_EVERY_S, "%.1f" % rest, "%.0f%%" % (100 * rest / seconds), "%.1f%%" % (100 * rest / capacity)])
    out.append(table(["who", "processor seconds", "of one core", "of the machine"], shown))
    busiest = sorted(programs.items(), key=lambda item: -item[1])[:TOP_PROCESSES]
    out.append(table(
        ["program", "group", "processor seconds", "of one core"],
        [[name, group, "%.1f" % used, "%.0f%%" % (100 * used / seconds)] for (name, group), used in busiest],
    ))
    return "\n".join(out)


def timeline(rows, cores):
    """The recording, in slices: how busy the machine was, the recorder's share, and who else."""
    out, slice_rows, began = [], [], None
    cut = []
    for row in rows:
        began = row["t"] if began is None else began
        slice_rows.append(row)
        if row["t"] - began >= TIMELINE_EVERY_S:
            cut.append(slice_rows)
            slice_rows, began = [], None
    if slice_rows:
        cut.append(slice_rows)
    for part in cut:
        seconds = sum(row["dt"] for row in part)
        groups = {}
        for row in part:
            for path, _pid, used, args in row["procs"]:
                group = who(path, args)
                groups[group] = groups.get(group, 0.0) + used
        ticked = [row["ticks"] for row in part if "ticks" in row]
        every = sum(sum(tick) for tick in ticked)
        idle = sum(tick[2] for tick in ticked)
        recorder = groups.pop("IronBee's screen recorder", 0.0)
        others = ", ".join("%s %.0f%%" % (group, 100 * used / seconds) for group, used in sorted(groups.items(), key=lambda item: -item[1])[:3])
        out.append([
            time.strftime("%H:%M:%S", time.gmtime(part[0]["t"] - part[0]["dt"])),
            "%.0f%%" % (100 * (every - idle) / every) if every > 0 else "?",
            "%.0f%%" % (100 * recorder / seconds),
            others,
        ])
    return table(["from (UTC)", "machine busy", "recorder, of one core", "the three biggest others, of one core"], out)


def report(out_dir):
    with open(os.path.join(out_dir, "stop"), "w"):
        pass
    with open(os.path.join(out_dir, "machine.json")) as info:
        machine = json.load(info)
    cores = machine["cores"]
    with open(os.path.join(out_dir, "samples.jsonl")) as samples:
        rows = [json.loads(line) for line in samples if line.strip()]
    print("## Who used the processor\n")
    print("%d cores, %.0f GB of memory, a sample every %d s, %d samples.\n" % (cores, machine["memoryBytes"] / 2**30, SAMPLE_EVERY_S, len(rows)))
    recording = [row for row in rows if "ironbee-sim-recorder" in row["alive"]]
    print(stretch("While the screen was recorded", recording, cores))
    if recording:
        print("#### The recording, %d s at a time\n" % TIMELINE_EVERY_S)
        print(timeline(recording, cores))
    print(stretch("While xcodebuild ran", [row for row in rows if "xcodebuild" in row["alive"]], cores))
    print(stretch("The whole run", rows, cores))


if __name__ == "__main__":
    (sample if sys.argv[1] == "sample" else report)(sys.argv[2])
