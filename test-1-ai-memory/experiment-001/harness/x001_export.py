#!/usr/bin/env python3
"""Export an experiment's runs into the published results schema (1.0) plus sanitised replay traces.

  x001_export.py --experiment 001|001b --out DIR [--phases pilot,p2,p3,p4]

Writes DIR/results.json (configurations, tasks, blocks, attempts, economics placeholders) and
DIR/traces/<attempt-id>.jsonl (one replay event per line). Only the FINAL generation of each attempt
is an attempt; earlier generations are listed under "replaced_executions" with their reasons.

Sanitisation (traces and results): client IPs and ports are dropped; absolute host paths are
rewritten (/home/<user>/ -> ~/); bearer tokens and any 'Authorization' values never appear in the
logs, but the exporter also refuses to write any line that matches a token-like pattern.
Energy: per model and harness block, the trapezoid integral of the GPU's power over that model's
monotonic window, read from the block's own telemetry directory (as recorded in the block file).
"""
import argparse
import glob
import json
import os
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path.home() / "x001"
EXP = {"001": {"runs": ROOT / "runs", "tag": "x001", "tasks": ROOT / "tasks.json", "order": ROOT / "task_order.json"},
       "001b": {"runs": ROOT / "runs-001b", "tag": "x001b", "tasks": ROOT / "001b" / "tasks.json", "order": ROOT / "001b" / "task_order.json"}}
REDACT = [  # (pattern, replacement): generic secret shapes and private infrastructure details
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "[REDACTED_PEM]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), "[REDACTED_JWT]"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{12,}"), "Bearer [REDACTED]"),
    (re.compile(r"\b(sk-(proj-)?[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|npm_[A-Za-z0-9]{20,}|gk_[0-9a-f]{20,}|xox[abp]-[A-Za-z0-9-]{10,})"), "[REDACTED_TOKEN]"),
    (re.compile(r'(?i)("(?:password|passwd|secret|api[_-]?key|access[_-]?key|token|auth|credential)s?"\s*:\s*)"[^"]*"'), r'\1"[REDACTED]"'),
    (re.compile(r"(?i)('(?:password|passwd|secret|api[_-]?key|access[_-]?key|token|auth|credential)s?'\s*:\s*)'[^']*'"), r"\1'[REDACTED]'"),
    (re.compile(r"""(?i)(["']authorization["']\s*:\s*)(["'])[^"']*\2"""), r"\1\2[REDACTED]\2"),
    (re.compile(r"(?i)\b(authorization\s*[:=]\s*)digest\b[^\r\n]*"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b(authorization\s*[:=]\s*)[^\r\n\"',}]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^\s/:@]+:[^\s/@]+@"), r"\1[REDACTED]@"),
    (re.compile(r"(?i)\b(password|passwd|secret|api[_-]?key|access[_-]?key|token)(\s*[=:]\s*)([^\s\"',;}]{4,})"), r"\1\2[REDACTED]"),
    (re.compile(r"(?i)\b([A-Z0-9_]*(?:PASS|PASSWORD|PASSWD|SECRET|TOKEN|API_KEY|ACCESS_KEY|PRIVATE_KEY))(\s*=\s*)('[^']*'|\"[^\"]*\"|\S+)"), r"\1\2[REDACTED]"),
    (re.compile(r"\b127\.\d{1,3}\.\d{1,3}\.\d{1,3}\b"), "[LOOPBACK_IP]"),
    (re.compile(r"(?i)(?<![0-9a-f:])(::1|fe80:[0-9a-f:]*|f[cd][0-9a-f]{2}:[0-9a-f:]*)(?![0-9a-f:])"), "[PRIVATE_IPV6]"),
    (re.compile(r"\b(10\.\d{1,3}|172\.(1[6-9]|2\d|3[01])|192\.168|100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\.\d{1,3}\.\d{1,3}\b"), "[PRIVATE_IP]"),
    (re.compile(r"/(home|Users)/[A-Za-z0-9._-]+/"), "~/"),
    (re.compile(r"/root/"), "~root/"),
    (re.compile(r"\b[0-9a-f]{48}\b"), "[REDACTED_HEX48]"),
]
OWN_SECRETS = [p.read_text().strip() for p in (ROOT / ".secrets").glob("*") if p.is_file()] if (ROOT / ".secrets").exists() else []
TRACE_TEXT_CAP = 2000


CREDENTIAL_LINE_RE = re.compile(r"(?i)(authorization|password|passwd|secret|api[_-]?key|apikey|access[_-]?key|"
                                r"private[ _-]?key|bearer\s|token\s*[=:\"']|cookie\s*[:=])")


