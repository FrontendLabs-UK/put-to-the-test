# GPUBox Research, Experiment 001: Pre-registration

Protocol version 1.4 (3 Dec 2026). This version replaces 1.0 to 1.3 before any pilot or primary run.
Only smoke tests had run at that point, on the separate terminal-bench-sample dataset, which is never analysed.
Every decision that depends on the pilot is given here as a formula fixed in advance. No field
changes after a primary result has been seen. Deviations are logged in DEVIATIONS.md.

## Research
- **Experiment ID:** gpubox-research-001
- **Primary research question:** For open-weight models a small provider can self-host, does a minimal agent harness (Freehand) or a structured one (OpenCode) complete more Terminal-Bench tasks, and what does each cost per verified success?
- **Primary hypothesis H1 (two-sided):** the task success rate differs between Freehand and OpenCode for a given model. We expect OpenCode ≥ Freehand, mirroring the lower-tier reversal in arXiv 2612.02442, but the test is two-sided and no one-sided claim is made.
- **Secondary hypotheses (exploratory):**
  - H2: Freehand uses fewer tokens per attempt.
  - H3: Freehand+ changes Freehand's success rate.
- **Primary endpoint:** paired difference in success proportion, OpenCode minus Freehand, per model, on the primary task set.
- **Secondary endpoints:**
  - GPU Wh per verified success.
  - £ per verified success.
  - Input, cached-input and output tokens per attempt.
  - Median and p90 attempt wall time.
  - Tool-call errors.
  - Context-overflow and compaction events.
  - Timeouts.
- **Inconclusive-result criterion:** a model with fewer than 5 verified successes across both harnesses on the primary set is reported as "floor: inconclusive on harness effect". Its pass rates are still published.

## Environment (identities frozen before the pilot; manifests in environment.json)
- **Hardware:** one server with 2× RTX PRO 6000 Blackwell Workstation (96 GB, no NVLink), Ryzen 9 9950X (32 threads) and 128 GB RAM. GPU0 has a 450 W standing cap; GPU1 is at 600 W. One model per GPU, recorded per block.
- **Software:**
  - vLLM 0.34.0. The image digest is recorded.
  - freehand-ai 0.1.1 and harbor 0.27.0, in a Python 3.12 venv.
  - OpenCode 1.19.6, through Harbor's `opencode` agent.
  - The measurement proxy at its git commit.
- **Models:** a full per-file sha256 manifest is recorded for every snapshot.
  - Qwen/Qwen2.5-32B-Instruct-AWQ, revision 5c7cb76a268fc6cfbb9c4777eb24ba6e27f9ee6c. Tool parser `hermes`.
  - GLM-4.7-Flash, local BF16 snapshot. Tool parser `glm47`, reasoning parser `glm47`.
  - Pre-declared replacement: Qwen/Qwen3-32B-AWQ, revision 0499c3ac83fdef8810b907a23894ba91e95eddd8 (19.3 GB), frozen now. Tool parser `hermes`, reasoning parser `qwen3`, thinking at the model default, decoding from its generation_config.json.
- **Benchmark:** `terminal-bench/terminal-bench-cpu-only`, 63 tasks, downloaded 3 Dec 2026. A per-file sha256 manifest covers every task directory (task.toml, Dockerfiles, tests and assets). Verifier images are pinned by digest in each task.toml.

## Execution
- **Context window:** 32,768 tokens for both models. Freehand gets `context_window=32768`, so its status line can show it. OpenCode gets limit.context=32768 and limit.output=8192.
- **Decoding:** the measurement proxy enforces a frozen request schema. Only messages, tools, tool_choice, parallel_tool_calls, stream, stream_options, stop, response_format and user pass through, because those are the harness's own interaction protocol.
  - Every other field is removed, and its name and value are logged: sampling, penalties, seeds, logprobs, guided or structured decoding, ignore_eos, truncation, reasoning switches and vLLM extensions.
  - The model's full pinned set is then applied. n=1, max_tokens is clamped at 8,192, and stream usage reporting is forced on.
  - Qwen2.5: the values from its generation_config.json, with all other fields neutral.
  - GLM: temperature 1.0, top_p 1.0, top_k -1, min_p 0, penalties neutral.
  - A sha256 of the effective set is logged on every exchange.
- **Reasoning:** each model's default. The proxy strips the reasoning switches harnesses send (reasoning_effort, chat_template_kwargs, include_reasoning).
- **Transport and attribution:** each attempt is its own Harbor job with its own base URL, `/t/<attempt-tag>/v1`. The tag is exactly `x001-<model>-<harness>-<phase>-s<subblock>-r<rank>-a<rep>-e<generation>`. Model is one of qwen25, glm47f or qwen3; harness is freehand, opencode or freehandplus; phase is smoke, pilot, ext, p2, p3 or p4; generation is 1 or 2. Every exchange is attributed to exactly one execution by tag, with no IP inference.
  - The proxy refuses untagged requests and tags that don't match its model's pattern (403, logged).
