# Experiment 001b: deviations, rule applications and known issues

## 2026-12-03 20:01Z: pilot rule application (no deviation)
- Pilot, ranks 1–10, all 40 attempts valid:
  - qwen3: freehand 0/10, opencode 0/10.
  - glm47f: freehand 0/10, opencode 1/10 (multi-source-data-merger).
- qwen3 scored 0/10 even with its better harness, so it is reported as a floor result with no replacement.
- glm47f scored 1/10 with its better harness (opencode), so the extension runs: ranks 11–15 for both models and both harnesses, as the rule says. glm47f is kept if its better harness reaches ≥3/15. The primary set then starts at rank 16.

## 2026-12-03 20:12Z: extension stopped early (external mirror failure); the decision was already settled
- **What happened:**
  - Extension OpenCode block: glm47f passed r11 and r13, so its better harness reached 3/15 across the pilot and extension (r08, r11, r13). That meets the keep threshold, so glm47f is kept.
  - r15 qemu-alpine-ssh: the OpenCode cells for both models failed agent setup at e1 and e2. Debian's security mirror returned HTTP 404 for the nodejs packages that OpenCode's install needs. That is an external package-mirror failure. The model never ran, and the proxy logged no exchanges.
  - The runner stopped the extension (exit 4), as designed, before its Freehand block.
- **Impact:** none on any decision. glm47f is kept with r15 unknown, and qwen3 was already a floor result from the pilot. The extension Freehand cells (ranks 11–15) were not run and are listed as not run.

## 2026-12-03 20:14Z: amendment v1.3, decided before any P2 run
- **Not-applicable rule:** if a harness cannot be installed in a task's container because a distribution package mirror fails, evidenced by package-fetch errors (HTTP 404/5xx from the mirror) in its agent-setup error at both generations, then:
  - the task is "not applicable" for that model;
  - it is excluded from the paired primary analysis for BOTH harnesses;
  - it is listed with the evidence.
  This stops an external mirror failure counting as a harness or model failure. It is applied mechanically from the setup error text, before outcomes are compared.
- **Formula results (pre-registered rules, pilot data):**
  - Host CPU p95 12.9%, 0 preemptions, RAM peak 22.4%, so C = 6.
  - T̄ = 425 s (glm47f, the slower GPU's pilot mean). R = p95 = 886 s.
  - Primary set: ranks 16–87 (72 tasks). N = 72 fits the budget (formula limit about 339), giving 4 sub-blocks of 18.
  - P2 model: glm47f only, because qwen3 is a floor result.
  - Deadline: 2026-12-04T13:07:57Z.

## 2026-12-03 21:35Z: alert and resilience (no measurement change)
- A GPU-memory alert fired for GPU1 at 98.52% and is now resolved. That GPU is the experiment's GLM vLLM: 88.3 GB is reserved at gpu-memory-utilization 0.90, with transient peaks to 96.4 GB under 6 concurrent long-context agents.
- Action: a Docker restart policy `unless-stopped` was set on the x001 vLLM and proxy containers. The running containers were not restarted. If vLLM were OOM-killed, it now comes back on its own. The attempts affected would fail with proxy upstream errors, and the existing validity rules already make those invalid and rerun them.
- Decoding, memory settings, concurrency and the schedule are unchanged.

## 2026-12-04 01:57Z: run complete (CHAIN DONE, stamp 20261204T015645Z)
- P2 passed the completeness gate at 00:59Z. P3 (Freehand+, ranks 16–25) and P4 (repeats, ranks 16–23) ran after it. P4 ran because 11.9 h of budget was left.
- Every P2 block validated at round 1, except two OpenCode reruns:
  - s2 r42 (qemu-startup), which later became not-applicable under v1.3;
  - s3 r54 (Harbor reported AgentAuthenticationError, but all its proxy calls returned 200; the e2 rerun was valid).
- P4: one Freehand attempt (r19) was invalid, because the verifier could not find the root user in the container after the agent ran. The e2 rerun was valid.
- Primary result: glm47f 11 vs 11 of 71, p = 1.0, CI −9.86 to +9.86 points.

## 2026-12-04 02:20Z: analysis omission fixed after the results (disclosed)
- **Gap.** Protocol 1.4, inherited here, requires energy and £ per success "plus the range across the four sub-blocks (descriptive)". `x001_analyze.py` (reviewed before the run) did not compute that range. A post-run review found the gap.
- **Fix.** The range is now computed exactly as the protocol text says. A sub-block with zero successes is reported as "no successes". The output is `analysis-p2-20261204T015645Z-r2.json`.
- **Check.** After `subblocks` and `subblock_range` are removed from each harness, the new JSON object equals the original final analysis (dict equality). No previously reported value changed, and no test or rule changed.
- **Result.** Wh per success by sub-block:
  - Freehand: 62.9, no successes, 31.4, 44.0.
  - OpenCode: 69.6, 49.5, 464.7, 57.8.
  - The ranges overlap, so the overall gap (62 vs 97 Wh) depends mostly on OpenCode's sub-block 3. That block ran 1.105 GPU-hours for 18 tasks, against Freehand's 0.302, and its rerun added 0.277 h.
  - This is reported with the point estimate.
- **Secondary figures.** `harness/x001_secondary.py` computes exploratory, descriptive figures only, labelled so. They cover H4 context overflow (HTTP 400 "maximum context length", per protocol), task agreement, P3, P4 and the pilots.
