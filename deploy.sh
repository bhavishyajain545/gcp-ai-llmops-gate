#!/usr/bin/env bash
# LLMOps gate on the shared ai-platform cluster (projects 1, 2 and 6 must be running).
#   ./deploy.sh              # secrets + Keycloak -> db -> image -> app -> tunnel (project 1)
#   ./deploy.sh secrets | db | images [TAG] | app | tunnel | ci-secret
set -euo pipefail
cd "$(dirname "$0")"
MODE="${1:-full}"
tfv() { grep -E "^$1" terraform/terraform.tfvars | cut -d'"' -f2; }
export PROJECT_ID="$(tfv project_id)" REGION="$(tfv region)" DOMAIN="$(tfv domain)"
export REGISTRY="${REGION}-docker.pkg.dev/${PROJECT_ID}/apps"
export IMAGE_TAG="$(cat .image_tag 2>/dev/null || echo v1)"
CTX="gke_${PROJECT_ID}_${REGION}_ai-platform"
P1="${P1_DIR:-../09-mcp-gateway}"
PY="${PY:-$(command -v python3 || command -v python)}"
say() { printf '\n== %s\n' "$*"; }
k() { kubectl --context "$CTX" "$@"; }
secret() { printf '%s' "$SECRETS" | "$PY" -c "import json,sys; print(json.load(sys.stdin)['$1'])"; }

load_secrets() {
  local json new
  json="$(gcloud secrets versions access latest --secret platform-secrets --project "$PROJECT_ID")"
  new="$(printf '%s' "$json" | "$PY" -c '
import json, sys, secrets
d = json.load(sys.stdin)
for k in ("LLMOPS_GATE_SECRET", "LLMOPS_CI_SECRET", "LLMOPS_DB_PASSWORD", "LLMOPS_SESSION_SECRET"):
    d.setdefault(k, secrets.token_urlsafe(32))
print(json.dumps(d))')"
  [ "$new" != "$json" ] && printf '%s' "$new" | gcloud secrets versions add platform-secrets --project "$PROJECT_ID" --data-file=- >/dev/null && echo "platform-secrets: added llmops keys"
  SECRETS="$new"
}

secrets() {
  say "secrets + Keycloak clients llmops-gate, llmops-ci"
  [ -n "${SECRETS:-}" ] || load_secrets
  k create namespace llmops --dry-run=client -o yaml | k apply -f - >/dev/null
  k -n llmops create secret generic gate-secrets --dry-run=client -o yaml \
    --from-literal=CLIENT_SECRET="$(secret LLMOPS_GATE_SECRET)" --from-literal=SESSION_SECRET="$(secret LLMOPS_SESSION_SECRET)" \
    --from-literal=GATE_DSN="postgresql://llmops:$(secret LLMOPS_DB_PASSWORD)@postgres.mcp.svc.cluster.local:5432/llmops" | k apply -f - >/dev/null
  GATE_SECRET="$(secret LLMOPS_GATE_SECRET)" CI_SECRET="$(secret LLMOPS_CI_SECRET)" KC_ADMIN_PASSWORD="$(secret KC_ADMIN_PASSWORD)" \
    KCTX="$CTX" bash keycloak/clients.sh
}

db() {
  say "db llmops"
  [ -n "${SECRETS:-}" ] || load_secrets
  k -n mcp exec -i postgres-0 -- env PGPASSWORD="$(secret POSTGRES_PASSWORD)" psql -U postgres -v ON_ERROR_STOP=1 -q -v pw="$(secret LLMOPS_DB_PASSWORD)" -f - < sql/gate.sql
  echo "db ready"
}

images() {
  local TAG="${1:-v$(date -u +%m%d%H%M)}"
  say "image $TAG"
  gcloud builds submit --project "$PROJECT_ID" --region "$REGION" --config cloudbuild.yaml --substitutions="_TAG=${TAG},_REGION=${REGION}" . --quiet | tail -1
  echo "$TAG" > .image_tag; export IMAGE_TAG="$TAG"
}

app() {
  say "gate (image $IMAGE_TAG)"
  envsubst '${REGISTRY} ${IMAGE_TAG} ${DOMAIN} ${PROJECT_ID}' < k8s/gate.yaml | k apply -f - >/dev/null
  k -n llmops rollout restart deploy/gate >/dev/null 2>&1 || true
  k -n llmops rollout status deploy/gate --timeout=5m
}

tunnel() { (cd "$P1" && ./deploy.sh tunnel); }

# the GitHub Actions secret LLMOPS_CI_SECRET, sealed with the repository's public key (needs GH_TOKEN and PyNaCl)
ci_secret() {
  [ -n "${SECRETS:-}" ] || load_secrets
  : "${GH_TOKEN:?}"
  REPO="$(tfv github_repo)" VALUE="$(secret LLMOPS_CI_SECRET)" "$PY" - <<'PYEOF'
import base64, json, os, urllib.request
from nacl import encoding, public
repo, tok, val = os.environ["REPO"], os.environ["GH_TOKEN"], os.environ["VALUE"]
h = {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"}
key = json.load(urllib.request.urlopen(urllib.request.Request(f"https://api.github.com/repos/{repo}/actions/secrets/public-key", headers=h)))
sealed = public.SealedBox(public.PublicKey(key["key"].encode(), encoding.Base64Encoder())).encrypt(val.encode())
req = urllib.request.Request(f"https://api.github.com/repos/{repo}/actions/secrets/LLMOPS_CI_SECRET", method="PUT", headers=h,
                             data=json.dumps({"encrypted_value": base64.b64encode(sealed).decode(), "key_id": key["key_id"]}).encode())
print("LLMOPS_CI_SECRET:", urllib.request.urlopen(req).status)
PYEOF
}

case "$MODE" in
  secrets) secrets ;;
  db) db ;;
  images) images "${2:-}" ;;
  app) app ;;
  tunnel) tunnel ;;
  ci-secret) ci_secret ;;
  full) load_secrets; secrets; db; images v1; app; tunnel ;;
  *) echo "unknown mode $MODE"; exit 2 ;;
esac
