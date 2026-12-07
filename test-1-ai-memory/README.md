# Freehand vs OpenCode on a self-hosted model

Does a minimal coding-agent harness do better or worse than a full-featured one, on a model a small provider can host itself? We ran [Freehand](https://arxiv.org/abs/2612.02442) 0.1.1 against OpenCode 1.19.6, both driving GLM-4.7-Flash with a 32,768-token context, on Terminal-Bench 2.1. The runs took place on 3 and 4 December 2026, on GPUBox hardware.

## Result

| 71 tasks, one attempt each | Freehand | OpenCode |
|---|---|---|
| Solved | 11 | 11 |
| Solved by this agent only | 6 | 6 |
| Runs that hit the context limit | 40 | 10 |
| Edits the model made to its own history | 0 | n/a |
| Automatic context compactions | 0 (off by default) | 150, in 43 runs |

The difference is 0 points (95% interval: about 10 points either way; exact McNemar p = 1.0). That means no difference was detected. It does not show that the two are equal.

Our protocol expected OpenCode to do at least as well, because the Freehand paper found that first-party harnesses win on weaker models. OpenCode is not GLM's first-party harness, so this is not a replication.

## Read this before citing it

- **Do not cite a speed, energy or cost winner.** The results files contain those figures because the protocol required them, but they are not robust:
  - Wall-clock time includes installing the agent. Median setup was 171 s for OpenCode and 5 s for Freehand. Median agent-only time was 257 s and 276 s.
  - 40 Freehand runs ended early, at the context limit.
  - GPU time is each block's wall-clock window. One failed OpenCode task ran for 43 minutes and held its block open. Leaving that 18-task block out for both agents reverses the cost order.
- **Single runs are noisy.** When 8 tasks were repeated with both agents, 2 of 16 outcomes changed.
- **The scope is narrow:** one model, one machine, one context size. The benchmark may be in the model's training data.
- **The context thresholds differ.** OpenCode starts compacting at about 24,600 tokens, while Freehand can fill all 32,768. Comparing OpenCode's 43 compacted runs with Freehand's 40 overflowed runs is therefore not like for like.
- **"No automatic compaction" needs a qualifier.** The protocol says this of Freehand. Version 0.1.1 does ship automatic compaction, off by default, and we ran the default. Freehand also invites the model to edit its own history, and shows it the context size and limit after every turn.
- **You cannot verify our timing.** The protocols were written before the runs they govern, but in a private repository, so outsiders have only our word for it.

## The earlier experiment

Experiment 001 used Terminal-Bench 4 with a one-hour cap per task. Qwen2.5-32B, GLM-4.7-Flash and Qwen3-32B each scored 0 of 20 across the two agents. 001b, on the easier Terminal-Bench 2.1, followed. Qwen3-32B scored 0 of 20 in its pilot, so the main run used GLM-4.7-Flash only.

001b excluded three tasks: two whose outcomes we had seen while testing, and one (`qemu-startup`) where OpenCode could not be installed because a package mirror failed twice.

## What is here

| Path | Contents |
|---|---|
| `experiment-001/`, `experiment-001b/` | Protocol (`PREREGISTRATION.md`), change log (`DEVIATIONS.md`), task lists and task order |
| `experiment-001/harness/` | The runner, measurement proxy and analysis code, used by both experiments |
| `experiment-001b/results/attempts-*.csv` | One row per attempt in 001b, 220 rows |
| `experiment-001b/results/analysis-*.json` | The protocol's primary analysis |
| `experiment-001b/results/secondary-*.json` | Descriptive figures |
| `environment.json` | Versions and content hashes |

The code is published so that the method can be inspected. It will not run as it stands: it expects our server's layout and model servers.

## The attempts table

For the main result, keep rows where `phase` is `p2` and `counted` is `yes`: 142 rows.

| Column | Meaning |
|---|---|
| `phase` | `pilot`, `ext` (extension), `p2` (main run), `p3` (Freehand with an extra planning prompt), `p4` (repeats) |
| `execution` | 1, or 2 if the first execution was invalid and was rerun |
| `agent_seconds`, `setup_seconds`, `wall_seconds` | The agent alone; container and agent setup; the whole attempt |
| `tokens_complete` | 0 if some usage was not reported, so the token counts are too low |
| `peak_prompt_tokens` | The largest prompt the model server accepted |
| `context_limit_hits` | Requests rejected for exceeding the context limit |
| `end_label` | Harbor's label for how the run ended. It is often wrong; do not analyse it |

To reproduce a published count: of the Freehand rows, 48 have `peak_prompt_tokens` of at least 24576 or a `context_limit_hits` above 0, and 4 of those passed.

## What is not here

- **Transcripts of the runs.** Terminal-Bench asks that its content stay out of training data, and transcripts quote it.
- **Raw logs, and the original git history.**

People, machines, internal services and chat channels have been removed from the protocols, change logs and code comments. No rule or result was changed.

## Licence

Code: [MIT](../LICENSE). Data and documents: [CC BY 4.0](../LICENSE-DATA.md), so you may reuse them if you credit Frontend Labs.
