"""What the GitHub Actions run: submit a release to the LLMOps gate and wait for the verdict.

  python ci/gate_client.py eval     # pull request: offline eval vs production → markdown for the PR, exit 1 on FAIL
  python ci/gate_client.py rollout  # push to main: canary → promote / roll back, exit 1 unless promoted (or no-op)
Env: LLMOPS_CI_SECRET (repository secret), DOMAIN, PR_NUMBER, GITHUB_SHA, PR_TITLE, GITHUB_HEAD_REF; writes gate-report.md.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse
import urllib.request

D = os.environ.get("DOMAIN", "jainosoft.com")
GATE = os.environ.get("GATE_URL", f"https://gate.{D}")


def http(method: str, url: str, body: dict | None = None, token: str | None = None, form: dict | None = None) -> dict:
    data, h = None, {"user-agent": "llmops-ci"}
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        h["content-type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body).encode()
        h["content-type"] = "application/json"
    if token:
        h["authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h, method=method), timeout=60) as r:
        return json.loads(r.read())


def token() -> str:
    return http("POST", f"https://auth.{D}/realms/mcp/protocol/openid-connect/token",
                form={"grant_type": "client_credentials", "client_id": "llmops-ci", "client_secret": os.environ["LLMOPS_CI_SECRET"]})["access_token"]


def read(p: str) -> str:
    return open(p, encoding="utf-8").read()


def main() -> int:
    mode = sys.argv[1]
    tok = token()
    payload = {"release_yaml": read("releases/voice-agent/release.yaml"), "policy_yaml": read("gate-policy.yaml"), "sha": os.environ.get("GITHUB_SHA")}
    if mode == "eval":
        payload.update(suite_yaml=read("evals/voice-agent.yaml"), pr=int(os.environ["PR_NUMBER"]) if os.environ.get("PR_NUMBER") else None,
                       ref=os.environ.get("GITHUB_HEAD_REF"), title=os.environ.get("PR_TITLE", ""))
        r = http("POST", f"{GATE}/api/evals", payload, tok)
        print("eval", r["id"], r["url"], flush=True)
        for _ in range(240):
            time.sleep(10)
            e = http("GET", f"{GATE}/api/evals/{r['id']}", token=tok if time.time() else tok)
            print(" ", e["status"], e.get("progress") or "", flush=True)
            if e["status"] in ("done", "error"):
                break
        md = e.get("markdown") or f"❌ gate error: {e.get('error')}"
        open("gate-report.md", "w", encoding="utf-8").write(md)
        print(md)
        return 0 if e["status"] == "done" and (e.get("verdict") or {}).get("pass") else 1
    r = http("POST", f"{GATE}/api/rollouts", payload, tok)
    print("rollout", r["id"], r["status"], r["url"], flush=True)
    for _ in range(120):
        ro = http("GET", f"{GATE}/api/rollouts/{r['id']}", token=tok)
        for ev in ro.get("events") or []:
            pass
        if ro["status"] in ("promoted", "rolled_back", "rejected", "error", "noop"):
            break
        time.sleep(10)
    md = (ro.get("markdown") or "") + "\n\n" + "\n".join(f"- {e['at']} **{e['kind']}** {e['text']}" for e in ro.get("events") or [])
    open("gate-report.md", "w", encoding="utf-8").write(md)
    print(md)
    return 0 if ro["status"] in ("promoted", "noop") else 1


if __name__ == "__main__":
    sys.exit(main())