def sanitize_text(t):
    """Pattern redaction, then a fail-safe line rule: any line that still mentions a credential keyword is
    replaced in full (partial redaction of oddly quoted or escaped values can never leak the remainder)."""
    if not isinstance(t, str):
        return t
    for rx, rep in REDACT:
        t = rx.sub(rep, t)
    out, in_key, flagged = [], False, False
    for line in t.split("\n"):
        if in_key:  # inside a private key: redact through END, or to end of text if truncated
            out.append("[LINE REDACTED: key material]")
            in_key = "-----END" not in line
            continue
        if "-----BEGIN" in line and "KEY" in line.upper():
            out.append("[LINE REDACTED: key material]")
            in_key = "-----END" not in line
            continue
        if CREDENTIAL_LINE_RE.search(line):
            out.append("[LINE REDACTED: credential-shaped]")
            flagged = True
            continue
        if flagged and line[:1] in (" ", "\t") and line.strip():  # folded continuation of a credential line
            out.append("[LINE REDACTED: credential continuation]")
            continue
        flagged = False
        out.append(line)
    return "\n".join(out)


RESIDUAL = [re.compile(p) for p in (r"-----BEGIN [A-Z ]*PRIVATE KEY-----", r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.",
                                     r"\b(sk-(proj-)?[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})",
                                     r"(?i)://[^\s/:@]+:[^\s/@]+@",
                                     r"(?i)authorization[\"']?\s*[:=]\s*[\"']?(basic|bearer|token|digest)\s+\S{4,}")]
SECRET_KEY_RE = re.compile(r"(?i)^(authorization|proxy-authorization|cookie|set-cookie|x-api-key|api[_-]?key|access[_-]?key|"
                           r"secret|password|passwd|token|auth|credentials?)$")


def clean(obj):
    """Redact secret shapes and private details everywhere; refuse outright if one of OUR secrets appears."""
    raw = json.dumps(obj, ensure_ascii=False)
    if any(sec and sec in raw for sec in OWN_SECRETS):
        raise SystemExit("export refused: one of the experiment's own secrets reached the output")
    def walk(x):
        if isinstance(x, dict):  # secret-bearing keys lose their whole value, whatever its shape
            return {k: ("[REDACTED]" if isinstance(k, str) and SECRET_KEY_RE.match(k) else walk(v)) for k, v in x.items()}
        if isinstance(x, list):
            return [walk(v) for v in x]
        return sanitize_text(x)
    out = walk(obj)
    residual = json.dumps(out, ensure_ascii=False)
    for rx in RESIDUAL:  # fail closed: anything secret-shaped that survived redaction stops the export
        if rx.search(residual):
            raise SystemExit(f"export refused: residual secret-shaped text matched {rx.pattern[:40]}")
    return out


def energy_wh(tel_dir, gpu, m0, m1):
    p = Path(tel_dir) / "gpu.jsonl"
    rows = []
    if p.exists():
        for line in open(p):
            r = json.loads(line)
            if r.get("gpu") == gpu and m0 <= r.get("mono", -1) <= m1:
                rows.append((r["mono"], r["power_avg_w"]))
    rows.sort()
    if len(rows) < 0.9 * max(1.0, m1 - m0) or any(b[0] - a[0] > 2.5 for a, b in zip(rows, rows[1:])):
        return None, len(rows)  # fail closed: insufficient or gappy telemetry is unknown energy, not zero
    j = sum(0.5 * (a[1] + b[1]) * (b[0] - a[0]) for a, b in zip(rows, rows[1:]))
    return round(j / 3600, 3), len(rows)


MIRROR_RE = re.compile(r"Failed to fetch \S+\s+(404|5\d\d)\b")


SETUP_EXCEPTION_TYPES = {"NonZeroAgentExitCodeError", "AgentSetupError", "AgentInstallError"}


