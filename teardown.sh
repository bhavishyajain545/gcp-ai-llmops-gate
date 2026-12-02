#!/usr/bin/env bash
# Remove project 7: namespace llmops, the gate's Role in voice, the Keycloak clients/roles, database llmops.
# The voice-release ConfigMap stays (the voice keeps serving the last stable release); delete it to return to the built-in.
set -euo pipefail
cd "$(dirname "$0")"
tfv() { grep -E "^$1" terraform/terraform.tfvars | cut -d'"' -f2; }
PROJECT_ID="$(tfv project_id)"; REGION="$(tfv region)"
CTX="gke_${PROJECT_ID}_${REGION}_ai-platform"
k() { kubectl --context "$CTX" "$@"; }
read -r -p "Delete namespace llmops, its Role in voice, the Keycloak clients and the llmops database? [y/N] " a
[ "$a" = "y" ] || exit 0
SECRETS="$(gcloud secrets versions access latest --secret platform-secrets --project "$PROJECT_ID")"
secret() { printf '%s' "$SECRETS" | python3 -c "import json,sys; print(json.load(sys.stdin)['$1'])"; }
k delete namespace llmops --ignore-not-found --wait=true
k -n voice delete role llmops-gate --ignore-not-found; k -n voice delete rolebinding llmops-gate --ignore-not-found
POD="$(k -n mcp get pod -l app=keycloak -o jsonpath='{.items[0].metadata.name}')"
kc() { k -n mcp exec "$POD" -- /opt/keycloak/bin/kcadm.sh "$@"; }
kc config credentials --server http://localhost:8080 --realm master --user admin --password "$(secret KC_ADMIN_PASSWORD)" >/dev/null
for c in llmops-gate llmops-ci; do
  id="$(kc get clients -r mcp -q clientId="$c" --fields id --format csv --noquotes | tr -d '\r' | head -1)"
  [ -n "$id" ] && kc delete "clients/$id" -r mcp && echo "client $c deleted"
done
for r in llmops-ci llmops-gate; do kc delete "roles/$r" -r mcp 2>/dev/null || true; done
k -n mcp exec postgres-0 -- env PGPASSWORD="$(secret POSTGRES_PASSWORD)" psql -U postgres -qc "DROP DATABASE IF EXISTS llmops WITH (FORCE)"
k -n mcp exec postgres-0 -- env PGPASSWORD="$(secret POSTGRES_PASSWORD)" psql -U postgres -qc "DROP ROLE IF EXISTS llmops"
echo "project 7 removed"
