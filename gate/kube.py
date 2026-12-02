"""Just enough Kubernetes API for the gate, with the pod's service account (RBAC: k8s/gate.yaml, namespace voice only)."""
from __future__ import annotations

import json
import os

import httpx

SA = "/var/run/secrets/kubernetes.io/serviceaccount"
API = "https://kubernetes.default.svc"
NS = os.environ.get("TARGET_NAMESPACE", "voice")
CM = os.environ.get("RELEASE_CONFIGMAP", "voice-release")


def _client() -> httpx.AsyncClient:
    tok = open(f"{SA}/token").read()
    return httpx.AsyncClient(base_url=API, verify=f"{SA}/ca.crt", timeout=30, headers={"authorization": f"Bearer {tok}"})


async def get_configmap() -> dict | None:
    async with _client() as c:
        r = await c.get(f"/api/v1/namespaces/{NS}/configmaps/{CM}")
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json().get("data") or {}


async def put_configmap(data: dict) -> None:
    """Replace the release ConfigMap's data (stable.yaml, canary.yaml, canary_weight)."""
    body = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": CM, "namespace": NS, "labels": {"app.kubernetes.io/managed-by": "llmops-gate"}},
            "data": {k: v for k, v in data.items() if v is not None}}
    async with _client() as c:
        r = await c.get(f"/api/v1/namespaces/{NS}/configmaps/{CM}")
        if r.status_code == 404:
            r = await c.post(f"/api/v1/namespaces/{NS}/configmaps", json=body)
        else:
            body["metadata"]["resourceVersion"] = r.json()["metadata"]["resourceVersion"]
            r = await c.put(f"/api/v1/namespaces/{NS}/configmaps/{CM}", json=body)
        r.raise_for_status()


async def voice_image() -> str:
    async with _client() as c:
        r = await c.get(f"/apis/apps/v1/namespaces/{NS}/deployments/voice")
        r.raise_for_status()
        return r.json()["spec"]["template"]["spec"]["containers"][0]["image"]


async def run_probe_job(name: str, lane: str, questions: list[str], repeat: int) -> None:
    """A Job in the voice namespace that speaks probe questions into one release lane (probe.py --release)."""
    args = ["python", "probe.py", "--release", lane, "--repeat", str(repeat)]
    for q in questions:
        args += ["--question", q]
    job = {"apiVersion": "batch/v1", "kind": "Job",
           "metadata": {"name": name, "namespace": NS, "labels": {"app": "canary-probe", "app.kubernetes.io/managed-by": "llmops-gate"}},
           "spec": {"backoffLimit": 0, "activeDeadlineSeconds": 420, "ttlSecondsAfterFinished": 3600,
                    "template": {"spec": {"serviceAccountName": "voice", "restartPolicy": "Never",
                                          "securityContext": {"runAsUser": 1000, "runAsNonRoot": True},
                                          "containers": [{"name": "probe", "image": await voice_image(), "command": args,
                                                          "env": [{"name": "VOICE_WS", "value": "ws://voice.voice.svc.cluster.local:8080/ws"},
                                                                  {"name": "TOKEN_URL", "value": "http://keycloak.mcp.svc.cluster.local:8080/realms/mcp/protocol/openid-connect/token"},
                                                                  {"name": "PROBE_CLIENT_SECRET", "valueFrom": {"secretKeyRef": {"name": "voice-secrets", "key": "PROBE_CLIENT_SECRET"}}}],
                                                          "resources": {"requests": {"cpu": "100m", "memory": "192Mi"}, "limits": {"memory": "384Mi"}}}]}}}}
    async with _client() as c:
        r = await c.post(f"/apis/batch/v1/namespaces/{NS}/jobs", json=job)
        r.raise_for_status()


async def job_state(name: str) -> str:
    async with _client() as c:
        r = await c.get(f"/apis/batch/v1/namespaces/{NS}/jobs/{name}")
        r.raise_for_status()
        st = r.json().get("status") or {}
        if st.get("succeeded"):
            return "succeeded"
        if st.get("failed"):
            return "failed"
        return "running"


def dump(x) -> str:
    return json.dumps(x, default=str)
