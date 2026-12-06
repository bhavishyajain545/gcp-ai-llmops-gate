# Rebuild

```bash
# 0. projects 1, 2 and 6 running (cluster, Keycloak realm mcp with alice/bob, Postgres, tunnel, MCP gateway,
#    LLM door with its egress on :4100, voice service >= v8, which reports slow turns per lane).
#    This repo next to ../09-mcp-gateway and ../14-voice-ops. Git Bash or WSL: kubectl, envsubst, python3, gcloud.
./deploy.sh                 # secrets → Keycloak (llmops-gate, llmops-ci) → db → image → app → tunnel
GH_TOKEN=… ./deploy.sh ci-secret   # puts LLMOPS_CI_SECRET into the repo's Actions secrets
./smoke.sh                  # 9 checks
pytest -q e2e               # the gate's own tests (no cluster, no model)
./teardown.sh               # project 7 only; the voice keeps serving its last stable release
```

## Gotchas

- **Compare latency within one time window.** Production's quality metrics are cached by release + suite hash, but a
  cached latency baseline is from another moment. A cached 906 ms first-round p95 against a candidate measured under
  load failed a release at 5.9 s. Every eval now re-measures production's model rounds side by side (no judge).
- **Small samples: let the median decide.** With 36 runs the p95 is the second-slowest call (v2 vs v1: p50 586 vs 604 ms,
  p95 1362 vs 843 ms in the same window). Six canary probes make a "p95" the slowest turn: one 4.4 s call rolled back a
  release whose median equalled production. The canary now counts slow turns against the stable lane, which is the
  voice SLO's own unit (90% of turns within 3 s).
- **A judge floor at production's own score fails at random.** Production scored ~4.0 faithfulness, the judge moves about
  ±0.1 per run, so the 4.0 floor failed a release equal to production. Floor 3.5; drops vs production are a relative rule.
- **The eval loads the endpoint.** For 1–2 minutes after a PR check (36 agent runs + judge calls on gemini-3.8-flash),
  model rounds are slower in both voice lanes. The canary waits `settle_s: 120` before its probes.
- **The judge must not get `reasoning_effort: minimal`.** gemini-3.8-flash rejects it; the agent runs use it, the judge
  does not.
- **Cloudflare blocks `Python-urllib`.** Token requests from scripts send their own user agent (`llmops-ci`, `llmops-demo`).
- **A fine-grained PAT cannot open pull requests here.** The demo opens them in a browser signed in to GitHub. Closing an
  open PR without that right: force-push its branch to `main` (no diff closes it), then push the branch back.
- **No adversarial or personal-data cases in automated runs.** The suite has 18 everyday cases; the personal-data check
  is covered by an offline unit test with an inline case.
- **The probe identity has a door budget** (50k tokens an hour, ~1.9k a turn), so a canary is 6 + 4 probe turns.
