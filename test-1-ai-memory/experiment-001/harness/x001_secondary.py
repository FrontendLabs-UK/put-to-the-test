#!/usr/bin/env python3
"""Descriptive secondary figures for Experiment 001b (not pre-registered tests). Runs on the experiment server.

  x001_secondary.py --analysis 001b/analysis-p2-<stamp>.json --out secondary.json

* P2 context overflow (001b H4; protocol: upstream HTTP 400 "maximum context length"), per harness, over the
  primary analysis's task set: executions with at least one such rejection, executions whose LAST model
  exchange was one (a termination), and passes among the executions with any.
* P2 agreement: tasks both harnesses solved, and the union.
* P3: Freehand+ outcomes on ranks 16-25 next to the P2 Freehand and OpenCode outcomes on the same ranks.
* P4: repeat outcomes on ranks 16-23 next to P2, and how many of the paired outcomes flipped.
* Pilots: passes per model and harness for 001 (Terminal-Bench 4) and 001b (Terminal-Bench 2.1).
Outcome = passed AND status valid, on the final generation of each attempt (same rule as x001_analyze).
"""
import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from x001_analyze import EXP, ROOT, load  # one loader for both scripts

CONTEXT_RE = re.compile(r"maximum context length", re.I)


def finals(exp, phase):
    gens = load(EXP[exp]["runs"] / phase, EXP[exp]["tag"])
    return [v[-1] for v in gens.values()]


def outcome(r):
    return int(bool(r.get("passed")) and r.get("status") == "valid")


def by_rank(exp, phase, order):
    return {(order[r["task"]], r["harness"]): outcome(r) for r in finals(exp, phase) if r["model"] == "glm47f"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--analysis", required=True, help="the final 001b P2 analysis JSON (for its task set)")
    a = ap.parse_args()
    analysis = json.loads(Path(a.analysis).read_text())
    want = {"experiment": "001b", "phase": "p2", "ranks": "16-87", "expected_tasks": 72, "unfinished_blocks": []}
    bad = {k: analysis.get(k) for k, v in want.items() if analysis.get(k) != v}
    if bad:
        raise SystemExit(f"not the final 001b P2 analysis: {bad}")
    m = analysis["models"]["glm47f"]
    if m.get("status") != "complete":
        raise SystemExit("primary analysis is not complete")
    order = {o["task"]: o["rank"] for o in json.loads(EXP["001b"]["order"].read_text())["order"]}
    excluded = set(m["not_applicable"])
    p2 = [r for r in finals("001b", "p2") if r["model"] == "glm47f" and 16 <= order[r["task"]] <= 87 and r["task"] not in excluded]

    if len({r["task"] for r in p2}) != m["n_tasks_analysed"] or len(p2) != 2 * m["n_tasks_analysed"]:
        raise SystemExit("P2 runs do not reconcile with the analysis task set")
    for h in ("freehand", "opencode"):
        if sum(outcome(r) for r in p2 if r["harness"] == h) != m["per_harness"][h]["passes"]:
            raise SystemExit(f"{h} passes do not reconcile with the analysis")

    ctx, last = defaultdict(int), {}  # tag -> context-length rejections; tag -> was the last exchange one
    for line in (ROOT / "logs" / "proxy-glm47f.jsonl").open():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        hit = rec.get("upstream_status") == 400 and bool(CONTEXT_RE.search(json.dumps(rec.get("response"))))
        ctx[rec.get("tag")] += hit
        last[rec.get("tag")] = hit  # the log is append-only in exchange order

    overflow = {}
    for h in ("freehand", "opencode"):
        rs = [r for r in p2 if r["harness"] == h]
        hit = [r for r in rs if ctx.get(r["id"], 0) > 0]
        overflow[h] = {"executions": len(rs), "with_context_overflow": len(hit),
                       "ended_on_context_overflow": sum(1 for r in rs if last.get(r["id"])),
                       "passes_among_overflowed": sum(outcome(r) for r in hit)}

    cell = {(r["task"], r["harness"]): outcome(r) for r in p2}
    tasks = sorted({r["task"] for r in p2})
    both = sum(1 for t in tasks if cell[(t, "freehand")] and cell[(t, "opencode")])
    union = sum(1 for t in tasks if cell[(t, "freehand")] or cell[(t, "opencode")])

    p2r, p3r, p4r = by_rank("001b", "p2", order), by_rank("001b", "p3", order), by_rank("001b", "p4", order)
    need = [(p3r, k, "freehandplus") for k in range(16, 26)] + [(p2r, k, h) for k in range(16, 26) for h in ("freehand", "opencode")] \
        + [(p4r, k, h) for k in range(16, 24) for h in ("freehand", "opencode")]
    missing = [f"r{k}-{h}" for src, k, h in need if (k, h) not in src]
    if missing:
        raise SystemExit(f"P3/P4 comparison is incomplete: {missing}")
    p3 = {h: [(p3r if h == "freehandplus" else p2r)[(k, h)] for k in range(16, 26)]
          for h in ("freehandplus", "freehand", "opencode")}
    p4 = {}
    for h in ("freehand", "opencode"):
        first, again = [p2r[(k, h)] for k in range(16, 24)], [p4r[(k, h)] for k in range(16, 24)]
        p4[h] = {"p2": first, "p4": again, "flips": sum(x != y for x, y in zip(first, again))}

    pilots = {}
    for exp, phases in (("001", ("pilot",)), ("001b", ("pilot",))):
        agg = defaultdict(lambda: [0, 0])
        for ph in phases:
            for r in finals(exp, ph):
                agg[f"{r['model']}/{r['harness']}"][0] += outcome(r)
                agg[f"{r['model']}/{r['harness']}"][1] += 1
        pilots[exp] = {k: {"passes": v[0], "n": v[1]} for k, v in sorted(agg.items())}

    out = {"source_analysis": Path(a.analysis).name, "p2_tasks": len(tasks), "p2_context_overflow": overflow,
           "p2_both_solved": both, "p2_union_solved": union,
           "p3_ranks_16_25": {**p3, "passes": {h: sum(v) for h, v in p3.items()}, "n": 10},
           "p4_ranks_16_23": {**p4, "total_flips": sum(v["flips"] for v in p4.values()), "paired_outcomes": 16},
           "pilots": pilots}
    Path(a.out).write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
