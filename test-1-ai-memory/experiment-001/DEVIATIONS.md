# Experiment 001: protocol deviations and known issues

Every entry is timestamped (UTC) and says whether it changes what is measured.

## 2026-12-03 16:30Z. Known issue: OpenCode exits non-zero after finishing (no deviation)
- **Observation:** inside Harbor task containers, OpenCode 1.19.6 prints `EPIPE: broken pipe` one to six times per session and exits with code 1. Harbor records this as NonZeroAgentExitCodeError.
- **Check:** in every completed pilot OpenCode attempt, the session's last event is `step_finish` with reason `stop`, meaning the model chose to stop, and work continued after each EPIPE.
- **Conclusion:** the error does not cut sessions short. The runner treats these attempts as valid and scores them with the verifier, per protocol.

## 2026-12-03 16:30Z. Planned deviation for the extension and P2 onwards: agent setup timeout ×3 (infrastructure only)
- **Observation:** the pilot attempt glm47f-opencode r07 (biped-contact-dynamics) hit Harbor's AgentSetupTimeoutError after 360 s. OpenCode installs Node and npm inside each task container, and six containers were installing at once. The protocol already classes it as infrastructure-invalid, and it is rerun once.
- **Change:** for the pilot extension (ext) and from P2 onwards, `agent_setup_timeout_multiplier = 3.0` for every harness and model. This covers installation only. The agent's working time (multiplier 0.125) and the verifier are unchanged, so it does not change what is measured. It reduces infrastructure-invalid OpenCode attempts, which would otherwise make OpenCode lose cells for reasons unrelated to the model or harness.
- **When decided:** after seeing pilot outcomes, all zero rewards so far. The change is outcome-neutral by construction: it applies to both harnesses and only affects whether an attempt starts.

## 2026-12-03 17:20Z: pilot repair rerun (e3) for three infrastructure-invalid cells
- **What happened:** the pilot stopped itself (exit 4), as designed. Three glm47f-opencode cells failed twice with AgentSetupTimeoutError: r04 embedding-drift-monitor, r07 biped-contact-dynamics and r08 formal-crypto. OpenCode never reached the model, so the proxy recorded no exchanges. The e2 reruns overlapped with the 19 GB Qwen3 download, which competed for the same internet connection during OpenCode's Node/npm install.
- **What we're doing:** the protocol says pilot infrastructure failures are "invalidated, repaired and rerun before this rule is applied". The repair is one further generation, e3, for those cells only, with `agent_setup_timeout_multiplier = 3.0` (the same infrastructure-only change already planned for P2). It runs after the download has finished.
- **Eligibility is fail-closed:** an e3 runs only with `--repair`, only for these three declared attempts (passed as a frozen `--repair-cells` allowlist), and only if their e2 failed with exactly `AgentSetupTimeoutError`:
  `x001-glm47f-opencode-pilot-s1-r04-a1`, `x001-glm47f-opencode-pilot-s1-r07-a1`, `x001-glm47f-opencode-pilot-s1-r08-a1`.
- **What stays the same:** agent working time, scoring and decoding. Earlier e1/e2 records are kept and reported.

## 2026-12-03 18:18Z: pilot outcome and the project owner's decision on a protocol gap
- **Pilot result:** 0 passes in 40 valid attempts, covering qwen25 and glm47f with freehand and opencode on ranks 1–10. Every cell ended valid after the reruns and the declared repair.
- **Pre-registered rule, Qwen slot:** qwen25 scored 0/10 even with its better harness, so it is replaced by qwen3 (Qwen/Qwen3-32B-AWQ, revision 0499c3ac, sampling frozen at 17:22Z). The project owner approved the download at 17:14Z, and qwen3 gets its own pilot.
- **Gap:** the protocol's model rule also says "0/10 → replace with Qwen3" for glm47f, but only one replacement model is declared. The terminal rule covers only the Qwen slot.
- **Project owner's decision (18:18Z):** glm47f is not replaced. It is reported as a floor result ("floor: inconclusive on harness effect" under the pre-registered criterion). qwen3 runs its pre-registered pilot.
  - If qwen3 also floors, the Terminal-Bench 4 result is reported as a floor for 32B-class self-hosted models under both harnesses.
  - In that case a SEPARATE, separately pre-registered Experiment 001b runs on Terminal-Bench 2.0, with its protocol committed before any 001b run. Experiment 001's results are reported as they are, whatever 001b shows.

## 2026-12-03 19:06Z: Experiment 001 outcome (pre-registered floor)
- qwen3 replacement pilot: 0 passes in 20 valid attempts (freehand 0/10, opencode 0/10). Under the model rule and the project owner's 18:18Z decision, every model in 001 is a floor on Terminal-Bench 4 under both harnesses (qwen25 0/20, glm47f 0/20, qwen3 0/20).
- No P2 is run for 001. The harness comparison on Terminal-Bench 4 is reported as "floor: inconclusive on harness effect", with the cost and behaviour data from the pilots: tokens, model calls, context overflows, setup time and GPU energy.
- Experiment 001b (pre-registered 18:25Z, unconditional from 18:33Z) starts next on Terminal-Bench 2.1.
