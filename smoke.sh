#!/usr/bin/env bash
# Smoke checks for project 7 (run after ./deploy.sh). Each line prints PASS/FAIL; exit code = number of failures.
set -uo pipefail
PY="${PY:-$(command -v python3 || command -v python)}"
cd "$(dirname "$0")"
DOMAIN="${DOMAIN:-jainosoft.com}"
KCTX="${KCTX:-gke_bj-ai-platform_us-central1_ai-platform}"
k() { kubectl --context "$KCTX" "$@"; }
FAIL=0
check() { if eval "$2" >/dev/null 2>&1 || { sleep 3; eval "$2" >/dev/null 2>&1; }; then echo "PASS  $1"; else echo "FAIL  $1"; FAIL=$((FAIL+1)); fi; }

check "gate: pod ready" "k -n llmops rollout status deploy/gate --timeout=20s"
check "gate: https://gate.$DOMAIN answers (signed out)" "curl -sf https://gate.$DOMAIN/api/session | grep -q '\"user\":null'"
check "gate: the API needs a sign-in or the CI role" "[ \$(curl -s -o /dev/null -w '%{http_code}' https://gate.$DOMAIN/api/evals) = 401 ]"
check "gate: an anonymous eval submission is refused (403)" "[ \$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'content-type: application/json' -d '{}' https://gate.$DOMAIN/api/evals) = 403 ]"
check "release: the voice-release ConfigMap holds a stable release" "k -n voice get configmap voice-release -o jsonpath='{.data.stable\.yaml}' | grep -q '^id: voice-agent'"
check "voice: serves the release from the ConfigMap" "k -n voice exec deploy/voice -- python -c \"import releases; c = releases.current(); assert c['stable'].startswith('voice-agent'), c\""
check "rbac: the gate may update the release ConfigMap" "k auth can-i update configmap/voice-release -n voice --as=system:serviceaccount:llmops:gate | grep -q yes"
check "rbac: the gate may NOT touch other secrets or deployments" "[ \$(k auth can-i get secrets -n voice --as=system:serviceaccount:llmops:gate) = no ] && [ \$(k auth can-i patch deployment/voice -n voice --as=system:serviceaccount:llmops:gate) = no ]"
check "egress: the gate reaches the model egress" "k -n llmops exec deploy/gate -- python -c \"import httpx; r = httpx.post('http://llm-gateway.llm.svc.cluster.local:4100/v1/chat/completions', json={'model': 'google/gemini-3.5-flash-lite', 'reasoning_effort': 'minimal', 'messages': [{'role': 'user', 'content': 'say ok'}]}, timeout=60); assert r.status_code == 200, r.text\""
echo "failures: $FAIL"
exit $FAIL