- **Containment:**
  - vLLM listens only on 127.0.0.1 and on a private Docker network (x001net).
  - Each proxy runs in a container on x001net, published only on the docker0 address (172.17.0.1). It requires a client bearer token and allows only chat completions and the model list.
  - Task containers reach the model only through the proxy. The host firewall is not changed.
- **Agent timeout:** multiplier 0.125 on every task's 8 h limit, giving 1 h of agent time. This is fixed now and is the same everywhere. Verifier timeouts are unchanged.
- **Concurrency C (per model, same for both harnesses):** the pilot runs at C=3.
  - C=4 if the pilot shows host CPU p95 ≤ 70%, zero vLLM preemptions and peak RAM ≤ 80%.
  - C=3 if CPU p95 ≤ 85% and there are zero preemptions.
  - C=2 otherwise.
  - Preemptions are the vLLM `vllm:num_preemptions_total` counter delta per harness block, read from each server's /metrics.
  - Both models run at the same time on their own GPUs, always in the same harness (lockstep). Host contention therefore always comes from the same harness on the other GPU, never from the opposite one.
  - Host CPU and RAM are logged at 1 Hz, and the co-running attempts are recorded for each attempt.
  - **Limitation (declared):** there is no CPU pinning. Task CPU and memory limits are Harbor's default enforcement of each task.toml, so contention is controlled by concurrency and lockstep, and measured, but not eliminated.
- **Scheduling:** the primary set is split into 4 equal, consecutive sub-blocks of the held-out order.
  - Within each sub-block, one harness runs all its tasks, then the other runs the same tasks.
  - One global harness order is used for both models, so the two GPUs always run the same harness at the same time (lockstep): AB, BA, BA, AB across the four sub-blocks, with A chosen by the block-order seed 3122026.
  - The vLLM prefix cache is reset after every harness block.
- **Executions and reruns:** each physical run is a generation (e1, e2) with its own directory and its own tag.
  - An execution is valid only if all of these hold: the verifier produced a reward, pass or fail; its proxy records show at least one exchange; and none of its exchanges is an upstream error, a stream that ended without its terminator, or an upstream HTTP 5xx.
  - The 5xx rule is the operational definition of a parser failure: vLLM returns 5xx when its tool or reasoning parser fails. Malformed tool calls that vLLM returns as text are model behaviour, not parser failure.
  - Interrupted executions, and those with no record or a hard timeout, are invalid. An invalid execution is rerun once, as e2.
  - A harness-block round is invalid if any of these happens during it:
    - any proxy health problem, checked after a 5 s drain;
    - a proxy restart;
    - telemetry death;
    - GPU or host sample coverage below 90%;
    - any GPU sample gap or sampler error;
    - an unreadable or negative preemption delta;
    - a leftover task container.
  - An invalid round invalidates every cell in the block, and each cell is rerun once at its next generation. Cells still invalid at e2 count as failures and are listed.
  - Block state is written to disk as running, then executed, validated and reset. A round found unfinished after a crash is invalid.
- **Cost of reruns:** GPU energy and time per verified success include every execution in valid block rounds, including executions later replaced, because co-running executions cannot be separated. The number of replaced executions is reported per condition. Tokens per attempt come from the final generation only, joined exactly by tag.
- **Harness tools:** each harness's own defaults inside the task container. OpenCode's native web search and fetch are disabled. Freehand has one bash tool.

