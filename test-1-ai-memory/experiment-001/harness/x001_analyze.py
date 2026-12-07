#!/usr/bin/env python3
"""Pre-registered analysis for Experiments 001 / 001b (protocol 1.4 / 1.3). Runs on the experiment server.

  x001_analyze.py --experiment 001b --phase p2 --out analysis.json [--gbp-per-kwh X --gbp-per-gpu-hour Y]

Primary, per model: paired (task) outcomes, Freehand vs OpenCode, on the phase's tasks.
  * Exact McNemar, two-sided; p = min(1, 2 * P(X <= min(b, c))), X ~ Bin(b + c, 1/2); p = 1 if b + c = 0.
  * Effect: difference in success proportion (OpenCode minus Freehand) with a 95% percentile paired
    bootstrap CI (10,000 resamples of tasks with replacement, seed 777).
  * Holm across the models tested.
Exclusions:
  * Not applicable (001b v1.3): a task where either harness's agent setup failed at e1 AND e2 with a
    package-mirror fetch error (HTTP 404/5xx) is dropped for BOTH harnesses of that model, and listed.
  * Final-invalid cells that are not 'not applicable' count as failures and are listed (protocol).
Secondary (descriptive): pass counts, tokens per attempt (proxy, final generation), model calls,
context overflows, durations, GPU Wh per condition (sum of that model's energy over the condition's
valid blocks) and Wh / GBP per verified success when inputs are given.
"""
import argparse
import glob
import json
import math
import random
import re
import statistics as st
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from x001_export import energy_wh, not_applicable, proxy_records  # one definition each for export and analysis


