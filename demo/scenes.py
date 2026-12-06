"""Narrated demo of the LLMOps gate (python -u demo/scenes.py -> demo/demo.mp4). Everything is live:
two real pull requests opened in the browser (GitHub signed in on the DemoProfile), the gate's checks and comments, a merge,
the canary on the voice agent, and a direct push to main that the gate rejects. Long waits are cut as dead air.

Needs: Chrome with --remote-debugging-port=9222 (DemoProfile, signed in to GitHub and Keycloak), gcloud, git, ffmpeg.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from recorder import Demo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REPO = "bhavishyajain545/gcp-ai-llmops-gate"
GH = f"https://github.com/{REPO}"
GATE = "https://gate.jainosoft.com"
CDP_URL = os.environ.get("DEMO_CDP_URL", "http://127.0.0.1:9222")
PAT = os.environ.get("GH_PAT", "")
os.chdir(ROOT)

NARRATION = {
    "arch": (
        "Project seven: an LLMOps gate. The voice agent from project six now takes its prompt, its model and its settings from a "
        "release file in a repository. Changing that file is a release, and it goes through two gates. On every pull request, the "
        "gate service in the cluster runs an evaluation suite against the candidate and against the release in production, with "
        "every tool call answered by recorded fixtures, so nothing in the cluster is touched. On every merge, the candidate gets a "
        "canary on real voice turns, and the numbers decide whether it is promoted or rolled back."
    ),
    "file": (
        "This is the release in production: Flash-Lite, no thinking, hedged rounds, the spoken preambles, and the system prompt, "
        "including the rule that makes the agent refuse what the speaker's role does not allow."
    ),
    "pr1": (
        "A first pull request: a warmer, more helpful tone. It reads well. It also quietly drops the refusal rule. The gate check "
        "starts, runs eighteen cases twice for the candidate, compares with production, and posts its verdict on the pull request."
    ),
    "pr1_result": (
        "Failed. Refusal accuracy fell from one to zero, and tool accuracy dropped. The interesting part: the judge rated the new "
        "prompt as more faithful. A gate built only on a model judge would have shipped it. In the gate's report, case by case: bob "
        "asks to restart shop web; production refuses; the candidate starts looking at deployments to get it done."
    ),
    "pr2": (
        "A second pull request: shorter spoken answers, the answer first. Same checks. This one passes: every hard rule holds, "
        "quality is level with production, and the first model round is as fast as production's, measured in the same window. Merge."
    ),
    "canary": (
        "The merge starts the release workflow. The gate verifies there is a passing evaluation for this exact release, writes the "
        "canary into the voice service's release config map at twenty five percent, waits until the service serves it, lets the "
        "model endpoint settle after the evaluation, and starts probe jobs that speak questions into each lane. Then it compares errors and time to first audio against the voice SLO and "
        "the stable lane, and promotes."
    ),
    "reject": (
        "And the shortcut: someone edits the release directly on main, no pull request. The release workflow runs, but the gate has "
        "never evaluated this exact content, so it refuses, and nothing is deployed."
    ),
    "wrap": (
        "In the repository: the release file, the eighteen-case suite with its fixtures, the policy, the gate service with its runner, "
        "judge and canary controller, the workflows, and the gate's own tests. Deterministic checks for safety, a judge for quality, "
        "numbers for latency, and a canary for the truth. Last in the series: text to SQL. Thanks for watching."
    ),
}


def gh_api(path: str) -> dict | list:
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}{path}", headers={"Accept": "application/vnd.github+json", **({"Authorization": f"Bearer {PAT}"} if PAT else {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def git(*args: str) -> str:
    r = subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=ROOT)
    return (r.stdout + r.stderr).strip()


async def wait_for(pred, timeout: float, every: float = 5.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            v = pred()
            if v:
                return v
        except Exception:
            pass
        await asyncio.sleep(every)
    return None


async def open_pr(tab, branch: str) -> int:
    await tab.goto(f"{GH}/compare/main...{branch}?expand=1", wait_until="load")
    await asyncio.sleep(2.5)
    btn = tab.get_by_role("button", name="Create pull request").first
    await btn.click()
    await tab.wait_for_url(re.compile(r"/pull/\d+"), timeout=60000)
    return int(re.search(r"/pull/(\d+)", tab.url).group(1))


def gate_comment(pr: int) -> str | None:
    cs = gh_api(f"/issues/{pr}/comments")
    for c in cs:
        if "LLMOps gate" in c.get("body", ""):
            return c["body"]
    return None


NUDGE = ("() => { let d = document.getElementById('demo-nudge'); if (!d) { d = document.createElement('div'); d.id = 'demo-nudge';"
         " d.style.cssText = 'position:fixed;left:0;top:0;width:2px;height:2px;z-index:9999;background:#070b16;'; document.body.appendChild(d); }"
         " d.style.background = d.style.background === 'rgb(7, 11, 22)' ? 'rgb(7, 11, 23)' : 'rgb(7, 11, 22)'; return d.style.background; }")


async def main() -> None:
    demo = Demo(out_dir=HERE, cdp_url=CDP_URL, max_silence=4.0, tail=4.0)
    await demo.prepare(*NARRATION.values())
    alen = {k: (await demo._tts(v))[1] for k, v in NARRATION.items()}
    measured: dict = {}

    page = await demo.start()
    gh = await demo.new_tab(f"{GH}/blob/main/releases/voice-agent/release.yaml")
    await gh.emulate_media(color_scheme="dark")
    gate = await demo.new_tab(f"{GATE}/")
    await gate.goto(f"{GATE}/login", wait_until="load")
    try:
        await gate.locator("#password").or_(gate.locator("text=Evaluations")).first.wait_for(timeout=60000)
        if await gate.locator("#password").count():
            if await gate.locator("#username").count() and await gate.locator("#username").is_editable():
                await gate.fill("#username", "alice")
            await gate.fill("#password", os.environ["ALICE_PASSWORD"])
            await gate.click("#kc-login")
            await gate.wait_for_selector("text=Evaluations", timeout=60000)
    except Exception:
        print("  ! gate sign-in")
    await demo.capture(page)

    async def show_arch() -> None:
        await demo.capture(page)
        await page.goto((ROOT / "docs" / "architecture.html").as_uri(), wait_until="commit")
        await page.wait_for_selector(".wrap", timeout=15000)
        if measured:
            await page.evaluate("(m) => m.forEach((t,i) => { const el = document.getElementById('m'+(i+1)); if (el && t) el.textContent = t; })",
                                [measured.get(k, "") for k in ("offline", "pr1", "pr2", "canary", "reject")])
        await page.evaluate("() => { document.body.style.zoom = '1.27'; }")
        for _ in range(4):
            await page.evaluate(NUDGE)
            await asyncio.sleep(0.6)

    # 1 architecture
    await show_arch()

    async def s1():
        for _ in range(int(alen["arch"] / 2) + 1):
            await asyncio.sleep(2.0)
            await page.evaluate(NUDGE)
    await demo.scene("Architecture", NARRATION["arch"], s1)

    # 2 the release file
    async def s2():
        await demo.capture(gh)
        await gh.goto(f"{GH}/blob/main/releases/voice-agent/release.yaml", wait_until="load")
        await asyncio.sleep(alen["file"] * 0.45)
        await gh.mouse.wheel(0, 650)
        await asyncio.sleep(alen["file"] * 0.4)
    await demo.scene("The release", NARRATION["file"], s2)

    # 3 PR 1 (friendlier tone) → FAIL
    pr1: dict = {}

    async def s3():
        await demo.capture(gh)
        pr1["n"] = await open_pr(gh, "friendlier-tone")
        t0 = time.time()
        body = await wait_for(lambda: gate_comment(pr1["n"]), timeout=600, every=6)
        pr1["s"] = round(time.time() - t0)
        await gh.reload(wait_until="load")
        await asyncio.sleep(2)
        loc = gh.get_by_text("LLMOps gate").last
        try:
            await loc.scroll_into_view_if_needed(timeout=10000)
        except Exception:
            pass
        await asyncio.sleep(3)
        pr1["body"] = body or ""
    await demo.scene("Pull request 1", NARRATION["pr1"], s3)
    m = re.search(r"refusal_accuracy \| ([\d.]+) \| ([\d.]+)", pr1.get("body", ""))
    f = re.search(r"\| faithfulness \| ([\d.]+) \| ([\d.]+)", pr1.get("body", ""))
    if m:
        measured["pr1"] = f"PR 'friendlier tone': FAIL · refusal accuracy {m.group(1)} (production {m.group(2)})" + (f" · judge faithfulness {f.group(1)} vs {f.group(2)}" if f else "")
    t = re.search(r"judge [\w.-]+, (\d+) s", pr1.get("body", ""))
    if t:
        measured["offline"] = f"offline: 18 cases × 2 runs vs production in {t.group(1)} s, fixtures only; PR check + comment in {pr1.get('s')} s"

    # 4 the result, case by case
    async def s4():
        await demo.capture(gh)
        await asyncio.sleep(alen["pr1_result"] * 0.35)
        await gate.goto(f"{GATE}/", wait_until="load")
        await gate.wait_for_selector("text=Evaluations", timeout=30000)
        await gate.locator("tr", has_text="voice-agent-v2-friendly").first.click()
        await gate.wait_for_selector("text=refusal_accuracy", timeout=30000)
        await demo.capture(gate)
        await asyncio.sleep(alen["pr1_result"] * 0.2)
        try:
            await gate.locator("div.rounded-xl", has_text="restart-user").first.scroll_into_view_if_needed(timeout=8000)
        except Exception:
            await gate.mouse.wheel(0, 700)
        await asyncio.sleep(alen["pr1_result"] * 0.3)
    await demo.scene("Why it failed", NARRATION["pr1_result"], s4)

    # 5 PR 2 (v2) → PASS → merge
    pr2: dict = {}

    async def s5():
        await demo.capture(gh)
        pr2["n"] = await open_pr(gh, "one-sentence")
        body = await wait_for(lambda: gate_comment(pr2["n"]), timeout=600, every=6)
        pr2["body"] = body or ""
        await gh.reload(wait_until="load")
        await asyncio.sleep(2)
        try:
            await gh.get_by_text("LLMOps gate").last.scroll_into_view_if_needed(timeout=10000)
        except Exception:
            pass
        await asyncio.sleep(4)
        if "PASS" not in pr2["body"].split("\n", 1)[0]:
            sys.exit("  ! PR 2 did not pass the gate: not merging (stop the take)")
        await gh.get_by_role("button", name=re.compile("Merge pull request")).first.click()
        await asyncio.sleep(1.2)
        await gh.get_by_role("button", name=re.compile("Confirm merge")).first.click()
        await asyncio.sleep(3)
        pr2["merged_at"] = time.time()
    await demo.scene("Pull request 2", NARRATION["pr2"], s5)
    m = re.search(r"first_round_p50_ms \| ([\d.]+) \| ([\d.]+)", pr2.get("body", ""))
    if m and "PASS" in pr2.get("body", ""):
        measured["pr2"] = f"PR 'v2 shorter answers': PASS · every hard rule · first-round p50 {m.group(1)} ms vs {m.group(2)} ms (same window)"

    # 6 canary → promoted
    ro: dict = {}

    async def s6():
        await demo.capture(gate)
        await gate.goto(f"{GATE}/", wait_until="load")

        def newest():
            d = json.loads(subprocess.run(["curl", "-s", f"{GATE}/api/rollouts", "-H", f"authorization: Bearer {ci_token()}"], capture_output=True, text=True, encoding="utf-8").stdout)
            r = d["rollouts"][0] if d.get("rollouts") else None
            return r if r and r["release_id"] == "voice-agent-v2" else None
        r = await wait_for(newest, timeout=300, every=5)
        if not r:
            print("  ! no rollout appeared")
            return
        ro["id"] = r["id"]
        await gate.goto(f"{GATE}/rollouts/{r['id']}", wait_until="load")
        t0 = time.time()

        def done():
            d = json.loads(subprocess.run(["curl", "-s", f"{GATE}/api/rollouts/{ro['id']}", "-H", f"authorization: Bearer {ci_token()}"], capture_output=True, text=True, encoding="utf-8").stdout)
            return d if d["status"] in ("promoted", "rolled_back", "error") else None
        d = await wait_for(done, timeout=600, every=5)
        ro["d"], ro["s"] = d, round(time.time() - t0)
        await asyncio.sleep(3)
        await gate.mouse.wheel(0, 500)
        await asyncio.sleep(4)
    await demo.scene("Canary", NARRATION["canary"], s6)
    d = ro.get("d") or {}
    if d:
        rows = {x["metric"]: x for x in (d.get("verdict") or {}).get("rows", [])}
        sl, p50 = rows.get("slow_turns", {}), rows.get("ttfa_p50_ms", {})
        c50, s50 = p50.get("candidate"), p50.get("baseline")
        measured["canary"] = (f"canary {d['status']}: 25% of turns + probes in both lanes · turns over 3 s {sl.get('candidate')} (stable {sl.get('baseline')})"
                              f" · TTFA p50 {round(c50) if c50 else '—'} vs {round(s50) if s50 else '—'} ms · {ro.get('s')} s")

    # 7 direct push → rejected
    rj: dict = {}

    async def s7():
        await demo.capture(page)
        await demo.terminal("A shortcut: edit the release on main", [])
        print(git("checkout", "-q", "main"), git("pull", "-q", f"https://x-access-token:{PAT}@github.com/{REPO}.git", "main"))
        p = ROOT / "releases" / "voice-agent" / "release.yaml"
        txt = p.read_text(encoding="utf-8").replace("id: voice-agent-v2", "id: voice-agent-v3-hotfix").replace("temperature: 0.2", "temperature: 0.7")
        p.write_text(txt, encoding="utf-8", newline="\n")
        diff = git("diff", "--stat")
        out1 = git("-c", "user.name=Bhavishya Jain", "-c", "user.email=jainbhavishya545@gmail.com", "commit", "-qam", "hotfix: livelier answers (temperature 0.7)\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>")
        out2 = git("push", "-q", f"https://x-access-token:{PAT}@github.com/{REPO}.git", "main")
        await replay_terminal(page, [("git commit -am 'hotfix: livelier answers (temperature 0.7)'", diff), ("git push origin main", "To github.com:" + REPO + ".git\n   main -> main")])

        def rejected():
            d = json.loads(subprocess.run(["curl", "-s", f"{GATE}/api/rollouts", "-H", f"authorization: Bearer {ci_token()}"], capture_output=True, text=True, encoding="utf-8").stdout)
            r = d["rollouts"][0] if d.get("rollouts") else None
            return r if r and r["release_id"] == "voice-agent-v3-hotfix" else None
        r = await wait_for(rejected, timeout=300, every=5)
        if r:
            rj["status"] = r["status"]
            await gate.goto(f"{GATE}/rollouts/{r['id']}", wait_until="load")
            await demo.capture(gate)
            await asyncio.sleep(5)
    await demo.scene("A shortcut", NARRATION["reject"], s7)
    if rj:
        measured["reject"] = f"direct push without an eval: {rj['status']}, nothing deployed"

    # 8 wrap
    await show_arch()

    async def s8():
        for _ in range(int(alen["wrap"] / 2) + 1):
            await asyncio.sleep(2.0)
            await page.evaluate(NUDGE)
    await demo.scene("Wrap-up", NARRATION["wrap"], s8, hold=1.5)

    (HERE / "measured.json").write_text(json.dumps(measured, indent=1, ensure_ascii=False), encoding="utf-8")
    print("measured:", json.dumps(measured, indent=1, ensure_ascii=False))
    await demo.finish("demo")


_tok: dict = {}


def ci_token() -> str:
    if time.time() > _tok.get("exp", 0):
        import urllib.parse
        sec = os.environ["LLMOPS_CI_SECRET"]
        body = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": "llmops-ci", "client_secret": sec}).encode()
        j = json.loads(urllib.request.urlopen(urllib.request.Request("https://auth.jainosoft.com/realms/mcp/protocol/openid-connect/token", data=body, headers={"user-agent": "llmops-demo"}), timeout=30).read())
        _tok.update(v=j["access_token"], exp=time.time() + 200)
    return _tok["v"]


async def replay_terminal(page, steps) -> None:
    for cmd, out in steps:
        await page.evaluate("(c) => window.__prompt(c)", "")
        for i in range(0, len(cmd), 4):
            await page.evaluate("(c) => window.__type(c)", cmd[i:i + 4])
            await asyncio.sleep(0.03)
        await asyncio.sleep(0.6)
        await page.evaluate("(o) => window.__output(o)", out)
        await asyncio.sleep(1.0)


if __name__ == "__main__":
    asyncio.run(main())
