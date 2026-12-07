#!/usr/bin/env python3
"""Experiment 001 runner: every physical execution is its own Harbor job with its own proxy tag.

Identity
  attempt    (model, harness, phase, subblock, rank, rep): one cell of the design.
  execution  attempt + generation (e1, e2): one physical Harbor run in a fresh directory
             runs/<phase>/<tag>/, tag = x001-<model>-<harness>-<phase>-s<sb>-r<rank>-a<rep>-e<gen>.

Schedule (lockstep, one canonical global harness order)
  for each sub-block, for each harness in AB/BA/BA/AB order (A = seeded shuffle of the SORTED names):
    round 1 runs every unsettled cell; the block is validated; round 2 reruns invalid cells once.

Validity
  execution  valid iff the verifier produced a reward AND its proxy records show at least one
             exchange and no upstream_error / upstream_eof_without_done / upstream 5xx.
             Interrupted or record-less executions are invalid.
  block      valid iff, over the round's monotonic window: no proxy health problems (after each
             proxy's write barrier), both proxies running with unchanged restart counts, telemetry alive with >=90%
             GPU and host sample coverage and no GPU gaps or errors, the preemption counter readable
             with a non-negative delta, and no leftover containers for the block's tasks.
             An invalid round invalidates EVERY cell of the block (each cell's latest valid
             generation); cells already at e2 become final failures.
  durable    runs/<phase>/blocks/s<sb>-<harness>-r<n>.json moves running -> executed -> validated -> reset
             (or invalid -> invalid_applied). On resume every round not in a final state is handled from
             its own record: unfinished rounds are invalidated, validated rounds get their cache reset.
  pilot      any cell still invalid after e2 aborts the phase (exit 4): infrastructure must be repaired
             before the pilot is judged.
"""
import argparse
import asyncio
import json
import math
import os
import random
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path.home() / "x001"
VENV = ROOT / ".venv" / "bin"
LOGS = ROOT / "logs"
# Experiment selector: configuration only (dataset, task order, agent time limit, tag prefix, run dir).
EXPERIMENTS = {
    "001": {"dataset": ROOT / "datasets" / "terminal-bench-cpu-only", "order": ROOT / "task_order.json",
            "agent_timeout_multiplier": 0.125, "tag": "x001", "runs": ROOT / "runs"},
    "001b": {"dataset": ROOT / "datasets-001b" / "terminal-bench-2-1", "order": ROOT / "001b" / "task_order.json",
             "agent_timeout_multiplier": 1.0, "tag": "x001b", "runs": ROOT / "runs-001b"},
}
SMOKE_DATASET = ROOT / "datasets-smoke" / "terminal-bench-sample"
MODELS = json.loads((ROOT / "configs" / "models.json").read_text())
PROXY_HOST = "172.17.0.1"
# DEVIATIONS.md 2026-12-03 16:30Z: setup (agent install) gets x3 from P2 onwards; the pilot ran at 1.0.
AGENT_SETUP_TIMEOUT_MULTIPLIER = {"smoke": 1.0, "pilot": 1.0, "ext": 3.0, "p2": 3.0, "p3": 3.0, "p4": 3.0}
HARBOR_HARD_TIMEOUT_SEC = 4 * 3600
HARNESSES = ("freehand", "opencode", "freehandplus")
OPENCODE_VERSION = "1.19.6"
CONTEXT = 32768
MAX_OUT = 8192
BAD_OUTCOMES = {"upstream_error", "upstream_eof_without_done"}
INFRA_EXCEPTIONS = {"AgentSetupTimeoutError", "EnvironmentStartTimeoutError", "DockerError", "ContainerError", "EnvironmentBuildError",
                    "VerifierTimeoutError", "VerifierOutputParseError", "RewardFileNotFoundError",
                    "RewardFileEmptyError", "APIConnectionError", "ServiceUnavailableError", "InternalServerError"}
PILOT = {"ranks": "1-10", "concurrency": 3, "models": ["glm47f", "qwen25"], "harnesses": ["freehand", "opencode"],
         "reps": 1, "order_seed": 3122026, "subblocks": 1}
PILOT_001B = dict(PILOT, concurrency=4, models=["glm47f", "qwen3"])
# Protocol model rule: a model replaced after the pilot gets its own pilot, identical except for the model.
REPLACEMENT_PILOT = dict(PILOT, models=["qwen3"])


def utc(ts=None):
    return datetime.fromtimestamp(ts if ts is not None else time.time(), timezone.utc).isoformat(timespec="milliseconds")