def not_applicable(gen_records):
    """001b v1.3: EXACTLY e1 and e2 exist (no e3) and BOTH failed before the agent ran (agent_setup present,
    no agent_execution, zero proxy exchanges), with a setup exception type and a package-mirror fetch error
    in its message. Returns (bool, evidence)."""
    gens = sorted(gen_records, key=lambda r: r["generation"])
    if [r["generation"] for r in gens] != [1, 2]:
        return False, None
    evidence = []
    for r in gens[:2]:
        rp = r.get("result_path")
        res = json.loads(Path(rp).read_text()) if rp and Path(rp).exists() else {}
        info = res.get("exception_info") if isinstance(res.get("exception_info"), dict) else {}
        msg = info.get("exception_message") or ""
        m = MIRROR_RE.search(msg)
        if (r.get("status") == "valid" or (r.get("proxy") or {}).get("n", 0) != 0 or res.get("agent_execution")
                or not res.get("agent_setup") or info.get("exception_type") not in SETUP_EXCEPTION_TYPES or not m):
            return False, None
        evidence.append({"execution": r["id"], "exception_type": info.get("exception_type"), "mirror_error": m.group(0)})
    return True, evidence


def proxy_records(models):
    by_tag = defaultdict(list)
    for m in models:
        p = ROOT / "logs" / f"proxy-{m}.jsonl"
        if p.exists():
            for line in open(p):
                r = json.loads(line)
                if r.get("tag"):
                    by_tag[r["tag"]].append(r)
    return by_tag


