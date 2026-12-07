#!/usr/bin/env python3
"""Per-attempt table for Experiment 001b (descriptive, one CSV row per attempt's final execution).

Reads only; prints CSV on stdout. Run on the experiment box from ~/x001:
  .venv/bin/python - < harness/x001_attempt_table.py > attempts.csv      (PYTHONPATH=harness)

agent_seconds (the agent-execution span alone) and setup_seconds (environment plus agent setup; OpenCode installs
Node in every container) come from Harbor's result.json. wall_seconds is the runner's own timing of the whole attempt.
Tokens and calls come from the proxy log; tokens_complete is 0 if any HTTP 200 exchange reported no usage.
peak_prompt_tokens is the largest prompt
the model server accepted in the attempt. context_limit_hits counts upstream HTTP 400 "maximum context length"; one
huge tool output can cause a hit without the accepted prompts ever getting large. compactions counts completed OpenCode
context-summary requests (Freehand ran with its optional compaction at its default, off). transcript_edits is
Freehand's own counter of edits the model made to its history. Outcome rule as in x001_analyze.
"""
import csv
import datetime as dt
import json
import re
import sys
from pathlib import Path

from x001_analyze import EXP, ROOT, load
from x001_export import not_applicable

CONTEXT_RE = re.compile(r"maximum context length", re.I)
SUMMARY_MARK = "You are a context summarization agent"
PHASES = ("pilot", "ext", "p2", "p3", "p4")
COLS = ["phase", "rank", "task", "category", "model", "agent", "attempt", "execution", "counted", "passed", "end_label",
        "agent_seconds", "setup_seconds", "wall_seconds", "model_calls", "input_tokens", "output_tokens",
        "tokens_complete", "peak_prompt_tokens", "context_limit_hits", "compactions", "transcript_edits"]


def span(x):
    if not x or not x.get("started_at") or not x.get("finished_at"):
        return None
    a, b = (dt.datetime.fromisoformat(x[k].replace("Z", "+00:00")) for k in ("started_at", "finished_at"))
    return round((b - a).total_seconds(), 1)


def scan_logs(tags, models):
    """tag -> proxy totals, for the given execution tags."""
    out = {t: dict(n=0, inp=0, outp=0, missing=0, peak=0, limit=0, comp=0) for t in tags}
    for m in models:
        with (ROOT / "logs" / f"proxy-{m}.jsonl").open() as f:
            for line in f:
                if '"x001b-' not in line:
                    continue
                r = json.loads(line)
                s = out.get(r.get("tag"))
                if s is None:
                    continue
                s["n"] += 1
                u, status = r.get("usage"), r.get("upstream_status")
                if u:
                    s["inp"] += u.get("prompt_tokens") or 0
                    s["peak"] = max(s["peak"], u.get("prompt_tokens") or 0)
                    s["outp"] += u.get("completion_tokens") or 0
                elif status == 200:
                    s["missing"] += 1
                if status == 400 and CONTEXT_RE.search(json.dumps(r.get("response"))):
                    s["limit"] += 1
                q = r.get("request") or {}
                q = q if isinstance(q, dict) else json.loads(q)
                first = ((q.get("messages") or [{}])[0] or {}).get("content")
                first = first if isinstance(first, str) else json.dumps(first)
                if status == 200 and not q.get("tools") and SUMMARY_MARK in first:
                    s["comp"] += 1
    return out


def main():
    e = EXP["001b"]
    order = {o["task"]: o["rank"] for o in json.loads(e["order"].read_text())["order"]}
    rows = []
    for ph in PHASES:
        gens = load(e["runs"] / ph, e["tag"])
        na = {(v[-1]["model"], v[-1]["task"]) for v in gens.values() if not_applicable(v)[0]}
        rows += [(ph, v[-1], (v[-1]["model"], v[-1]["task"]) in na) for v in gens.values()]
    logs = scan_logs({r["id"] for _, r, _ in rows}, sorted({r["model"] for _, r, _ in rows}))
    w = csv.DictWriter(sys.stdout, COLS, lineterminator="\n")
    w.writeheader()
    for ph, r, excluded in sorted(rows, key=lambda x: (PHASES.index(x[0]), order[x[1]["task"]], x[1]["model"], x[1]["harness"])):
        s = logs[r["id"]]
        if s["n"] != (r.get("proxy") or {}).get("n", 0):
            raise SystemExit(f"proxy log and runner disagree on {r['id']}")
        res, edits = {}, None
        if r.get("result_path"):
            res = json.loads(Path(r["result_path"]).read_text())
            meta = Path(r["result_path"]).parent / "agent/harness/.state/meta.json"
            if r["harness"].startswith("freehand") and meta.exists():
                edits = json.loads(meta.read_text()).get("transcript_edits")
        setup = [span(res.get(k)) for k in ("environment_setup", "agent_setup")]
        w.writerow({"phase": ph, "rank": order[r["task"]], "task": r["task"], "category": r["category"], "model": r["model"],
                    "agent": r["harness"], "attempt": r["rep"], "execution": r["generation"],
                    "counted": "excluded_both" if excluded else "yes",
                    "passed": int(bool(r.get("passed")) and r.get("status") == "valid"),
                    "end_label": r.get("exception_type") or "", "agent_seconds": span(res.get("agent_execution")),
                    "setup_seconds": round(sum(x for x in setup if x is not None), 1) if any(x is not None for x in setup) else None,
                    "wall_seconds": r.get("duration_s"), "model_calls": s["n"], "input_tokens": s["inp"],
                    "output_tokens": s["outp"], "tokens_complete": int(s["missing"] == 0),
                    "peak_prompt_tokens": s["peak"] or None, "context_limit_hits": s["limit"], "compactions": s["comp"] if r["harness"] == "opencode" else None,
                    "transcript_edits": edits})


if __name__ == "__main__":
    main()