def atomic_write(path, obj, mode=0o644):
    tmp = path.with_name(path.name + ".tmp")
    if tmp.exists():
        tmp.unlink()
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def proxy_name(model):
    return f"x001-proxy-{model}"


def agent_config(model, harness, tag, token):
    m = MODELS[model]
    base = f"http://{PROXY_HOST}:{m['proxy_port']}/t/{tag}/v1"
    common = {"model_name": f"x001/{m['served']}", "env": {"X001_TOKEN": token}, "extra_allowed_hosts": [PROXY_HOST]}
    if harness in ("freehand", "freehandplus"):
        name = "freehand.integrations.harbor:FreehandAgent" if harness == "freehand" else "x001_freehand_plus:FreehandPlusAgent"
        return {"name": name, **common, "kwargs": {"provider": "openai-chat", "api_base": base,
                                                    "api_key_env": "X001_TOKEN", "context_window": CONTEXT}}
    provider = {"x001": {"npm": "@ai-sdk/openai-compatible", "name": "x001",
                         "options": {"baseURL": base, "apiKey": "{env:X001_TOKEN}"},
                         "models": {m["served"]: {"name": m["served"], "tool_call": True,
                                                  "limit": {"context": CONTEXT, "output": MAX_OUT}}}}}
    return {"name": "opencode", **common, "kwargs": {"version": OPENCODE_VERSION, "disable_web_search": True,
                                                      "opencode_config": {"provider": provider}}}


