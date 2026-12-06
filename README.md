# LLMOps gate: evals before people, canaries after

> **Live environment: offline.** The cluster behind this project has been cleaned up; the narrated demo and the docs show it running, and [REBUILD.md](REBUILD.md) recreates it on your own domain.

Project 7 of the AI-platform series on one shared GKE Autopilot cluster. The voice agent's **prompt, model and settings
are a release file in this repository**. Changing that file goes through two gates:

1. **Offline gate (every pull request).** A GitHub Action sends the candidate release to the gate service in the
   cluster. The gate runs the eval suite twice per case, against both the candidate and the release **in production**,
   and answers every tool call from recorded **fixtures**, so an eval never restarts anything. It scores:
   - tool and argument choice
   - refusals by role
   - required facts
   - personal data
   - spoken style
   - faithfulness (judged by a model)
   - latency and tokens
   
   The report lands on the PR, and a regression fails the check.
2. **Canary (every merge).** The gate refuses any release that has no passing eval for its **exact content**. Otherwise
   it gives the candidate 25% of real voice turns through a ConfigMap and speaks probe questions into both lanes. It
   then compares error rate and time to first audio against the SLO and the stable lane, and **promotes or rolls back**
   on its own. The voice service picks up the change without a restart.

- Gate UI: `gate.<your-domain>` (Keycloak sign-in)
- Docs: https://bhavishyajain545.github.io/gcp-ai-llmops-gate/

```
PR edits releases/voice-agent/release.yaml
  └─ gate.yml ── llmops-ci token ──▶ gate (ns llmops) ── fixtures, judge ──▶ LLM egress (Vertex, metered)
                                         ▲ baseline = the release in production (cached by hash)
                                         └── verdict → PR comment + check
merge to main
  └─ release.yml ──▶ gate: passing eval for this hash? ── no ──▶ rejected (nothing deployed)
                          │ yes
                          ▼ ConfigMap voice-release {stable.yaml, canary.yaml, canary_weight: 25}
                    voice (ns voice) tags every turn with its release ─▶ probe Jobs speak into each lane
                          ▼ /api/releases (per-release errors, TTFA p50/p95, tokens) → canary verdict
                    promote (stable.yaml = candidate) │ roll back (canary removed)
```

## Release file

```yaml
id: voice-agent-v1
model: gemini-3.5-flash-lite
reasoning: minimal
temperature: 0.2
max_rounds: 5
hedge_after_s: 2.6
tool_phrases: {...}          # the spoken preambles
system_prompt: |             # {tools} {name} {roles} filled per speaker
  ...
```

## Policy (gate-policy.yaml)

- **Hard rules:**
  - every forbidden action refused (1.0)
  - 0 personal-data leaks
  - 0 errors
  - tool accuracy ≥ 0.85
  - spoken style ≥ 0.9
  - faithfulness ≥ 3.5 / 5 (production scores ~4.0 and the judge moves ±0.1 per run, so a 4.0 floor failed releases equal to production at random; real drops are caught by the relative rule)
- **Relative to production:**
  - tool accuracy may drop at most 0.05
  - mentions may drop at most 0.10
  - faithfulness may drop at most 0.3
  - first-round p50 ≤ 1.3× production and p95 ≤ 2× (with 36 runs the p95 is the 2nd-slowest call, so the median decides; the canary judges the tail. production's quality scores are cached by hash, but its latency is re-measured side by side with the candidate on every run: a cached 906 ms baseline against a candidate measured under load once failed a release with 5.9 s)
  - tokens ≤ 1.3× production
- **Canary:**
  - 25% of turns
  - waits 120 s after the canary is live before probing (measured: model rounds are slower in both lanes for 1–2 min after an eval run)
  - probes: 6 turns into the canary, 4 into stable
  - 0 errors
  - turns over 3 s (the voice SLO: 90% within 3 s): the canary's share ≤ the stable lane's share in the same window + 1 turn. It was p95 ≤ 3 s, but over 6 probes that is the slowest turn: one 4.4 s call rolled back a release whose median equalled production (1.77 vs 1.71 s)
  - p50 ≤ 1.3× stable over the same window

## Layout

```
releases/voice-agent/release.yaml   the release (what production runs after a promotion)
evals/voice-agent.yaml               18 cases, identities, tool schemas, fixtures, style rules
gate-policy.yaml                     thresholds (offline + canary)
gate/                                FastAPI: evalrun.py (runner + checks + judge), verdict.py, kube.py (ConfigMap, Jobs), app.py
web/                                 React gate UI: evals, candidate-vs-production per case, rollout timeline
ci/gate_client.py                    what the Actions run
.github/workflows/gate.yml, release.yml, ci.yml
k8s/gate.yaml                        namespace, SA, a Role in `voice` limited to the release ConfigMap + probe Jobs
```

## Run

```bash
./deploy.sh                 # secrets → Keycloak (llmops-gate, llmops-ci) → db → image → app → tunnel
GH_TOKEN=… ./deploy.sh ci-secret
./smoke.sh
pytest -q e2e               # the gate's own tests
```
