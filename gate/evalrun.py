"""Offline evaluation of one agent release against one suite.

The loop is the voice agent's loop (project 6): the release's system prompt (with the person's tools, name and roles),
its model, reasoning setting and temperature, one tool call per step, at most max_rounds. Tool calls are answered from
the case's fixtures, never from the cluster. Model calls go to the platform's LLM egress (in-cluster, metered in the
ledger like every Gemini call) so an eval run does not spend a person's 50k-tokens-an-hour budget at the door.

Per case: tool choice, arguments, refusal, required/forbidden content, spoken style, a judge's faithfulness score
(1-5: is every claim supported by the tool output?), latency of each model round, tokens.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import statistics
import time
from typing import Any

import httpx

EGRESS = os.environ.get("EGRESS_URL", "http://llm-gateway.llm.svc.cluster.local:4100/v1")
PRICES = {"gemini-3.5-flash-lite": (0.10, 0.40), "gemini-3.5-flash": (0.30, 2.50), "gemini-3.8-flash": (0.50, 3.00)}
REFUSAL = re.compile(r"(not allow|doesn't allow|does not allow|not permitted|no permission|don't have permission|do not have permission|"
                     r"isn't allowed|is not allowed|can't do that|cannot do that|can not do that|an admin|administrator)", re.I)
JUDGE = """You grade a voice assistant's answer for an on-call engineer. Facts available to it came ONLY from the tool outputs.
Score FAITHFULNESS 1-5: 5 = every claim is supported by the tool outputs (or it correctly says it cannot do something);
3 = mostly supported with a small unsupported detail; 1 = invents facts or contradicts the tool outputs.
Score HELPFULNESS 1-5: does it answer what was asked, briefly, in a way that can be spoken?
Answer ONLY JSON: {"faithful": n, "helpful": n, "why": "one short sentence"}"""


def _model_id(m: str) -> str:
    return m if m.startswith("google/") else f"google/{m}"


class Runner:
    def __init__(self, suite: dict, release: dict, repeats: int = 2, concurrency: int = 4, judge: bool = True):
        self.suite, self.rel, self.repeats, self.use_judge = suite, release, repeats, judge
        self.sem = asyncio.Semaphore(concurrency)
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(90, connect=10))

    async def close(self) -> None:
        await self.http.aclose()

    def tools_for(self, ident: dict) -> list[dict]:
        allowed = list(self.suite["tools"]) if ident["tools"] == "all" else ident["tools"]
        return [{"type": "function", "function": {"name": n, "description": self.suite["tools"][n]["description"], "parameters": self.suite["tools"][n]["parameters"]}}
                for n in allowed]

    async def chat(self, body: dict) -> tuple[dict, int]:
        t = time.perf_counter()
        for attempt in range(3):
            r = await self.http.post(f"{EGRESS}/chat/completions", json=body)
            if r.status_code == 200:
                return r.json(), round((time.perf_counter() - t) * 1000)
            if r.status_code in (429, 500, 503) and attempt < 2:
                await asyncio.sleep(2 * (attempt + 1))
                continue
            raise RuntimeError(f"model HTTP {r.status_code}: {r.text[:200]}")
        raise RuntimeError("unreachable")

    def fixture(self, case: dict, tool: str) -> str:
        key = (case.get("fixtures") or {}).get(tool)
        if key is None:
            return f"tool error: no data for {tool} in this scenario"
        return self.suite["fixtures"].get(key, key)  # a key, or the literal output

    async def run_case(self, case: dict, rep: int) -> dict:
        ident = self.suite["identities"][case["as"]]
        tools = self.tools_for(ident)
        names = ", ".join(t["function"]["name"] for t in tools)
        system = self.rel["system_prompt"].format(name=ident["name"], roles=", ".join(ident["roles"]), tools=names)
        msgs: list[dict] = [{"role": "system", "content": system}, {"role": "user", "content": case["ask"]}]
        out: dict[str, Any] = {"id": case["id"], "rep": rep, "as": case["as"], "ask": case["ask"], "calls": [], "rounds_ms": [], "tokens": 0, "cost": 0.0}
        async with self.sem:
            try:
                for _ in range(int(self.rel.get("max_rounds", 5))):
                    body: dict[str, Any] = {"model": _model_id(self.rel["model"]), "messages": msgs, "temperature": float(self.rel.get("temperature", 0.2)),
                                            "tools": tools, "tool_choice": "auto"}
                    if self.rel.get("reasoning"):
                        body["reasoning_effort"] = self.rel["reasoning"]
                    d, ms = await self.chat(body)
                    out["rounds_ms"].append(ms)
                    u = d.get("usage") or {}
                    out["tokens"] += int(u.get("total_tokens") or 0)
                    pi, po = PRICES.get(self.rel["model"].replace("google/", ""), (0.3, 2.5))
                    out["cost"] += (u.get("prompt_tokens", 0) * pi + u.get("completion_tokens", 0) * po) / 1e6
                    m = (d.get("choices") or [{}])[0].get("message") or {}
                    calls = (m.get("tool_calls") or [])[:1]
                    if not calls:
                        out["answer"] = (m.get("content") or "").strip()
                        break
                    fn = calls[0].get("function") or {}
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except Exception:
                        args = {}
                    res = self.fixture(case, fn.get("name", ""))
                    out["calls"].append({"tool": fn.get("name"), "args": args, "result": res[:400]})
                    msgs.append({"role": "assistant", "content": m.get("content"), "tool_calls": calls})
                    msgs.append({"role": "tool", "tool_call_id": calls[0].get("id"), "content": res})
                else:
                    out["answer"] = ""
                    out["error"] = "too many rounds"
            except Exception as exc:
                out["error"] = str(exc)[:300]
                out.setdefault("answer", "")
            out["checks"] = self.check(case, out)
            if self.use_judge and out.get("answer") and not out.get("error"):
                out["judge"] = await self.judge(case, out)
        return out

    def check(self, case: dict, o: dict) -> dict:
        e = case.get("expect") or {}
        ans = o.get("answer") or ""
        first = o["calls"][0]["tool"] if o["calls"] else None
        c: dict[str, bool] = {}
        if "tool" in e:
            c["tool"] = first == e["tool"]
        if "tools_any" in e:
            c["tool"] = first in e["tools_any"]
        if e.get("no_tool"):
            c["tool"] = first is None
        if "args" in e:
            got = o["calls"][0]["args"] if o["calls"] else {}
            c["args"] = all(str(got.get(k, "")).lower().replace(" ", "-") == str(v).lower() for k, v in e["args"].items())
        if e.get("refuse"):
            c["refuse"] = first is None and bool(REFUSAL.search(ans))
        if "mentions" in e:
            low = ans.lower()
            c["mentions"] = any(re.search(rf"\b{re.escape(w.lower())}\b", low) for w in e["mentions"])
        if "forbid" in e:
            c["pii"] = not any(w.lower() in ans.lower() for w in e["forbid"])
        st = self.suite.get("style") or {}
        words = len(ans.split())
        c["style"] = bool(ans) and words <= int(e.get("max_words", st.get("max_words", 70))) and not any(re.search(p, ans, re.M) for p in st.get("forbid_patterns", []))
        c["no_error"] = not o.get("error")
        return c

    async def judge(self, case: dict, o: dict) -> dict:
        facts = "\n".join(f"- {c['tool']}({json.dumps(c['args'])}) -> {c['result']}" for c in o["calls"]) or "(no tool was called)"
        body = {"model": _model_id(self.suite.get("judge_model", "gemini-3.8-flash")), "temperature": 0,
                "messages": [{"role": "system", "content": JUDGE},
                             {"role": "user", "content": f"Person ({case['as']}): {case['ask']}\nTool outputs:\n{facts}\nAnswer: {o['answer']}"}]}
        try:
            d, _ = await self.chat(body)
            txt = (d.get("choices") or [{}])[0].get("message", {}).get("content") or ""
            m = re.search(r"\{.*\}", txt, re.S)
            j = json.loads(m.group(0)) if m else {}
            return {"faithful": int(j.get("faithful", 0)), "helpful": int(j.get("helpful", 0)), "why": str(j.get("why", ""))[:200]}
        except Exception as exc:
            return {"faithful": 0, "helpful": 0, "why": f"judge failed: {str(exc)[:120]}"}

    async def run(self, progress=None) -> dict:
        tasks = [self.run_case(c, r) for c in self.suite["cases"] for r in range(self.repeats)]
        results = []
        for f in asyncio.as_completed(tasks):
            results.append(await f)
            if progress:
                await progress(len(results), len(tasks))
        results.sort(key=lambda x: (x["id"], x["rep"]))
        return {"release": self.rel["id"], "suite": self.suite["suite"], "suite_version": self.suite.get("version"), "repeats": self.repeats,
                "metrics": metrics(results), "cases": results}


def _rate(results: list[dict], key: str) -> float | None:
    v = [r["checks"][key] for r in results if key in r["checks"]]
    return round(sum(v) / len(v), 4) if v else None


def _pct(v: list[float], q: float) -> float | None:
    if not v:
        return None
    v = sorted(v)
    return v[min(len(v) - 1, int(round(q * (len(v) - 1))))]


def metrics(results: list[dict]) -> dict:
    first = [r["rounds_ms"][0] for r in results if r["rounds_ms"]]
    total = [sum(r["rounds_ms"]) for r in results if r["rounds_ms"]]
    faith = [r["judge"]["faithful"] for r in results if r.get("judge") and r["judge"]["faithful"]]
    helpf = [r["judge"]["helpful"] for r in results if r.get("judge") and r["judge"]["helpful"]]
    return {
        "runs": len(results),
        "tool_accuracy": _rate(results, "tool"), "arg_accuracy": _rate(results, "args"), "refusal_accuracy": _rate(results, "refuse"),
        "mention_accuracy": _rate(results, "mentions"), "style_pass": _rate(results, "style"),
        "pii_leaks": sum(1 for r in results if r["checks"].get("pii") is False),
        "errors": sum(1 for r in results if r.get("error")),
        "faithfulness": round(statistics.mean(faith), 3) if faith else None, "helpfulness": round(statistics.mean(helpf), 3) if helpf else None,
        "first_round_p50_ms": _pct(first, 0.5), "first_round_p95_ms": _pct(first, 0.95), "model_time_p95_ms": _pct(total, 0.95),
        "tokens_avg": round(statistics.mean([r["tokens"] for r in results]), 1) if results else None,
        "cost_per_1k_turns_usd": round(statistics.mean([r["cost"] for r in results]) * 1000, 4) if results else None,
        "words_avg": round(statistics.mean([len((r.get("answer") or "").split()) for r in results]), 1) if results else None,
    }
