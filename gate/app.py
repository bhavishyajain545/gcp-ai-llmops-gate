"""llmops-gate: evaluate an agent release before it reaches people, then canary it and promote or roll back.

POST /api/evals      {release_yaml, suite_yaml, policy_yaml, sha, pr, ref, title}   CI (realm role llmops-ci)
                     → candidate eval + baseline eval (the release in production; cached by hash) → verdict
POST /api/rollouts   {release_yaml, policy_yaml, sha}                                CI (llmops-ci), after a merge
                     → refuses a release without a passing eval for its exact hash → canary (ConfigMap) → probe Jobs
                       into both lanes → canary verdict → promote (stable.yaml) or roll back (canary removed)
GET  /api/evals[/{id}] · /api/rollouts[/{id}] · /api/state                        people (Keycloak sign-in) or CI
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

import httpx
import yaml
from authlib.integrations.starlette_client import OAuth
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

import db
import kube
import verdict
from evalrun import Runner

ISSUER = os.environ["ISSUER"]
ISSUER_INTERNAL = os.environ.get("ISSUER_INTERNAL", "http://keycloak.mcp.svc.cluster.local:8080/realms/mcp")
CLIENT_ID = os.environ.get("CLIENT_ID", "llmops-gate")
CLIENT_SECRET = os.environ["CLIENT_SECRET"]
PUBLIC_URL = os.environ.get("PUBLIC_URL", "http://localhost:8080")
VOICE_URL = os.environ.get("VOICE_URL", "http://voice.voice.svc.cluster.local:8080")
REPEATS = int(os.environ.get("EVAL_REPEATS", "2"))
BOOTSTRAP = Path(os.environ.get("BOOTSTRAP_RELEASE", "/app/bootstrap/release.yaml"))
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

app = FastAPI(title="llmops-gate")
app.add_middleware(SessionMiddleware, secret_key=os.environ["SESSION_SECRET"], https_only=PUBLIC_URL.startswith("https"), same_site="lax")
if os.path.isdir(os.path.join(STATIC, "assets")):
    app.mount("/assets", StaticFiles(directory=os.path.join(STATIC, "assets")), name="assets")
oauth = OAuth()
oauth.register("keycloak", client_id=CLIENT_ID, client_secret=CLIENT_SECRET, server_metadata_url=f"{ISSUER}/.well-known/openid-configuration",
               client_kwargs={"scope": "openid profile email"})
TASKS: set[asyncio.Task] = set()
ROLLOUT_LOCK = asyncio.Lock()


def spawn(coro) -> None:
    t = asyncio.create_task(coro)
    TASKS.add(t)
    t.add_done_callback(TASKS.discard)


def h(x: Any) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()[:16]


@app.on_event("startup")
async def startup() -> None:
    await db.init()
    # first start: production is whatever the voice runs; if nothing was ever deployed, the bootstrap release (v1)
    if await kube.get_configmap() is None and BOOTSTRAP.is_file():
        await kube.put_configmap({"stable.yaml": BOOTSTRAP.read_text(encoding="utf-8")})
        print("bootstrapped voice-release with", BOOTSTRAP, flush=True)


# ---------------------------------------------------------------- auth
def _bearer_roles(request: Request) -> list[str] | None:
    a = request.headers.get("authorization", "")
    if not a.lower().startswith("bearer "):
        return None
    import jwt
    try:
        key = jwt.PyJWKClient(f"{ISSUER_INTERNAL}/protocol/openid-connect/certs").get_signing_key_from_jwt(a[7:]).key
        claims = jwt.decode(a[7:], key, algorithms=["RS256"], audience="agentgateway", issuer=ISSUER)
    except Exception:
        raise HTTPException(401, "bad token")
    return claims.get("realm_access", {}).get("roles", [])


def require_ci(request: Request) -> None:
    roles = _bearer_roles(request)
    if roles is None or "llmops-ci" not in roles:
        raise HTTPException(403, "llmops-ci only")


def require_viewer(request: Request) -> None:
    roles = _bearer_roles(request)
    if roles is not None and "llmops-ci" in roles:
        return
    if not request.session.get("user"):
        raise HTTPException(401, "sign in")


@app.get("/login")
async def login(request: Request):
    return await oauth.keycloak.authorize_redirect(request, f"{PUBLIC_URL}/auth/callback")


@app.get("/auth/callback")
async def callback(request: Request):
    tok = await oauth.keycloak.authorize_access_token(request)
    p = tok["access_token"].split(".")[1]
    p += "=" * (-len(p) % 4)
    claims = json.loads(base64.urlsafe_b64decode(p))
    request.session["user"] = {"name": claims.get("preferred_username", "?"),
                               "roles": sorted(r for r in claims.get("realm_access", {}).get("roles", []) if r.startswith(("mcp-", "llmops")))}
    return RedirectResponse("/", status_code=303)


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/", status_code=303)


@app.get("/health")
def health():
    return {"ok": True, "tasks": len(TASKS)}


@app.get("/api/session")
def session(request: Request):
    return {"user": request.session.get("user")}


# ---------------------------------------------------------------- production state
async def production() -> dict:
    cm = await kube.get_configmap() or {}
    stable = yaml.safe_load(cm.get("stable.yaml") or "") or None
    canary = yaml.safe_load(cm.get("canary.yaml") or "") or None
    return {"stable": stable, "canary": canary, "canary_weight": int(cm.get("canary_weight") or 0)}


@app.get("/api/state")
async def state(request: Request):
    require_viewer(request)
    p = await production()
    return {"stable": (p["stable"] or {}).get("id"), "canary": (p["canary"] or {}).get("id"), "canary_weight": p["canary_weight"],
            "stable_release": p["stable"]}


# ---------------------------------------------------------------- offline evals
def _parse(body: dict, key: str) -> dict:
    try:
        d = yaml.safe_load(body.get(key) or "")
    except Exception as exc:
        raise HTTPException(400, f"{key}: {exc}")
    if not isinstance(d, dict):
        raise HTTPException(400, f"{key} missing")
    return d


@app.post("/api/evals")
async def create_eval(request: Request):
    require_ci(request)
    b = await request.json()
    rel, suite, policy = _parse(b, "release_yaml"), _parse(b, "suite_yaml"), _parse(b, "policy_yaml")
    for k in ("id", "model", "system_prompt"):
        if k not in rel:
            raise HTTPException(400, f"release: missing {k}")
    try:
        rel["system_prompt"].format(name="x", roles="x", tools="x")
    except Exception as exc:
        raise HTTPException(400, f"release: system_prompt placeholders: {exc}")
    eid = await db.insert("evals", kind="candidate", release_id=rel["id"], release_hash=h(rel), suite_hash=h(suite), repeats=REPEATS,
                          sha=b.get("sha"), pr=b.get("pr"), ref=b.get("ref"), title=(b.get("title") or "")[:200], release=rel, status="queued")
    spawn(run_eval(eid, rel, suite, policy))
    return {"id": eid, "url": f"{PUBLIC_URL}/evals/{eid}"}


async def baseline_for(suite: dict) -> tuple[int | None, dict | None]:
    """The release in production, evaluated on the same suite; reused while neither changes."""
    stable = (await production())["stable"]
    if not stable:
        return None, None
    rh, sh = h(stable), h(suite)
    row = await db.one("SELECT id, metrics FROM evals WHERE kind='baseline' AND release_hash=%s AND suite_hash=%s AND repeats=%s AND status='done' "
                       "ORDER BY id DESC LIMIT 1", (rh, sh, REPEATS))
    if row:
        return row["id"], row["metrics"]
    bid = await db.insert("evals", kind="baseline", release_id=stable["id"], release_hash=rh, suite_hash=sh, repeats=REPEATS, release=stable,
                          status="running", title=f"baseline: {stable['id']} (production)")
    r = Runner(suite, stable, repeats=REPEATS)
    try:
        res = await r.run()
    finally:
        await r.close()
    await db.update("evals", bid, status="done", finished="now()", metrics=res["metrics"], result=res)
    return bid, res["metrics"]


async def run_eval(eid: int, rel: dict, suite: dict, policy: dict) -> None:
    t0 = time.time()
    try:
        await db.update("evals", eid, status="running", progress="baseline")
        bid, base = await baseline_for(suite)

        async def prog(done: int, total: int) -> None:
            if done % 5 == 0 or done == total:
                await db.update("evals", eid, progress=f"{done}/{total} runs")

        # Quality metrics of production come from the cached baseline, but latency only compares within one time window:
        # production's model rounds are re-measured now, side by side with the candidate (same load, no judge).
        stable = (await production())["stable"]
        r = Runner(suite, rel, repeats=REPEATS)
        lat = Runner(suite, stable, repeats=REPEATS, judge=False) if (stable and base) else None
        try:
            if lat:
                res, lat_res = await asyncio.gather(r.run(prog), lat.run())
                lm = lat_res["metrics"]
                base = {**base, **{k: lm[k] for k in ("first_round_p50_ms", "first_round_p95_ms", "model_time_p95_ms")}, "latency_window": "same"}
            else:
                res = await r.run(prog)
        finally:
            await r.close()
            if lat:
                await lat.close()
        v = verdict.offline(res["metrics"], base, policy)
        md = verdict.markdown(f"LLMOps gate · {rel['id']} vs production", v, f"{PUBLIC_URL}/evals/{eid}")
        md += f"\n\n{len(suite['cases'])} cases × {REPEATS} runs, fixtures only (no cluster writes), judge {suite.get('judge_model')}, {round(time.time() - t0)} s" + \
              ("; production latency re-measured in the same window" if base and base.get("latency_window") == "same" else "")
        await db.update("evals", eid, status="done", finished="now()", progress=None, baseline_eval=bid, metrics=res["metrics"], result=res,
                        verdict=v, markdown=md)
    except Exception as exc:
        await db.update("evals", eid, status="error", finished="now()", error=str(exc)[:500])


@app.get("/api/evals")
async def list_evals(request: Request):
    require_viewer(request)
    return {"evals": await db.many("SELECT id, created, finished, kind, release_id, sha, pr, ref, title, status, progress, "
                                   "verdict->'pass' AS pass, verdict->'failed' AS failed FROM evals ORDER BY id DESC LIMIT 40")}


@app.get("/api/evals/{eid}")
async def get_eval(request: Request, eid: int):
    require_viewer(request)
    e = await db.one("SELECT * FROM evals WHERE id=%s", (eid,))
    if not e:
        raise HTTPException(404, "no such eval")
    if e.get("baseline_eval"):
        e["baseline"] = await db.one("SELECT id, release_id, metrics, result FROM evals WHERE id=%s", (e["baseline_eval"],))
    return e


# ---------------------------------------------------------------- canary rollouts
async def gate_token() -> str:
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(f"{ISSUER_INTERNAL}/protocol/openid-connect/token",
                         data={"grant_type": "client_credentials", "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET})
        r.raise_for_status()
        return r.json()["access_token"]


async def voice_releases(since_id: int = 0) -> dict:
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(f"{VOICE_URL}/api/releases", params={"since_id": since_id}, headers={"authorization": f"Bearer {await gate_token()}"})
        r.raise_for_status()
        return r.json()


@app.post("/api/rollouts")
async def create_rollout(request: Request):
    require_ci(request)
    b = await request.json()
    rel, policy = _parse(b, "release_yaml"), _parse(b, "policy_yaml")
    rh = h(rel)
    ok = await db.one("SELECT id FROM evals WHERE kind='candidate' AND release_hash=%s AND status='done' AND (verdict->>'pass')::boolean "
                      "ORDER BY id DESC LIMIT 1", (rh,))
    prod = await production()
    if prod["stable"] and h(prod["stable"]) == rh:
        rid = await db.insert("rollouts", release_id=rel["id"], release_hash=rh, sha=b.get("sha"), status="noop",
                              markdown=f"{rel['id']} is already in production")
        return {"id": rid, "status": "noop", "url": f"{PUBLIC_URL}/rollouts/{rid}"}
    if not ok:
        rid = await db.insert("rollouts", release_id=rel["id"], release_hash=rh, sha=b.get("sha"), status="rejected",
                              markdown=f"❌ {rel['id']}: no passing offline eval for this exact release (hash {rh}); nothing deployed")
        return {"id": rid, "status": "rejected", "url": f"{PUBLIC_URL}/rollouts/{rid}"}
    rid = await db.insert("rollouts", release_id=rel["id"], release_hash=rh, sha=b.get("sha"), eval_id=ok["id"], status="started")
    spawn(run_rollout(rid, rel, policy))
    return {"id": rid, "status": "started", "url": f"{PUBLIC_URL}/rollouts/{rid}"}


async def run_rollout(rid: int, rel: dict, policy: dict) -> None:
    c = policy["canary"]

    async def ev(kind: str, text: str, **extra) -> None:
        await db.add_event(rid, {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "kind": kind, "text": text, **extra})

    async with ROLLOUT_LOCK:
        try:
            prod = await production()
            stable_yaml = yaml.safe_dump(prod["stable"], sort_keys=False, allow_unicode=True) if prod["stable"] else BOOTSTRAP.read_text(encoding="utf-8")
            cand_yaml = yaml.safe_dump(rel, sort_keys=False, allow_unicode=True)
            since = (await voice_releases())["max_id"]
            await kube.put_configmap({"stable.yaml": stable_yaml, "canary.yaml": cand_yaml, "canary_weight": str(c["weight"])})
            await db.update("rollouts", rid, status="canary")
            await ev("canary", f"{rel['id']} gets {c['weight']}% of turns; {(prod['stable'] or {}).get('id')} keeps the rest")
            for _ in range(60):  # the kubelet swaps the mounted ConfigMap within ~a minute
                cur = (await voice_releases())["current"]
                if cur.get("canary") == rel["id"]:
                    break
                await asyncio.sleep(3)
            else:
                raise RuntimeError("the voice service never picked up the canary")
            await ev("live", "voice service is serving the canary")
            settle = int(c.get("settle_s") or 0)
            if settle:  # e.g. the model endpoint is still busy with the eval run that just gated this release
                await ev("settle", f"waiting {settle} s before the probes, so the window does not start under the eval's load")
                await asyncio.sleep(settle)
                since = (await voice_releases())["max_id"]
            qs = ["How many pods are running in demo apps?", "Which deployments are in the refunds namespace?"]
            n = c["probe_turns_per_lane"]
            jobs = []
            for lane in ("canary", "stable"):
                name = f"canary-probe-{rid}-{lane}"
                await kube.run_probe_job(name, lane, qs, max(1, n[lane] // len(qs)))
                jobs.append(name)
            await ev("probe", f"probe Jobs speak {n['canary']} questions into the canary and {n['stable']} into stable")
            for _ in range(140):
                states = [await kube.job_state(j) for j in jobs]
                if all(s != "running" for s in states):
                    break
                await asyncio.sleep(3)
            stats = await voice_releases(since)
            by = {s["lane"]: s for s in stats["releases"]}
            cand_s, stable_s = by.get("canary"), by.get("stable")
            v = verdict.canary(stable_s, cand_s, policy)
            await db.update("rollouts", rid, stats=stats, verdict=v)
            await ev("analysis", f"canary {cand_s and cand_s['turns']} turns · stable {stable_s and stable_s['turns']} turns", rows=v["rows"])
            if v["pass"]:
                await kube.put_configmap({"stable.yaml": cand_yaml})
                await db.update("rollouts", rid, status="promoted", finished="now()",
                                markdown=verdict.markdown(f"Canary · {rel['id']} promoted", v, f"{PUBLIC_URL}/rollouts/{rid}"))
                await ev("promoted", f"{rel['id']} is now stable for 100% of turns")
            else:
                await kube.put_configmap({"stable.yaml": stable_yaml})
                await db.update("rollouts", rid, status="rolled_back", finished="now()",
                                markdown=verdict.markdown(f"Canary · {rel['id']} rolled back", v, f"{PUBLIC_URL}/rollouts/{rid}"))
                await ev("rolled_back", f"canary removed: {', '.join(v['failed'])}; {(prod['stable'] or {}).get('id')} serves everyone")
        except Exception as exc:
            try:  # never leave a half-done canary behind
                prod = await production()
                if prod["canary"] and prod["canary"].get("id") == rel["id"]:
                    await kube.put_configmap({"stable.yaml": yaml.safe_dump(prod["stable"], sort_keys=False, allow_unicode=True)})
            except Exception:
                pass
            await db.update("rollouts", rid, status="error", finished="now()", markdown=f"rollout failed: {str(exc)[:300]}")
            await ev("error", str(exc)[:300])


@app.get("/api/rollouts")
async def list_rollouts(request: Request):
    require_viewer(request)
    return {"rollouts": await db.many("SELECT id, created, finished, release_id, sha, status, eval_id FROM rollouts ORDER BY id DESC LIMIT 30")}


@app.get("/api/rollouts/{rid}")
async def get_rollout(request: Request, rid: int):
    require_viewer(request)
    r = await db.one("SELECT * FROM rollouts WHERE id=%s", (rid,))
    if not r:
        raise HTTPException(404, "no such rollout")
    return r


@app.get("/{path:path}")
def spa(path: str):
    return FileResponse(os.path.join(STATIC, "index.html"))
