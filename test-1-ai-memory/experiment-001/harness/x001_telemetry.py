#!/usr/bin/env python3
"""1 Hz telemetry for Experiment 001: per-GPU power and cumulative energy, host CPU and RAM, and
Docker container start/stop events with their IPs. Runs until SIGTERM; each stream is its own
JSONL file in OUT_DIR. Timestamps are UTC ISO plus a monotonic seconds value.
"""
import json
import os
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone

STOP = threading.Event()
MAX_GAP_S = 2.5
CHILDREN = []


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def gpu_loop(path):
    """1 Hz per-GPU power. This driver exposes no cumulative energy counter, so energy is integrated
    here from power.draw.average (the driver's 1 s average) with the trapezoid rule over monotonic time.
    energy_j is cumulative since this sampler started; block energy = difference between two samples."""
    q = "index,power.draw.average,power.draw.instant,utilization.gpu,memory.used,temperature.gpu,clocks.sm"
    acc, last = {}, {}
    with open(path, "a", buffering=1) as f:
        while not STOP.is_set():
            t, m = utc(), time.monotonic()
            r = subprocess.run(["nvidia-smi", f"--query-gpu={q}", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10)
            if r.returncode != 0:
                f.write(json.dumps({"utc": t, "mono": m, "error": (r.stderr or r.stdout).strip()[:200]}) + "\n")
            for line in r.stdout.strip().splitlines():
                parts = [x.strip() for x in line.split(",")]
                try:
                    i, avg, inst, ut, mem, temp, clk = int(parts[0]), *map(float, parts[1:])
                except (ValueError, TypeError):
                    f.write(json.dumps({"utc": t, "mono": m, "error": "unparsable", "line": line[:200]}) + "\n")
                    continue
                gap = None
                if i in last:
                    pm, pp = last[i]
                    if m - pm <= MAX_GAP_S:
                        acc[i] = acc.get(i, 0.0) + 0.5 * (avg + pp) * (m - pm)
                    else:  # never integrate across a gap: record it, so the block can be judged
                        gap = round(m - pm, 2)
                last[i] = (m, avg)
                f.write(json.dumps({"utc": t, "mono": m, "gpu": i, "power_avg_w": avg, "power_inst_w": inst,
                                    "energy_j": round(acc.get(i, 0.0), 1), "gap_s": gap, "util": ut, "mem_mib": mem,
                                    "temp_c": temp, "sm_mhz": clk}) + "\n")
            STOP.wait(max(0.0, 1.0 - (time.monotonic() - m)))


def cpu_times():
    with open("/proc/stat") as f:
        v = [int(x) for x in f.readline().split()[1:]]
    idle = v[3] + v[4]
    return sum(v), idle


def host_loop(path):
    prev = cpu_times()
    with open(path, "a", buffering=1) as f:
        while not STOP.wait(1.0):
            cur = cpu_times()
            dt, di = cur[0] - prev[0], cur[1] - prev[1]
            prev = cur
            mem = {}
            with open("/proc/meminfo") as m:
                for line in m:
                    k, v = line.split(":", 1)
                    mem[k] = int(v.split()[0])
            with open("/proc/loadavg") as la:
                load1 = float(la.read().split()[0])
            f.write(json.dumps({"utc": utc(), "mono": time.monotonic(), "cpu_pct": round(100.0 * (1 - di / dt), 2) if dt else None,
                                "mem_used_pct": round(100.0 * (1 - mem["MemAvailable"] / mem["MemTotal"]), 2), "load1": load1}) + "\n")


def docker_loop(path):
    p = subprocess.Popen(["docker", "events", "--filter", "type=container", "--filter", "event=start",
                          "--filter", "event=die", "--format", "{{json .}}"], stdout=subprocess.PIPE, text=True)
    CHILDREN.append(p)
    with open(path, "a", buffering=1) as f:
        for line in p.stdout:
            if STOP.is_set():
                break
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            rec = {"utc": utc(), "mono": time.monotonic(), "action": ev.get("Action"), "id": ev.get("id"),
                   "name": (ev.get("Actor") or {}).get("Attributes", {}).get("name")}
            if ev.get("Action") == "start":
                r = subprocess.run(["docker", "inspect", "-f", "{{json .NetworkSettings.Networks}}", ev.get("id", "")], capture_output=True, text=True)
                try:
                    nets = json.loads(r.stdout or "{}")
                    rec["ips"] = {n: v.get("IPAddress") for n, v in nets.items()}
                except ValueError:
                    rec["ips"] = None
            f.write(json.dumps(rec) + "\n")
    p.terminate()


def main():
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    signal.signal(signal.SIGINT, lambda *_: STOP.set())
    threads = [threading.Thread(target=gpu_loop, args=(f"{out}/gpu.jsonl",), daemon=True),
               threading.Thread(target=host_loop, args=(f"{out}/host.jsonl",), daemon=True),
               threading.Thread(target=docker_loop, args=(f"{out}/docker.jsonl",), daemon=True)]
    for t in threads:
        t.start()
    try:
        while not STOP.wait(1.0):
            if not all(t.is_alive() for t in threads):
                print("telemetry: a sampler died", file=sys.stderr, flush=True)
                sys.exit(3)
    finally:
        for c in CHILDREN:  # docker events blocks on read; it must not outlive us
            c.terminate()
            try:
                c.wait(timeout=5)
            except subprocess.TimeoutExpired:
                c.kill()


if __name__ == "__main__":
    main()