def trace_events(records):
    """Replay events from an execution's proxy exchanges, in order."""
    ev, seq = [], 0
    t0 = None
    for r in sorted(records, key=lambda r: r.get("utc_start", "")):
        q = r.get("request") or {}
        msgs = q.get("messages") or []
        resp = r.get("response") or {}
        if isinstance(resp, dict) and "choices" in resp:
            msg = (resp["choices"] or [{}])[0].get("message", {})
            content, reasoning = msg.get("content"), msg.get("reasoning_content") or msg.get("reasoning")
            calls = [{"id": t.get("id"), "name": t["function"]["name"], "arguments": t["function"]["arguments"]} for t in msg.get("tool_calls") or []]
            finish = (resp["choices"] or [{}])[0].get("finish_reason")
        elif isinstance(resp, dict) and "0" in resp:
            c = resp["0"]
            content, reasoning, calls, finish = c.get("content"), c.get("reasoning"), c.get("tool_calls"), c.get("finish_reason")
        else:
            content, reasoning, calls, finish = None, None, [], None
        t0 = t0 or r.get("utc_start")
        last = msgs[-1] if msgs else {}
        if last.get("role") == "tool":
            ev.append({"seq": seq, "utc": r.get("utc_start"), "type": "tool_result", "call_id": last.get("tool_call_id"),
                       "content": (last.get("content") if isinstance(last.get("content"), str) else json.dumps(last.get("content")))[:TRACE_TEXT_CAP]})
            seq += 1
        u = r.get("usage") or {}
        ev.append({"seq": seq, "utc": r.get("utc_start"), "type": "model_turn", "outcome": r.get("outcome"),
                   "status": r.get("upstream_status"), "context_tokens": u.get("prompt_tokens"), "output_tokens": u.get("completion_tokens"),
                   "latency_ms": r.get("total_ms"), "finish": finish, "reasoning": (reasoning or "")[:TRACE_TEXT_CAP],
                   "content": (content or "")[:TRACE_TEXT_CAP],
                   "tool_calls": [dict(c, arguments=(c.get("arguments") or "")[:TRACE_TEXT_CAP]) for c in (calls or [])]})
        seq += 1
        if r.get("upstream_status") == 400 and "maximum context length" in json.dumps(resp):
            ev.append({"seq": seq, "utc": r.get("utc_start"), "type": "context_overflow"})
            seq += 1
    return ev


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--experiment", required=True, choices=sorted(EXP))
    ap.add_argument("--out", required=True)
    ap.add_argument("--phases", default="pilot,ext,p2,p3,p4")
    a = ap.parse_args()
    e = EXP[a.experiment]
    out = Path(a.out)
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"export refused: {out} is not empty (stale traces would be published)")
    (out / "traces").mkdir(parents=True, exist_ok=True)
    models_cfg = json.loads((ROOT / "configs" / "models.json").read_text())
    tasks = {t["task"]: t for t in json.loads(e["tasks"].read_text())}
    order = {o["task"]: o for o in json.loads(e["order"].read_text())["order"]}
    attempts, replaced, blocks, configs, gens_all = {}, [], [], {}, defaultdict(list)
    for phase in a.phases.split(","):
        pdir = e["runs"] / phase
        for p in glob.glob(str(pdir / f"{e['tag']}-*" / "attempt.json")):
            r = json.loads(Path(p).read_text())
            k = r["attempt"]
            gens_all[k].append(r)
            if k not in attempts or r["generation"] > attempts[k]["generation"]:
                if k in attempts:
                    replaced.append({"id": attempts[k]["id"], "reason": attempts[k].get("reason")})
                attempts[k] = r
            else:
                replaced.append({"id": r["id"], "reason": r.get("reason")})
        for bp in sorted(glob.glob(str(pdir / "blocks" / "*.json"))):
            b = json.loads(Path(bp).read_text())
            rec = {"id": f"{phase}-{Path(bp).stem}", "phase": phase, "subblock": b["subblock"], "harness": b["harness"],
                   "round": b["round"], "state": b["state"], "problems": b.get("problems"), "preemptions": b.get("preemptions"),
                   "utc_start": b.get("utc_start"), "utc_end": b.get("utc_end"), "energy": {}}
            for m, w in (b.get("model_windows_mono") or {}).items():
                if b["state"] == "reset" and w and w[1] and b.get("tel_dir"):
                    wh, n = energy_wh(b["tel_dir"], b["gpu_of_model"][m], w[0], w[1])
                    rec["energy"][m] = {"gpu_wh": wh, "samples": n, "window_s": round(w[1] - w[0], 1), "scope": "device"}
            blocks.append(rec)
    proxy = proxy_records({r["model"] for r in attempts.values()})
    # Paired not-applicable (001b v1.3 only): if either harness's cell for (model, task, phase) qualifies,
    # BOTH harness rows are marked not applicable.
    na_pairs = {}
    if a.experiment == "001b":
        for k, r in attempts.items():
            ok, ev = not_applicable(gens_all[k])
            if ok:
                na_pairs.setdefault((r["model"], r["task"], r["phase"]), []).append({"harness": r["harness"], "evidence": ev})
    rows = []
    for k, r in sorted(attempts.items()):
        configs[f"{r['model']}-{r['harness']}"] = {"id": f"{r['model']}-{r['harness']}", "model": models_cfg[r["model"]]["hf_repo"],
                                                   "model_revision": models_cfg[r["model"]]["revision"], "harness": r["harness"],
                                                   "context_limit": 32768, "sampling": models_cfg[r["model"]]["sampling"]}
        recs = proxy.get(r["id"], [])
        overflow = sum(1 for x in recs if x.get("upstream_status") == 400 and "maximum context length" in json.dumps(x.get("response")))
        px = r.get("proxy") or {}
        na_evidence = na_pairs.get((r["model"], r["task"], r["phase"]))
        na = na_evidence is not None
        rows.append({"id": r["id"], "configuration_id": f"{r['model']}-{r['harness']}", "phase": r["phase"], "task_id": r["task"],
                     "not_applicable": na, "not_applicable_evidence": na_evidence,
                     "rank": r["rank"], "replicate": r["rep"], "generation": r["generation"], "outcome": "pass" if r.get("passed") else "fail",
                     "verified": r.get("reward") is not None, "valid": r["status"] == "valid", "failure_reason": r.get("reason"),
                     "exception_type": r.get("exception_type"), "duration_s": r.get("duration_s"),
                     "tokens": {"input": px.get("prompt"), "cached_input": px.get("cached"), "output": px.get("completion")},
                     "model_calls": px.get("n"), "peak_context_tokens": max([(x.get("usage") or {}).get("prompt_tokens") or 0 for x in recs] or [0]),
                     "context_overflows": overflow, "trace_ref": f"traces/{r['id']}.jsonl"})
        with open(out / "traces" / f"{r['id']}.jsonl", "w") as f:
            for ev in trace_events(recs):
                f.write(json.dumps(clean(ev), ensure_ascii=False) + "\n")
    task_rows = [{"id": t, "category": tasks[t].get("topic") or tasks[t].get("category"), "difficulty": tasks[t].get("category") if a.experiment == "001b" else None,
                  "rank": order[t]["rank"], "set": order[t]["set"]} for t in sorted({r["task"] for r in attempts.values()})]
    doc = {"schema_version": "1.0", "experiment_id": f"gpubox-research-{a.experiment}",
           "configurations": sorted(configs.values(), key=lambda c: c["id"]), "tasks": task_rows, "blocks": blocks,
           "attempts": rows, "replaced_executions": replaced,
           "economics": {"currency": "GBP", "gpu_hour_cost": None, "electricity_kwh_cost": None,
                         "note": "set by the reader in the calculator; defaults stated on the page"}}
    with open(out / "results.json", "w") as f:
        json.dump(clean(doc), f, indent=1, ensure_ascii=False)
    print(f"attempts {len(rows)}, replaced {len(replaced)}, blocks {len(blocks)}, traces {len(rows)} -> {out}")


if __name__ == "__main__":
    main()
