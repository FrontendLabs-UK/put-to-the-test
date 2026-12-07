# GPUBox Research, Experiment 001b: Pre-registration

Protocol version 1.3, 3 Dec 2026: the v1.2 amendment is under 'Why 001b exists', and v1.3 (the not-applicable rule for package-mirror failures, set before P2) is in DEVIATIONS.md. Version 1.0 was committed at 18:25Z; 1.1 adds the configuration-only runner change below. Both were committed before any 001b run. Experiment 001's
results are reported as they are, whatever 001b shows. Deviations go in DEVIATIONS.md.

## Why 001b exists (disclosed)
- The Experiment 001 pilot on Terminal-Bench 4 scored 0 in 40 valid attempts (Qwen2.5-32B and GLM-4.7-Flash, Freehand and OpenCode). The median Terminal-Bench 4 task needs about 4 expert-hours.
- On 3 Dec at 18:18Z the project owner decided that, if Qwen3-32B also floors on Terminal-Bench 4, the harness question moves to a separately pre-registered study on the easier Terminal-Bench 2.1 (median expert time 60 minutes).
- This file is committed before Qwen3's Terminal-Bench 4 pilot result is known. The decision to run 001b therefore depends on 001's outcome, and that is stated here.
- v1.0 said 001b runs only if Qwen3 floors on Terminal-Bench 4.
- **Amendment v1.2 (project owner's decision, 18:33Z):** 001b runs unconditionally, whatever Qwen3 scores on Terminal-Bench 4. When this was decided, 1 of the 20 Qwen3 Terminal-Bench 4 pilot attempts had finished (reward 0).
- 001b starts after the Qwen3 Terminal-Bench 4 pilot ends, so the two never share a model server or the host.
- If Qwen3 reaches the keep threshold on Terminal-Bench 4, Experiment 001's P2 schedule is put to the project owner before either study continues, because the server time cannot cover both.

## Research
- **Question:** the same as 001. For open-weight models a small provider can self-host, does a minimal agent harness (Freehand) or a structured one (OpenCode) complete more terminal tasks, and what does each cost per verified success?
- **H1 (two-sided):** the success rate differs between Freehand and OpenCode for a given model.
- **Secondary (exploratory):**
  - H2: Freehand uses fewer tokens per attempt.
  - H3: Freehand+ changes Freehand's success rate.
  - H4: context-overflow failures are more frequent under Freehand, which has no automatic compaction, than under OpenCode, which has it.
- **Primary endpoint:** the paired difference in success proportion, OpenCode minus Freehand, per model, on the primary set.
- **Secondary endpoints:** as in 001, plus a count of context-overflow terminations per condition (upstream HTTP 400 "maximum context length").
- **Inconclusive criterion:** a model with fewer than 5 verified successes across both harnesses on the primary set is reported as "floor: inconclusive on harness effect".

## Environment
- **Code and machinery:** exactly as in Experiment 001, plus one configuration-only addition in v1.1. The runner's `--experiment 001b` selects:
  - the dataset (datasets-001b/terminal-bench-2-1) and the task order (001b/task_order.json);
  - the agent timeout multiplier 1.0;
  - setup ×3 in every phase;
  - tag prefix `x001b`, so tags read `x001b-<model>-<harness>-<phase>-s<sb>-r<rank>-a<rep>-e<gen>`;
  - the run directory runs-001b/.
  - The pilot invariant for 001b is ranks 1–10, C=4, models glm47f and qwen3, harnesses freehand and opencode, 1 rep and seed 3122026. Proxies accept `x001b?-<model>-...` tags.
  - The rest of the machinery is shared with 001: measurement proxy, runner, telemetry, manifest, Freehand+ wrapper, frozen request schema, containment, per-execution tags, validity rules, block validation and repair semantics. Any change to that code before or during 001b is a deviation.
- **Benchmark:** `terminal-bench/terminal-bench-2-1`, 89 tasks, downloaded 3 Dec 2026, with per-task task.toml hashes in tasks.json.
  - Population: 87 tasks. `log-summary-date-ranges` and `regex-log` are excluded because their outcomes were seen in Experiment 001 smoke tests (sample dataset). The exclusion was decided before any 001b run.
  - A full per-file manifest of the task directories is written to environment.json at the pilot start.
- **Models (keys in configs/models.json, revisions and sampling frozen there):**
  - qwen3: Qwen/Qwen3-32B-AWQ, revision 0499c3ac, on GPU0.
  - glm47f: GLM-4.7-Flash, local snapshot, on GPU1.
  - Qwen2.5-32B (qwen25) is not included. In 001 it gave up after a median of 3–5 model calls under both harnesses, and only two GPUs are available.
- **Context:** 32,768 tokens. Decoding is pinned by the proxy, as in 001.

## Execution
- **Agent timeout:** each task's own limit (multiplier 1.0). Terminal-Bench 2.1 limits are realistic for the task, mostly 15 to 60 minutes. Agent setup timeout ×3, which is infrastructure only. Verifier timeouts are unchanged.
- **Concurrency C (per model, same for both harnesses):** the pilot runs at C=4. Most tasks request 1 CPU.
  - C=6 if the pilot shows host CPU p95 ≤ 70%, zero vLLM preemptions and peak RAM ≤ 80%.
  - C=4 if CPU p95 ≤ 85% with zero preemptions.
  - C=2 otherwise.
- **Scheduling:** as in 001. Global lockstep, with AB/BA/BA/AB harness order over 4 sub-blocks. A is chosen by block-order seed 3122026 from the sorted harness names. Prefix caches are reset after every harness block.

## Sampling and decision rules
- **Order:** experiment-001/harness/x001_sample.py with seed 20261204, stratified by difficulty (easy, medium, hard). The order is in task_order.json, and any prefix keeps the difficulty mix.
- **Pilot:** ranks 1–10, both models and both harnesses. Excluded from the primary set.
- **Model rule (per model, better harness in the pilot):**
  - 0/10: the model is reported as a floor result, with no replacement. If both models floor, 001b is reported as a floor result and stops.
  - 1–2/10: ranks 11–15 run for both models and both harnesses. Keep the model if its better harness reaches ≥3/15; otherwise report it as a floor.
  - 3 or more: keep the model.
  - Pilot infrastructure failures are repaired and rerun before the rule is applied, under the same repair semantics as 001.
- **Primary set:** starts at rank 11, or rank 16 if the extension ran, and is the same for both models.
  - N is the largest multiple of 4 for which N × 2 × T̄ / C + 10 × T̄ / C ≤ 0.8 × the remaining budget.
  - T̄ is the mean pilot attempt wall time on the slower GPU.
  - N is capped at the number of tasks left.
- **Phases:** P2 is the primary comparison. P3 is Freehand+ on the first 10 primary tasks. P4 repeats the first 8 primary tasks, only if more than 20% of the budget remains.
- **Budget:** 18 h of server time from the 001b pilot start. Stopping and reservation rules are as in 001: R is the pilot p95 attempt time, a sub-block starts only if its reservation fits, and P2 needs all 4 sub-blocks or it is reported as incomplete.

## Freehand+ ablation
Identical to 001, using the same FROZEN_SUFFIX (frozen 3 Dec 2026):

> Before acting, identify the objective, constraints and a short plan. Prefer actions that reduce uncertainty or make measurable progress. Inspect results before repeating commands. When context grows, preserve essential facts, decisions and unresolved issues. Before finishing, verify the requested outcome against the original requirements. If verification fails, investigate and correct.

## Measurement and analysis
- Identical to Experiment 001 protocol 1.4: validity rules, tokens joined by tag, GPU energy over per-model windows, cost of reruns, two-sided exact McNemar per model with Holm, and a paired bootstrap (10,000 resamples, seed 777).
- Exploratory analyses are labelled as such.
- 001b's results are always reported alongside 001's floor result, never in place of it.

## Publication
- Results schema 1.0, as in 001.
- The 001 floor result, the decision to run 001b, and the smoke-seen exclusions are disclosed prominently.