def token_stats(recs):
    """Exact per-execution tokens from its raw proxy records. Usage is 'missing' only for a successful
    (HTTP 200) exchange that reported none; rejected requests (e.g. 400 context overflow) used no tokens."""
    agg = {"n": len(recs), "prompt": 0, "completion": 0, "cached": 0, "usage_missing": 0, "rejected": 0}
    for r in recs:
        u = r.get("usage")
        if r.get("upstream_status") != 200:
            agg["rejected"] += 1
        elif not u:
            agg["usage_missing"] += 1
        if u:
            agg["prompt"] += u.get("prompt_tokens") or 0
            agg["completion"] += u.get("completion_tokens") or 0
            agg["cached"] += (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    return agg

ROOT = Path.home() / "x001"
EXP = {"001": {"runs": ROOT / "runs", "tag": "x001", "order": ROOT / "task_order.json"},
       "001b": {"runs": ROOT / "runs-001b", "tag": "x001b", "order": ROOT / "001b" / "task_order.json"}}
HARNESSES = ("freehand", "opencode")
FROZEN_RANKS = {("001b", "p2"): "16-87"}  # DEVIATIONS.md 2026-12-03 20:14Z (decided before P2)


SUBBLOCK_RE = re.compile(r"-s(\d+)-r\d+-a\d+-e\d+$")


def subblock_of(execution_id):
    m = SUBBLOCK_RE.search(execution_id)
    if not m:
        raise SystemExit(f"cannot read the sub-block from {execution_id}")
    return int(m.group(1))


def per_success_cost(wh, gpu_hours, successes, a):
    """GBP per verified success from GPU energy and GPU time; None when an input is unknown."""
    if not successes or wh is None or a.gbp_per_kwh is None or a.gbp_per_gpu_hour is None:
        return None
    return round((wh / 1000 * a.gbp_per_kwh + gpu_hours * a.gbp_per_gpu_hour) / successes, 4)


def mcnemar_exact(b, c):
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def holm(pvals):
    """pvals: {name: p}; returns {name: adjusted p} (step-down, monotone)."""
    items = sorted(pvals.items(), key=lambda kv: kv[1])
    m, out, running = len(items), {}, 0.0
    for i, (name, p) in enumerate(items):
        running = max(running, min(1.0, (m - i) * p))
        out[name] = running
    return out


def bootstrap_diff(pairs, n=10000, seed=777):
    """pairs: list of (opencode_pass, freehand_pass) ints; percentile 95% CI of mean(o) - mean(f)."""
    if not pairs:
        return None
    rng = random.Random(seed)
    k = len(pairs)
    diffs = []
    for _ in range(n):
        s = [pairs[rng.randrange(k)] for _ in range(k)]
        diffs.append(sum(o for o, _ in s) / k - sum(f for _, f in s) / k)
    diffs.sort()
    return [round(diffs[int(0.025 * n)], 4), round(diffs[int(0.975 * n) - 1], 4)]


def load(phase_dir, tag):
    """attempt base -> list of generation records (sorted by generation)."""
    gens = {}
    for p in glob.glob(str(phase_dir / f"{tag}-*" / "attempt.json")):
        r = json.loads(Path(p).read_text())
        gens.setdefault(r["attempt"], []).append(r)
    for k in gens:
        gens[k].sort(key=lambda r: r["generation"])
    return gens


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--experiment", required=True, choices=sorted(EXP))
    ap.add_argument("--phase", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--ranks", required=True, help="the phase's frozen rank range, e.g. 16-87")
    ap.add_argument("--models", required=True, help="models the phase was run for, e.g. glm47f")
    ap.add_argument("--gbp-per-kwh", type=float)
    ap.add_argument("--gbp-per-gpu-hour", type=float)
    a = ap.parse_args()
    frozen = FROZEN_RANKS.get((a.experiment, a.phase))
    if frozen and a.ranks != frozen:
        raise SystemExit(f"--ranks {a.ranks} does not match the frozen {a.phase} range {frozen}")
    e = EXP[a.experiment]
    phase_dir = e["runs"] / a.phase
    gens = load(phase_dir, e["tag"])
    final = {k: v[-1] for k, v in gens.items()}
    models = sorted(a.models.split(","))
    lo, hi = (int(x) for x in a.ranks.split("-"))
    expected = sorted(o["task"] for o in json.loads(e["order"].read_text())["order"] if lo <= o["rank"] <= hi)
    blocks = [json.loads(Path(p).read_text()) for p in glob.glob(str(phase_dir / "blocks" / "*.json"))]
    unfinished_blocks = [f"s{b['subblock']}-{b['harness']}-r{b['round']}:{b['state']}" for b in blocks if b["state"] not in ("reset", "invalid_applied")]
    report = {"experiment": a.experiment, "phase": a.phase, "ranks": a.ranks, "expected_tasks": len(expected),
              "unfinished_blocks": unfinished_blocks, "models": {}, "holm": {}}
    pvals = {}
    for m in models:
        if not (ROOT / "logs" / f"proxy-{m}.jsonl").exists():
            raise SystemExit(f"proxy log for {m} is missing: token figures would be fabricated zeros")
    raw = proxy_records(models)
    for m in models:
        cells = {(r["task"], r["harness"]): (k, r) for k, r in final.items() if r["model"] == m and r["harness"] in HARNESSES}
        missing = sorted(t for t in expected if any((t, h) not in cells for h in HARNESSES))
        na_evidence = {}
        for t in expected:
            for h in HARNESSES:
                if (t, h) in cells:
                    ok, ev = not_applicable(gens[cells[(t, h)][0]]) if a.experiment == "001b" else (False, None)
                    if ok:
                        na_evidence.setdefault(t, []).append({"harness": h, "evidence": ev})
        na = sorted(na_evidence)
        unsettled = sorted(cells[(t, h)][1]["id"] for t in expected for h in HARNESSES if (t, h) in cells
                           and cells[(t, h)][1].get("status") != "valid" and cells[(t, h)][1]["generation"] < 2)
        complete = not missing and not unfinished_blocks and not unsettled
        analysed = [t for t in expected if t not in na and t not in missing]
        pairs, final_invalid = [], []
        for t in analysed:
            row = []
            for h in ("opencode", "freehand"):
                k, r = cells[(t, h)]
                if r.get("status") != "valid":
                    final_invalid.append(r["id"])
                row.append(int(bool(r.get("passed")) and r.get("status") == "valid"))
            pairs.append(tuple(row))
        if not complete:
            report["models"][m] = {"status": "incomplete", "missing_pairs": missing, "unsettled_cells": unsettled, "not_applicable": na_evidence,
                                   "note": "primary test withheld: the frozen task set or the blocks are not complete"}
            continue
        b = sum(1 for o, f in pairs if o and not f)
        c = sum(1 for o, f in pairs if f and not o)
        succ = {"opencode": sum(o for o, _ in pairs), "freehand": sum(f for _, f in pairs)}
        p = mcnemar_exact(b, c)
        pvals[m] = p
        per_h = {}
        for h in HARNESSES:
            rs = [cells[(t, h)][1] for t in analysed]
            tok = {r["id"]: token_stats(raw.get(r["id"], [])) for r in rs}
            # Raw records must reconcile with the runner's count for that execution; otherwise unknown.
            mismatch = [r["id"] for r in rs if tok[r["id"]]["n"] != (r.get("proxy") or {}).get("n", -1)]
            unknown_usage = sorted({i for i, t in tok.items() if t["usage_missing"] > 0} | set(mismatch))
            px = [t for i, t in tok.items() if i not in unknown_usage]
            wh, gpu_hours, energy_unknown = 0.0, 0.0, []
            sb_energy = {}  # subblock -> [wh, gpu_hours, unknown]
            for bl in blocks:
                w = (bl.get("model_windows_mono") or {}).get(m)
                if bl["harness"] == h and bl.get("state") == "reset" and w and w[1] and bl.get("tel_dir"):
                    v, _n = energy_wh(bl["tel_dir"], bl["gpu_of_model"][m], w[0], w[1])
                    gpu_hours += (w[1] - w[0]) / 3600
                    e = sb_energy.setdefault(bl["subblock"], [0.0, 0.0, False])
                    e[1] += (w[1] - w[0]) / 3600
                    if v is None:
                        energy_unknown.append(f"s{bl['subblock']}-r{bl['round']}")
                        e[2] = True
                    else:
                        wh += v
                        e[0] += v
            wh = None if energy_unknown else round(wh, 1)
            cost = per_success_cost(wh, gpu_hours, succ[h], a)
            # Protocol 1.4 (inherited by 001b): energy and GBP per success, plus the range across the sub-blocks
            # (descriptive); a sub-block with zero successes is reported as "no successes", not a number.
            sb_passes = {}
            for t, (o, f) in zip(analysed, pairs):
                sb = subblock_of(cells[(t, h)][1]["id"])
                sb_passes[sb] = sb_passes.get(sb, 0) + (o if h == "opencode" else f)
            sub = []
            for sb in sorted(set(sb_energy) | set(sb_passes)):
                e_wh, e_h, unk = sb_energy.get(sb, [0.0, 0.0, True])
                n_pass = sb_passes.get(sb, 0)
                s_wh = None if unk else round(e_wh, 1)
                sub.append({"subblock": sb, "passes": n_pass, "gpu_wh": s_wh, "gpu_hours": round(e_h, 3),
                            "wh_per_success": (round(s_wh / n_pass, 1) if n_pass and s_wh is not None else
                                               ("no successes" if not n_pass else None)),
                            "gbp_per_success": (per_success_cost(s_wh, e_h, n_pass, a) if n_pass else "no successes")})
            num = lambda k: [s[k] for s in sub if isinstance(s[k], (int, float))]
            sub_range = {k: ([min(num(k)), max(num(k))] if num(k) else None) for k in ("wh_per_success", "gbp_per_success")}
            per_h[h] = {"passes": succ[h], "n": len(rs),
                        "median_input_tokens": st.median([x.get("prompt", 0) for x in px]) if px else None,
                        "median_output_tokens": st.median([x.get("completion", 0) for x in px]) if px else None,
                        "median_model_calls": st.median([x.get("n", 0) for x in px]) if px else None,
                        "median_duration_s": st.median([r.get("duration_s") or 0 for r in rs]) if rs else None,
                        "unknown_usage_attempts": unknown_usage, "proxy_count_mismatch": mismatch,
                        "rejected_requests_total": sum(t["rejected"] for t in tok.values()), "gpu_wh": wh, "energy_unknown_blocks": energy_unknown,
                        "gpu_hours": round(gpu_hours, 3), "wh_per_success": round(wh / succ[h], 1) if succ[h] and wh is not None else None,
                        "gbp_per_success": cost, "subblocks": sub, "subblock_range": sub_range,
                        "gbp_inputs": {"per_kwh": a.gbp_per_kwh, "per_gpu_hour": a.gbp_per_gpu_hour}}
        inconclusive = (succ["opencode"] + succ["freehand"]) < 5
        report["models"][m] = {"status": "complete", "n_tasks_analysed": len(analysed), "not_applicable": na_evidence, "missing_pairs": missing,
                               "final_invalid_counted_as_fail": final_invalid, "discordant_opencode_only": b,
                               "discordant_freehand_only": c, "mcnemar_p_two_sided": p,
                               "diff_opencode_minus_freehand": round((succ["opencode"] - succ["freehand"]) / len(analysed), 4) if analysed else None,
                               "bootstrap_95ci": bootstrap_diff(pairs), "floor_inconclusive": inconclusive, "per_harness": per_h}
    report["holm"] = holm(pvals)
    Path(a.out).write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1)[:4000])


if __name__ == "__main__":
    main()
