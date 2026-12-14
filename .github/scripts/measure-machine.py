#!/usr/bin/env python3
"""Samples the runner while the verification runs: its load, its memory, the busiest programs,
and how long the Xcode commands the device bridge runs take, through xcrun and called directly.
Temporary, for the test pull request only."""
import json
import os
import subprocess
import sys
import time

OUT_DIR = sys.argv[1]
SAMPLE_EVERY_S = 15
RUN_FOR_S = 80 * 60
COMMAND_LIMIT_S = 45
TOP_ROWS = 12


def run(cmd, limit=COMMAND_LIMIT_S):
    """(seconds, exit code or a word, stdout) of one command."""
    began = time.monotonic()
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=limit)
        return round(time.monotonic() - began, 2), done.returncode, done.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        return round(time.monotonic() - began, 2), "timeout", ""
    except Exception as error:  # noqa: BLE001 - a sampler must not stop on one command
        return round(time.monotonic() - began, 2), type(error).__name__, ""


def booted_device(listing):
    try:
        devices = [d for group in json.loads(listing)["devices"].values() for d in group if d.get("state") == "Booted"]
    except (ValueError, KeyError, AttributeError):
        return None
    folding = [d for d in devices if d.get("name") == "iPhone Duo"]
    chosen = (folding or devices or [None])[0]
    return chosen["udid"] if chosen else None


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    developer = run(["xcode-select", "-p"])[2].strip()
    with open(os.path.join(OUT_DIR, "machine.txt"), "w") as info:
        for cmd in (["sysctl", "-n", "hw.ncpu"], ["sysctl", "-n", "hw.memsize"], ["sw_vers"], ["xcodebuild", "-version"]):
            info.write("$ " + " ".join(cmd) + "\n" + run(cmd)[2] + "\n")
        info.write("developer dir: " + developer + "\n")
    began = time.time()
    scratch = os.path.join(OUT_DIR, "displays.json")
    with open(os.path.join(OUT_DIR, "samples.jsonl"), "a") as samples, open(os.path.join(OUT_DIR, "top.log"), "a") as tops:
        while time.time() - began < RUN_FOR_S:
            at = time.strftime("%H:%M:%S", time.gmtime())
            row = {"at": at, "load": [round(value, 2) for value in os.getloadavg()]}
            row["swap"] = run(["sysctl", "-n", "vm.swapusage"])[2].strip()
            row["memory"] = run(["memory_pressure"])[2].strip().splitlines()[-1:]
            row["xcrun_find_s"], row["xcrun_find_rc"], _ = run(["xcrun", "--find", "simctl"])
            row["simctl_direct_list_s"], row["simctl_direct_list_rc"], listing = run([developer + "/usr/bin/simctl", "list", "devices", "booted", "-j"])
            row["xcrun_simctl_list_s"], row["xcrun_simctl_list_rc"], _ = run(["xcrun", "simctl", "list", "devices", "booted", "-j"])
            udid = booted_device(listing)
            row["udid"] = udid
            if udid is not None:
                row["xcrun_simctl_spawn_s"], row["xcrun_simctl_spawn_rc"], _ = run(["xcrun", "simctl", "spawn", udid, "launchctl", "print", "system"])
                row["xcrun_devicectl_displays_s"], row["xcrun_devicectl_displays_rc"], _ = run(
                    ["xcrun", "devicectl", "device", "info", "displays", "--device", udid, "--json-output", scratch, "--quiet"])
                row["devicectl_direct_displays_s"], row["devicectl_direct_displays_rc"], _ = run(
                    [developer + "/usr/bin/devicectl", "device", "info", "displays", "--device", udid, "--json-output", scratch, "--quiet"])
            samples.write(json.dumps(row) + "\n")
            samples.flush()
            # The second of two samples: the first one's shares are since boot.
            top = run(["top", "-l", "2", "-s", "1", "-n", str(TOP_ROWS), "-o", "cpu", "-stats", "pid,command,cpu,mem,state"])[2]
            tops.write("=== " + at + "\n" + top[top.rfind("Processes:"):] + "\n")
            tops.flush()
            time.sleep(SAMPLE_EVERY_S)


if __name__ == "__main__":
    main()
