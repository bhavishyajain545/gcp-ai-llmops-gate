#!/usr/bin/env bash
# Keycloak (realm mcp) for project 7, idempotent:
#   realm roles llmops-ci (may submit evals and rollouts) · llmops-gate (may read the voice service's per-release health)
#   client llmops-gate — the gate itself: UI sign-in + service account (role llmops-gate)
#   client llmops-ci   — GitHub Actions: service account (role llmops-ci); its secret is a repository secret
# usage: GATE_SECRET=… CI_SECRET=… KC_ADMIN_PASSWORD=… DOMAIN=… [KCTX=…] ./keycloak/clients.sh
set -euo pipefail
: "${GATE_SECRET:?}" "${CI_SECRET:?}" "${KC_ADMIN_PASSWORD:?}" "${DOMAIN:?}"
KCTX="${KCTX:-$(kubectl config current-context)}"
POD="$(kubectl --context "$KCTX" -n mcp get pod -l app=keycloak -o jsonpath='{.items[0].metadata.name}')"
kc() { kubectl --context "$KCTX" -n mcp exec "$POD" -- /opt/keycloak/bin/kcadm.sh "$@"; }
kc config credentials --server http://localhost:8080 --realm master --user admin --password "$KC_ADMIN_PASSWORD" >/dev/null
for r in llmops-ci llmops-gate; do kc get "roles/$r" -r mcp >/dev/null 2>&1 || kc create roles -r mcp -s name="$r" >/dev/null; done

client() {  # client <clientId> <secret> <serviceAccount> <standardFlow> <host or ""> <description>
  local cid="$1" sec="$2" sa="$3" std="$4" host="$5" desc="$6" id redir=()
  [ -n "$host" ] && redir=(-s "redirectUris=[\"https://${host}/*\"]" -s "webOrigins=[\"https://${host}\"]")
  id="$(kc get clients -r mcp -q clientId="$cid" --fields id --format csv --noquotes | tr -d '\r' | head -1)"
  if [ -z "$id" ]; then
    kc create clients -r mcp -s clientId="$cid" -s enabled=true -s publicClient=false -s "secret=$sec" -s serviceAccountsEnabled="$sa" \
      -s standardFlowEnabled="$std" -s directAccessGrantsEnabled=false -s fullScopeAllowed=true -s "description=$desc" "${redir[@]}" >/dev/null
    echo "client $cid created"
  else
    kc update "clients/$id" -r mcp -s "secret=$sec" "${redir[@]}" >/dev/null
    echo "client $cid exists (secret refreshed)"
  fi
}
client llmops-gate "$GATE_SECRET" true true "gate.${DOMAIN}" "LLMOps gate: UI sign-in + reads per-release voice health"
client llmops-ci "$CI_SECRET" true false "" "GitHub Actions of gcp-ai-llmops-gate: submits evals and rollouts"
for r in default-roles-mcp llmops-gate; do kc add-roles -r mcp --uusername service-account-llmops-gate --rolename "$r" >/dev/null 2>&1 || true; done
for r in default-roles-mcp llmops-ci; do kc add-roles -r mcp --uusername service-account-llmops-ci --rolename "$r" >/dev/null 2>&1 || true; done
for u in llmops-gate llmops-ci; do
  echo "service-account-$u: $(kc get-roles -r mcp --uusername "service-account-$u" --effective --fields name --format csv --noquotes | tr -d '\r' | grep llmops | tr '\n' ' ')"
done
