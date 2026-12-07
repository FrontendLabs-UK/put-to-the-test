#!/usr/bin/env python3
"""Seeded, category-stratified task order for Experiment 001. Run once, before any measured run.

Output: task_order.json, a single ordered list of all 63 tasks. The first PILOT_N tasks are the
pilot; the rest, in this order, are the held-out primary set. If the compute budget forces fewer
held-out tasks, the primary set is the longest affordable PREFIX of that list. Nobody picks tasks.

Stratification: each category's tasks are shuffled with the seed, then categories are interleaved
proportionally (largest-remainder by category share), so any prefix of the order is close to the
full benchmark's category mix. No task outcome is used.
"""
import hashlib
import json
import random
import sys
from collections import defaultdict

SEED = 20261203
PILOT_N = 10


def stratified_order(tasks, seed):
    rng = random.Random(seed)
    by_cat = defaultdict(list)
    for t in sorted(tasks, key=lambda t: t["task"]):
        by_cat[t["category"]].append(t["task"])
    for cat in sorted(by_cat):
        rng.shuffle(by_cat[cat])
    total = len(tasks)
    taken = defaultdict(int)
    order = []
    for k in range(1, total + 1):
        # Pick the category furthest below its proportional quota after k picks; ties by name.
        cat = max(sorted(c for c in by_cat if taken[c] < len(by_cat[c])),
                  key=lambda c: k * len(by_cat[c]) / total - taken[c])
        order.append(by_cat[cat][taken[cat]])
        taken[cat] += 1
    return order


def main(tasks_path, out_path):
    with open(tasks_path) as f:
        tasks = json.load(f)
    order = stratified_order(tasks, SEED)
    assert len(order) == len(set(order)) == len(tasks)
    cat = {t["task"]: t["category"] for t in tasks}
    doc = {
        "seed": SEED,
        "pilot_n": PILOT_N,
        "tasks_json_sha256": hashlib.sha256(open(tasks_path, "rb").read()).hexdigest(),
        "order": [{"rank": i + 1, "task": t, "category": cat[t], "set": "pilot" if i < PILOT_N else "primary"}
                  for i, t in enumerate(order)],
    }
    with open(out_path, "w") as f:
        json.dump(doc, f, indent=1)
    pilot = [cat[t] for t in order[:PILOT_N]]
    print("pilot categories:", {c: pilot.count(c) for c in sorted(set(pilot))})


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