## Sampling and decision rules
- **Order:** harness/x001_sample.py, seed 20261203, writes task_order.json (category-stratified, so any prefix keeps the category mix).
- **Pilot:** ranks 1–10, all four conditions (2 models × 2 harnesses). Excluded from the primary set.
- **Model identity:** model keys and revisions are frozen in configs/models.json (qwen25, glm47f, qwen3), and the key is part of every tag. A replacement model therefore never reuses another model's runs.
- **Model rule:** applied per model, using its better harness in the pilot.
  - 0/10: replace the model with Qwen3-32B (needs the project owner's download approval) and rerun the pilot for it.
  - Terminal rule: if the replacement also fails (0/10, or under 3/15 after an extension), or the download is not approved, both Qwen models are reported as a floor result. The primary comparison then runs on GLM alone, with Holm over that single test.
  - 1–2/10: run ranks 11–15 for both models and both harnesses. Keep the model if its better harness reaches ≥3/15; otherwise replace it.
  - 3 or more: keep the model.
  - Any pilot run with a parser or infrastructure failure is invalidated, repaired and rerun before this rule is applied.
- **Primary set start:** rank 11, or rank 16 if any extension ran. The start is identical for both models.
- **Primary set size N:**
  - T̄ is the mean pilot attempt wall time over all attempts on the slower GPU, including failures and timeouts.
  - Each GPU's projected time is N × 2 × T̄ / C (P2) plus 10 × T̄ / C (P3).
  - N is the largest multiple of 4 for which that is ≤ 0.8 × the budget hours remaining, capped at the number of tasks left.
  - Budget: 36 h of server time from the pilot start.
- **Phases:**
  - P2 is the primary comparison (Freehand vs OpenCode, N tasks, both models).
  - P3 is Freehand+ on the first 10 tasks of the primary set, after P2, per model.
  - P4 repeats both harnesses on the first 8 primary tasks, only if more than 20% of the budget remains after P3.
- **Stopping (no informative stopping):**
  - R is the p95 attempt wall time across all pilot attempts. A sub-block starts only if the time left before the deadline covers its reservation, ceil(tasks / C) × 2 × R.
  - The primary analysis needs all four P2 sub-blocks. If any is not run, P2 is reported as "incomplete": completed sub-blocks are shown as exploratory only, and no primary test is reported.
- **Invalid runs:** an attempt hit by a proxy or vLLM outage, host OOM, or a verifier infrastructure error is rerun once, in the same sub-block position.
- **Recorder validity:** a harness block is valid only if the proxy's health file shows zero dropped or failed records during it. Otherwise the whole block is rerun once.

## Freehand+ ablation
Freehand+ is Freehand with its system prompt set to Freehand's prompt + "\n\n" + FROZEN_SUFFIX. Nothing else changes: model, tools, harness code, transcript permissions, decoding, context, budgets and verifier are all the same. The suffix tokens count towards its consumption. The suffix below was frozen on 3 Dec 2026 and is never tuned:

> Before acting, identify the objective, constraints and a short plan. Prefer actions that reduce uncertainty or make measurable progress. Inspect results before repeating commands. When context grows, preserve essential facts, decisions and unresolved issues. Before finishing, verify the requested outcome against the original requirements. If verification fails, investigate and correct.

## Measurement
- **Success:** the benchmark verifier's pass. An attempt with no verifier result counts as a failure and is listed.
- **Tokens:** from the proxy's per-exchange usage, joined to attempts exactly by the attempt tag. Harbor's own per-trial token counts are recorded as a cross-check. Partial streams count the usage the upstream reported. If none was reported, they are counted as unknown and listed per condition.
- **Energy:** this driver exposes no cumulative energy counter. GPU device energy is the trapezoid integral of `power.draw.average` (the driver's 1 s average), sampled at 1 Hz per GPU.
  - The integral runs over that model's own active window in each harness block, from its first execution's start to its last execution's end. The window is recorded in system-wide monotonic time, the same clock telemetry samples carry, along with which GPU serves which model. A faster model is therefore not charged for idle time waiting on the slower one.
  - Samples more than 2.5 s apart are never integrated across; the gap is logged.
  - The two GPUs have different power limits (450 W and 600 W). This is reported, and energy is compared within a model, between harnesses, never across models.
  - It is labelled "GPU energy", not server energy.
- **Cost:** a £/GPU-hour and a £/kWh input, editable by readers. The defaults are stated on the page.
- **Failure taxonomy:** parser, reasoning, context, timeout, environment, verifier, model (wrong solution).
- **Trace sanitisation:** before release, remove tokens, keys, internal addresses and host paths. Task content is public benchmark material.

## Analysis
- **Primary test:** exact McNemar, two-sided, per model, on paired (task) outcomes. Holm correction across the two models. If there are no discordant pairs, p = 1.
- **Effect size:** the difference in success proportion, OpenCode minus Freehand, with a 95% percentile paired bootstrap CI (10,000 resamples, seed 777, resampling tasks with replacement, keeping repeats with their task).
- **Energy and £ per success:** a point estimate per condition, plus the range across the four sub-blocks (descriptive, no bootstrap). If there are zero successes, the result is reported as "no successes" rather than a number.
- **Variance caveat:** one stochastic attempt per task and condition captures task variation, not generation randomness. P4 repeats describe generation randomness, and only descriptively.
- **Everything else, including H2, H3 and per-category results, is exploratory and labelled so.**

## Publication
- **Results schema 1.0:** configurations, tasks, blocks, attempts and economics, plus JSONL traces.
- **Release:** protocol, configs, analysis scripts, sanitised traces and results, subject to the project owner's approval.
- **Contamination:** cannot be ruled out for either model, and this is stated.
- **Pre-registration timestamp:** the git commit time of this file. Its sha256 goes in environment.json at the pilot start.