class ProxyLogIndex:
    """Incrementally tails each model's proxy log and aggregates records per tag (no full rescans)."""

    def __init__(self, models):
        self.offsets = {m: 0 for m in models}
        self.partial = {m: b"" for m in models}
        self.by_tag = {}

    def refresh(self):
        for m in self.offsets:
            p = LOGS / f"proxy-{m}.jsonl"
            if not p.exists():
                continue
            with open(p, "rb") as f:
                f.seek(self.offsets[m])
                data = self.partial[m] + f.read()
                self.offsets[m] = f.tell()
            lines = data.split(b"\n")
            self.partial[m] = lines.pop()
            for line in lines:
                if not line.strip():
                    continue
                r = json.loads(line)
                t = r.get("tag")
                if not t:
                    continue
                agg = self.by_tag.setdefault(t, {"n": 0, "bad": 0, "http5xx": 0, "prompt": 0, "cached": 0, "completion": 0, "usage_missing": 0})
                agg["n"] += 1
                if r.get("outcome") in BAD_OUTCOMES:
                    agg["bad"] += 1
                if isinstance(r.get("upstream_status"), int) and r["upstream_status"] >= 500:
                    agg["http5xx"] += 1
                u = r.get("usage")
                if u:
                    agg["prompt"] += u.get("prompt_tokens") or 0
                    agg["completion"] += u.get("completion_tokens") or 0
                    agg["cached"] += (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
                else:
                    agg["usage_missing"] += 1

    def get(self, tag):
        return self.by_tag.get(tag, {"n": 0, "bad": 0, "http5xx": 0, "prompt": 0, "cached": 0, "completion": 0, "usage_missing": 0})


def classify(res, rc, proxy):
    """(valid, reward, reason)."""
    if rc == "hard_timeout":
        return False, None, "hard_timeout"
    if res is None:
        return False, None, f"no_trial_result(exit={rc})"
    exc_info = res.get("exception_info")
    exc = exc_info.get("exception_type") if isinstance(exc_info, dict) else None
    rewards = (res.get("verifier_result") or {}).get("rewards")
    reward = rewards.get("reward") if isinstance(rewards, dict) else None
    if exc in INFRA_EXCEPTIONS:
        return False, reward, f"infra_exception:{exc}"
    if proxy["n"] == 0:
        return False, reward, "no_proxy_exchanges"
    if proxy["bad"] or proxy["http5xx"]:
        return False, reward, f"proxy_failures(bad={proxy['bad']},5xx={proxy['http5xx']})"
    if reward is None:
        return False, None, f"no_reward(exit={rc},exception={exc})"
    return True, reward, f"exception:{exc}" if exc else "ok"


class Runner:
    def __init__(self, a):
        self.a = a
        self.exp = EXPERIMENTS[a.experiment]
        self.phase_dir = self.exp["runs"] / a.phase
        (self.phase_dir / "blocks").mkdir(parents=True, exist_ok=True)
        self.token = (ROOT / ".secrets" / "client_token").read_text().strip()
        self.vllm_key = (ROOT / ".secrets" / "vllm_key").read_text().strip()
        self.deadline = datetime.fromisoformat(a.deadline).timestamp() if a.deadline else None
        self.sems = {m: asyncio.Semaphore(a.concurrency) for m in a.models}
        self.running = {m: set() for m in a.models}
        self.procs = set()
        self.tel = None
        self.tel_dir = None
        self.index = ProxyLogIndex(a.models)
        self.log = open(self.phase_dir / "runner.jsonl", "a", buffering=1)

    def event(self, **kw):
        self.log.write(json.dumps({"utc": utc(), "mono": round(time.monotonic(), 3), **kw}) + "\n")
        print(json.dumps(kw), flush=True)

    # ---------------------------------------------------------------- schedule and state
    def harness_orders(self):
        h = sorted(self.a.harnesses)  # canonical: CLI order cannot change the seeded choice
        random.Random(self.a.order_seed).shuffle(h)
        if len(h) != 2:
            return [h] * self.a.subblocks
        return [[h, h[::-1], h[::-1], h][i % 4] for i in range(self.a.subblocks)]

    def subblocks(self):
        if self.a.smoke_tasks:
            tasks = [{"rank": i, "task": t, "category": "smoke", "path": str(SMOKE_DATASET / t)}
                     for i, t in enumerate(self.a.smoke_tasks, start=1)]
        else:
            order = json.loads(self.exp["order"].read_text())["order"]
            lo, hi = (int(x) for x in self.a.ranks.split("-"))
            tasks = [dict(o, path=str(self.exp["dataset"] / o["task"])) for o in order if lo <= o["rank"] <= hi]
        k = self.a.subblocks
        if not tasks or len(tasks) % k:
            sys.exit(f"{len(tasks)} tasks do not split into {k} equal sub-blocks")
        size = len(tasks) // k
        return [tasks[i * size:(i + 1) * size] for i in range(k)]

    def base_tag(self, model, harness, sb, task, rep):
        return f"{self.exp['tag']}-{model}-{harness}-{self.a.phase}-s{sb}-r{task['rank']:02d}-a{rep}"

    def state(self, base):
        """(gen, record) for the latest generation, or None. A directory without a record, or a record
        still 'running' when we are not running it, is an interrupted execution: invalid."""
        for gen in (3, 2, 1):
            d = self.phase_dir / f"{base}-e{gen}"
            if not d.exists():
                continue
            p = d / "attempt.json"
            rec = json.loads(p.read_text()) if p.exists() else {"status": "invalid", "reason": "crashed_before_record"}
            if rec.get("status") == "running":
                rec.update(status="invalid", reason="interrupted")
                atomic_write(p, {**rec, "id": f"{base}-e{gen}"})
            return gen, rec
        return None

    @staticmethod
    def exception_type(rec):
        """Structured Harbor exception type of an execution: from the record, else from its trial result."""
        if rec.get("exception_type"):
            return rec["exception_type"]
        rp = rec.get("result_path")
        if rp and Path(rp).exists():
            info = json.loads(Path(rp).read_text()).get("exception_info")
            return info.get("exception_type") if isinstance(info, dict) else None
        return None

    def repair_eligible(self, base, gen, rec):
        """Fail-closed e3 gate: --repair, a declared cell, invalid at exactly e2, with exactly
        AgentSetupTimeoutError (the protocol's repaired rerun of pilot infrastructure failures)."""
        return (self.a.repair and base in self.a.repair_cells and gen == 2 and rec.get("status") != "valid"
                and self.exception_type(rec) == "AgentSetupTimeoutError")

    def needs_run(self, base):
        st = self.state(base)
        if st is None:
            return 1
        gen, rec = st
        if rec.get("status") == "valid":
            return None
        if gen < 2:
            return gen + 1
        return 3 if self.repair_eligible(base, gen, rec) else None

    # ---------------------------------------------------------------- process and container control
    async def stop_group(self, proc):
        for sig, wait in ((signal.SIGTERM, 20), (signal.SIGKILL, 5)):
            try:
                os.killpg(proc.pid, sig)
            except ProcessLookupError:
                return
            try:
                await asyncio.wait_for(proc.wait(), wait)
                return
            except asyncio.TimeoutError:
                continue

    @staticmethod
    def containers_with_prefix(prefixes):
        r = subprocess.run(["docker", "ps", "-a", "--format", "{{.ID}} {{.Names}}"], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"docker ps failed: {r.stderr.strip()[:200]}")
        out = []
        for line in r.stdout.splitlines():
            cid, _, name = line.partition(" ")
            if any(name.startswith(p) for p in prefixes):
                out.append((cid, name))
        return out

    def remove_containers(self, prefixes):
        """Remove every container whose name starts with one of the prefixes; return what was removed and
        what (if anything) survived. Harbor names a trial's containers '<trial name lowercased>__...'."""
        found = self.containers_with_prefix(prefixes)
        if found:
            r = subprocess.run(["docker", "rm", "-f", *[c for c, _ in found]], capture_output=True, text=True)
            if r.returncode != 0:
                self.event(kind="docker_rm_failed", error=r.stderr.strip()[:200])
        survivors = self.containers_with_prefix(prefixes)
        return [n for _, n in found], [n for _, n in survivors]

    async def shutdown(self, why):
        self.event(kind="shutdown", why=why, live=len(self.procs))
        await asyncio.gather(*(self.stop_group(p) for p in list(self.procs)))

    # ---------------------------------------------------------------- telemetry, metrics, health
    def start_telemetry(self):
        """Singleton per phase: any sampler left by a crashed runner is stopped first. Each start writes to
        its own directory telemetry/<utc>/, and is accepted only once it has produced fresh samples."""
        pattern = f"x001_telemetry.py {self.phase_dir}/telemetry/"
        for sig in (signal.SIGTERM, signal.SIGKILL):
            pids = subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True).stdout.split()
            for pid in pids:
                try:
                    os.killpg(int(pid), sig)
                except (ProcessLookupError, PermissionError):
                    pass
            for _ in range(20):
                if not subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True).stdout.split():
                    break
                time.sleep(0.5)
        if subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True).stdout.split():
            raise SystemExit("a stale telemetry sampler would not exit")
        self.tel_dir = self.phase_dir / "telemetry" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        t0 = time.monotonic()
        self.tel = subprocess.Popen([str(VENV / "python"), str(HERE / "x001_telemetry.py"), str(self.tel_dir)], start_new_session=True)
        while time.monotonic() < t0 + 30:
            if all(self.samples(f, t0, time.monotonic() + 1) for f in ("gpu.jsonl", "host.jsonl")):
                return
            time.sleep(1)
        raise SystemExit("telemetry produced no fresh samples within 30 s")

    def stop_telemetry(self):
        if self.tel and self.tel.poll() is None:
            os.killpg(self.tel.pid, signal.SIGTERM)
            try:
                self.tel.wait(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(self.tel.pid, signal.SIGKILL)

    def samples(self, name, m0, m1, tel_dir=None):
        """Rows from ONE sampler run (the current one unless a round recorded another)."""
        out = []
        p = Path(tel_dir or self.tel_dir) / name
        if p.exists():
            with open(p) as f:
                for line in f:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    if m0 <= r.get("mono", -1) <= m1:
                        out.append(r)
        return out

    def telemetry_problems(self, m0, m1, tel_dir):
        dur = max(1.0, m1 - m0)
        gpu = self.samples("gpu.jsonl", m0, m1, tel_dir)
        host = self.samples("host.jsonl", m0, m1, tel_dir)
        probs = []
        for g in sorted({MODELS[m]["gpu"] for m in self.a.models}):
            rows = [r for r in gpu if r.get("gpu") == g]
            secs = {int(r["mono"]) for r in rows}  # unique seconds: duplicate samplers cannot inflate coverage
            if len(secs) < 0.9 * dur:
                probs.append(f"gpu{g}_coverage={len(secs)}/{dur:.0f}")
            if any(r.get("gap_s") for r in rows):
                probs.append(f"gpu{g}_gap")
        if any("error" in r for r in gpu):
            probs.append("gpu_sampler_errors")
        if len({int(r["mono"]) for r in host}) < 0.9 * dur:
            probs.append(f"host_coverage={len({int(r['mono']) for r in host})}/{dur:.0f}")
        if str(tel_dir) != str(self.tel_dir) or self.tel.poll() is not None:
            probs.append("telemetry_not_continuous")  # the round's sampler is not the live one
        return probs

    def vllm_metric(self, model, name):
        """Sum of the exact series; raises if the series is absent (absence is not zero)."""
        port = MODELS[model]["vllm_port"]
        req = urllib.request.Request(f"http://127.0.0.1:{port}/metrics", headers={"Authorization": f"Bearer {self.vllm_key}"})
        with urllib.request.urlopen(req, timeout=15) as r:
            vals = [float(line.rsplit(" ", 1)[1]) for line in r.read().decode().splitlines()
                    if not line.startswith("#") and line.split("{", 1)[0].split(" ", 1)[0] == name]
        if not vals:
            raise RuntimeError(f"metric {name} missing on {model}")
        return sum(vals)

    def proxy_state(self, model):
        r = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}} {{.RestartCount}} {{.State.StartedAt}}", proxy_name(model)],
                           capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else f"inspect_failed:{r.stderr.strip()[:80]}"

    def recorder_problems(self, t0_utc):
        bad = []
        for m in self.a.models:
            p = LOGS / f"proxy-{m}.jsonl.health"
            if p.exists():
                bad += [ln for ln in p.read_text().splitlines() if json.loads(ln).get("utc", "") >= t0_utc]
        return bad

    def barrier(self, model):
        """Proxy write barrier: returns only after every record queued before it has been written."""
        req = urllib.request.Request(f"http://{PROXY_HOST}:{MODELS[model]['proxy_port']}/x001/barrier", data=b"", method="POST",
                                     headers={"Authorization": f"Bearer {self.token}"})
        with urllib.request.urlopen(req, timeout=120) as r:
            out = json.loads(r.read())
        if r.status != 200:
            raise RuntimeError(f"barrier failed on {model}: {out}")
        return out

    def reclassify(self, executions):
        """After the block barrier, re-judge every execution of the round with the complete proxy evidence."""
        self.index.refresh()
        changed = []
        for tag in executions:
            p = self.phase_dir / tag / "attempt.json"
            if not p.exists():
                continue
            rec = json.loads(p.read_text())
            proxy = self.index.get(tag)
            if rec.get("status") == "valid" and (proxy["n"] == 0 or proxy["bad"] or proxy["http5xx"]):
                rec.update(status="invalid", proxy=proxy, reason=f"late_proxy_failures(bad={proxy['bad']},5xx={proxy['http5xx']},n={proxy['n']})")
                atomic_write(p, rec)
                changed.append(tag)
            elif rec.get("proxy") != proxy:
                rec["proxy"] = proxy
                atomic_write(p, rec)
        return changed

    def reset_prefix_cache(self, model):
        port = MODELS[model]["vllm_port"]
        req = urllib.request.Request(f"http://127.0.0.1:{port}/reset_prefix_cache", data=b"", method="POST",
                                     headers={"Authorization": f"Bearer {self.vllm_key}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            if r.status != 200:
                raise SystemExit(f"prefix cache reset failed for {model}: HTTP {r.status}")

    # ---------------------------------------------------------------- one execution
    async def execute(self, model, harness, sb, task, rep, gen, windows):
        base = self.base_tag(model, harness, sb, task, rep)
        tag = f"{base}-e{gen}"
        d = self.phase_dir / tag
        async with self.sems[model]:
            d.mkdir(parents=True, exist_ok=False)
            rec = {"id": tag, "attempt": base, "generation": gen, "model": model, "gpu": MODELS[model]["gpu"],
                   "harness": harness, "phase": self.a.phase, "subblock": sb, "rank": task["rank"], "task": task["task"],
                   "category": task["category"], "rep": rep, "utc_start": utc(), "mono_start": time.monotonic(),
                   "co_runners_at_start": sorted(x for m in self.running for x in self.running[m]), "status": "running"}
            atomic_write(d / "attempt.json", rec)
            cfg = {"job_name": tag, "jobs_dir": str(d / "jobs"), "n_attempts": 1, "n_concurrent_trials": 1,
                   "agent_timeout_multiplier": self.exp["agent_timeout_multiplier"],
                   "agent_setup_timeout_multiplier": (3.0 if gen == 3 or self.a.experiment == "001b"
                                                      else AGENT_SETUP_TIMEOUT_MULTIPLIER[self.a.phase]), "quiet": True,
                   "agents": [agent_config(model, harness, tag, self.token)], "tasks": [{"path": task["path"]}]}
            atomic_write(d / "config.json", cfg, mode=0o600)
            self.running[model].add(tag)
            w = windows.setdefault(model, [rec["mono_start"], None])
            w[0] = min(w[0], rec["mono_start"])
            self.event(kind="start", id=tag)
            rc = None
            try:
                with open(d / "harbor.log", "w") as logf:
                    proc = await asyncio.create_subprocess_exec(
                        str(VENV / "harbor"), "run", "-c", str(d / "config.json"), "-y", "-q", cwd=str(ROOT),
                        env=dict(os.environ, PYTHONPATH=str(HERE)), stdout=logf, stderr=subprocess.STDOUT,
                        start_new_session=True)
                    self.procs.add(proc)
                    try:
                        rc = await asyncio.wait_for(proc.wait(), HARBOR_HARD_TIMEOUT_SEC)
                    except asyncio.TimeoutError:
                        await self.stop_group(proc)
                        rc = "hard_timeout"
                    except asyncio.CancelledError:
                        await self.stop_group(proc)
                        raise
                    finally:
                        self.procs.discard(proc)
            finally:
                self.running[model].discard(tag)
                m_end = time.monotonic()
                w[1] = max(w[1] or m_end, m_end)
                jobs = d / "jobs" / tag
                trials = [p.name.lower() + "__" for p in jobs.iterdir() if p.is_dir()] if jobs.exists() else []
                try:
                    removed, survivors = self.remove_containers(trials) if trials else ([], [])
                except RuntimeError as e:
                    removed, survivors = [], [f"cleanup_failed:{e}"]
                hits = sorted(jobs.glob("*/result.json")) if jobs.exists() else []
                res = json.loads(hits[0].read_text()) if len(hits) == 1 else None
                await asyncio.to_thread(self.barrier, model)  # every record of this execution is on disk
                self.index.refresh()
                proxy = self.index.get(tag)
                valid, reward, reason = classify(res, rc, proxy)
                if survivors:
                    valid, reason = False, f"containers_survived:{survivors}"
                rec.update(utc_end=utc(), mono_end=m_end, duration_s=round(m_end - rec["mono_start"], 1), harbor_exit=rc,
                           result_path=str(hits[0]) if len(hits) == 1 else None, reward=reward,
                           passed=bool(valid and reward is not None and float(reward) == 1.0), reason=reason,
                           containers_removed=removed, proxy=proxy, harbor_tokens=(res or {}).get("agent_result"),
                           exception_type=((res or {}).get("exception_info") or {}).get("exception_type")
                           if isinstance((res or {}).get("exception_info"), dict) else None,
                           status="valid" if valid else "invalid")
                atomic_write(d / "attempt.json", rec)
                self.event(kind="end", id=tag, status=rec["status"], reward=reward, reason=reason, duration_s=rec["duration_s"])

    # ---------------------------------------------------------------- one harness block
    def block_path(self, sb, harness, rnd):
        return self.phase_dir / "blocks" / f"s{sb}-{harness}-r{rnd}.json"

    def validate(self, bs, tasks):
        """Return a list of problems for a block round described by its durable state bs."""
        probs = []
        probs += [f"recorder:{p}" for p in self.recorder_problems(bs["utc_start"])]
        for m in self.a.models:
            now = self.proxy_state(m)
            if now != bs["proxy_state"].get(m) or not now.startswith("true"):
                probs.append(f"proxy_changed:{m}:{bs['proxy_state'].get(m)}->{now}")
        probs += self.telemetry_problems(bs["mono_start"], bs.get("mono_end") or time.monotonic(), bs.get("tel_dir"))
        bs["preemptions"] = {}
        for m in self.a.models:
            pre = (bs.get("preempt_pre") or {}).get(m)
            try:
                post = self.vllm_metric(m, "vllm:num_preemptions_total")
            except Exception as e:
                probs.append(f"preempt_unreadable:{m}:{e}")
                continue
            if pre is None or post < pre:
                probs.append(f"preempt_unknown:{m}")
            else:
                bs["preemptions"][m] = post - pre
        try:
            _, survivors = self.remove_containers([t["task"].lower() + "__" for t in tasks])
        except RuntimeError as e:
            survivors = [f"cleanup_failed:{e}"]
        if survivors:
            probs.append(f"block_containers_survived:{survivors}")
        return probs

    def invalidate_executions(self, executions, why):
        """Invalidate exactly the executions of one round (idempotent; later generations are untouched)."""
        for tag in executions:
            p = self.phase_dir / tag / "attempt.json"
            if p.exists():
                rec = json.loads(p.read_text())
                if rec.get("status") == "valid":
                    rec.update(status="invalid", reason=f"block_invalid({why}):{rec.get('reason')}")
                    atomic_write(p, rec)

    def invalidate_cells(self, sb, harness, tasks, why):
        """Whole-block rule: every cell's latest VALID generation is invalidated, wherever it ran."""
        tags = []
        for m in self.a.models:
            for t in tasks:
                for rep in range(1, self.a.reps + 1):
                    st = self.state(self.base_tag(m, harness, sb, t, rep))
                    if st and st[1].get("status") == "valid":
                        tags.append(f"{self.base_tag(m, harness, sb, t, rep)}-e{st[0]}")
        self.invalidate_executions(tags, why)

    def resume_check(self, sb, harness, tasks):
        """Every round file of this block that did not reach 'reset' is handled now, from its own records:
        running/executed -> validate from logs, then invalidate; invalid -> (re)apply its invalidation;
        validated -> perform the missing cache reset."""
        for p in sorted((self.phase_dir / "blocks").glob(f"s{sb}-{harness}-r*.json")):
            bs = json.loads(p.read_text())
            if bs["state"] in ("reset", "invalid_applied"):
                continue
            if bs["state"] == "validated":
                for m in self.a.models:
                    self.reset_prefix_cache(m)
                bs["state"] = "reset"
                atomic_write(p, bs)
                continue
            if bs["state"] in ("running", "executed"):
                for m in self.a.models:
                    self.barrier(m)
                probs = self.validate(bs, tasks) + ["resumed_after_crash"]
                bs.update(state="invalid", problems=probs)
                atomic_write(p, bs)
            self.apply_invalid(sb, harness, tasks, bs, p, "resume")
            self.event(kind="block_invalid_on_resume", file=p.name, problems=bs.get("problems"))

    def apply_invalid(self, sb, harness, tasks, bs, path, why):
        """Same path for live and resumed invalid rounds: whole-block invalidation (every cell's latest
        valid generation), then both prefix caches reset, and only then the final state."""
        self.invalidate_cells(sb, harness, tasks, f"{why}:" + ";".join(bs.get("problems") or [])[:200])
        for m in self.a.models:
            self.reset_prefix_cache(m)
        bs["state"] = "invalid_applied"
        atomic_write(path, bs)

    def final_invalid(self, sb, harness, tasks):
        out = []
        for m in self.a.models:
            for t in tasks:
                for rep in range(1, self.a.reps + 1):
                    st = self.state(self.base_tag(m, harness, sb, t, rep))
                    if st and st[1].get("status") != "valid" and st[0] >= 2 and not (
                            st[0] == 2 and self.repair_eligible(self.base_tag(m, harness, sb, t, rep), *st)):
                        out.append(f"{self.base_tag(m, harness, sb, t, rep)}-e{st[0]}")
        return out

    async def run_block(self, sb, harness, tasks):
        """Rounds continue while any cell still has a generation left (at most 3 rounds: e1, then e2 for
        individually invalid cells, then e2 for cells invalidated by a later block failure)."""
        self.resume_check(sb, harness, tasks)
        for rnd in range(1, 4):
            jobs = [(m, t, rep, g) for m in self.a.models for t in tasks for rep in range(1, self.a.reps + 1)
                    if (g := self.needs_run(self.base_tag(m, harness, sb, t, rep))) is not None]
            if not jobs:
                break
            n = 1 + len(list((self.phase_dir / "blocks").glob(f"s{sb}-{harness}-r*.json")))
            bp = self.phase_dir / "blocks" / f"s{sb}-{harness}-r{n}.json"
            executions = [self.base_tag(m, harness, sb, t, rep) + f"-e{g}" for m, t, rep, g in jobs]
            bs = {"subblock": sb, "harness": harness, "round": n, "state": "running", "utc_start": utc(),
                  "mono_start": time.monotonic(), "gpu_of_model": {m: MODELS[m]["gpu"] for m in self.a.models},
                  "proxy_state": {m: self.proxy_state(m) for m in self.a.models},
                  "preempt_pre": {m: self.vllm_metric(m, "vllm:num_preemptions_total") for m in self.a.models},
                  "executions": executions, "tel_dir": str(self.tel_dir)}
            atomic_write(bp, bs)
            windows = {}
            self.event(kind="block_start", subblock=sb, harness=harness, round=n, executions=len(jobs))
            await asyncio.gather(*(self.execute(m, harness, sb, t, rep, g, windows) for m, t, rep, g in jobs))
            bs.update(state="executed", mono_end=time.monotonic(), utc_end=utc(), model_windows_mono=windows)
            atomic_write(bp, bs)
            for m in self.a.models:
                self.barrier(m)
            late = self.reclassify(executions)
            probs = self.validate(bs, tasks)
            bs.update(state="invalid" if probs else "validated", problems=probs, late_invalid=late)
            atomic_write(bp, bs)
            if probs:
                self.apply_invalid(sb, harness, tasks, bs, bp, "live")
                if self.tel.poll() is not None or "telemetry_not_continuous" in probs:
                    self.start_telemetry()
            else:
                for m in self.a.models:
                    self.reset_prefix_cache(m)
                bs["state"] = "reset"
                atomic_write(bp, bs)
            self.event(kind="block_end", subblock=sb, harness=harness, round=n, problems=probs,
                       late_invalid=late, preemptions=bs.get("preemptions"))
        return self.final_invalid(sb, harness, tasks)

    # ---------------------------------------------------------------- main
    def pending_per_model(self, sb, harnesses, tasks):
        return max(sum(1 for h in harnesses for t in tasks for rep in range(1, self.a.reps + 1)
                       if self.needs_run(self.base_tag(m, h, sb, t, rep)) is not None) for m in self.a.models)

    async def main(self):
        loop = asyncio.get_running_loop()
        me = asyncio.current_task()
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            loop.add_signal_handler(sig, me.cancel)
        try:
            self.start_telemetry()
            self.event(kind="run_start", args=vars(self.a), models={m: MODELS[m] for m in self.a.models},
                       harness_orders=self.harness_orders())
            for sb, (tasks, order) in enumerate(zip(self.subblocks(), self.harness_orders()), start=1):
                need = math.ceil(self.pending_per_model(sb, order, tasks) / self.a.concurrency) * self.a.reserve_per_wave_sec
                left = self.deadline - time.time() if self.deadline else float("inf")
                if need > left:
                    self.event(kind="stop_budget", subblock=sb, need_s=need, left_s=round(left))
                    break
                for harness in order:
                    bad = await self.run_block(sb, harness, tasks)
                    if bad:
                        self.event(kind="final_invalid_cells", subblock=sb, harness=harness, cells=bad)
                        if self.a.phase in ("pilot", "ext"):
                            # The protocol needs infrastructure failures repaired before the pilot is judged.
                            self.event(kind="phase_incomplete", reason="final invalid cells in pilot")
                            raise SystemExit(4)
        except BaseException as e:
            await self.shutdown(type(e).__name__)
            raise
        finally:
            self.stop_telemetry()
            self.event(kind="run_end")


def parse():
    p = argparse.ArgumentParser()
    p.add_argument("--experiment", default="001", choices=sorted(EXPERIMENTS))
    p.add_argument("--phase", required=True, choices=["smoke", "pilot", "ext", "p2", "p3", "p4"])
    p.add_argument("--models", required=True, type=lambda s: s.split(","))
    p.add_argument("--harnesses", required=True, type=lambda s: s.split(","))
    p.add_argument("--ranks", help="inclusive rank range in task_order.json, e.g. 1-10")
    p.add_argument("--smoke-tasks", type=lambda s: s.split(","), help="smoke phase only: sample-dataset task names")
    p.add_argument("--subblocks", type=int, default=1)
    p.add_argument("--concurrency", type=int, required=True)
    p.add_argument("--reps", type=int, default=1)
    p.add_argument("--order-seed", type=int, default=3122026)
    p.add_argument("--deadline", help="UTC ISO time by which the phase must end")
    p.add_argument("--reserve-per-wave-sec", type=float, default=0)
    p.add_argument("--repair", action="store_true", help="pilot/ext only: allow one repaired rerun (e3) of declared cells")
    p.add_argument("--repair-cells", type=lambda s: sorted(set(s.split(","))), default=[],
                   help="frozen allowlist of attempt base tags eligible for e3 (as declared in DEVIATIONS.md)")
    a = p.parse_args()
    if a.repair and (a.phase not in ("pilot", "ext") or not a.repair_cells):
        p.error("--repair is only for the pilot and its extension, and needs --repair-cells")
    if (a.phase == "smoke") != bool(a.smoke_tasks) or not (a.smoke_tasks or a.ranks):
        p.error("--smoke-tasks is for the smoke phase only, and every other phase needs --ranks")
    for m in a.models:
        if m not in MODELS or not isinstance(MODELS[m].get("sampling"), dict):
            p.error(f"model {m} is not runnable (unknown, or its sampling is not frozen yet)")
    if len(set(a.harnesses)) != len(a.harnesses) or any(h not in HARNESSES for h in a.harnesses):
        p.error("harnesses must be distinct and known")
    if a.phase == "pilot":
        got = {"ranks": a.ranks, "concurrency": a.concurrency, "models": sorted(a.models), "harnesses": sorted(a.harnesses),
               "reps": a.reps, "order_seed": a.order_seed, "subblocks": a.subblocks}
        allowed = (PILOT, REPLACEMENT_PILOT) if a.experiment == "001" else (PILOT_001B,)
        if got not in allowed:
            p.error(f"pilot for {a.experiment} must be one of {allowed}, got {got}")
    if a.phase == "p2" and not (a.subblocks == 4 and sorted(a.harnesses) == ["freehand", "opencode"] and a.reps == 1
                                and a.order_seed == 3122026 and a.deadline and a.reserve_per_wave_sec > 0):
        p.error("P2 requires 4 sub-blocks, freehand+opencode, 1 rep, seed 3122026, a deadline and a positive reserve")
    return a


if __name__ == "__main__":
    asyncio.run(Runner(parse()).main())
