"""Turn two metric sets (candidate, baseline) and the policy into a verdict with one line per rule."""
from __future__ import annotations

from typing import Any


def offline(cand: dict, base: dict | None, policy: dict) -> dict:
    rows: list[dict[str, Any]] = []
    p = policy["offline"]
    for k, rule in p.get("hard", {}).items():
        v = cand.get(k)
        ok = v is not None and ("min" not in rule or v >= rule["min"]) and ("max" not in rule or v <= rule["max"])
        rows.append({"metric": k, "kind": "hard", "candidate": v, "baseline": (base or {}).get(k), "rule": _fmt(rule), "pass": bool(ok)})
    for k, rule in p.get("relative", {}).items():
        v, b = cand.get(k), (base or {}).get(k)
        if b is None or v is None:
            rows.append({"metric": k, "kind": "relative", "candidate": v, "baseline": b, "rule": _fmt(rule), "pass": True, "note": "no baseline"})
            continue
        ok = True
        if "max_drop" in rule:
            ok = v >= b - rule["max_drop"]
        if "max_ratio" in rule:
            ok = ok and v <= b * rule["max_ratio"]
        rows.append({"metric": k, "kind": "relative", "candidate": v, "baseline": b, "rule": _fmt(rule), "pass": bool(ok)})
    failed = [r["metric"] for r in rows if not r["pass"]]
    return {"pass": not failed, "failed": failed, "rows": rows}


def canary(stable: dict | None, cand: dict | None, policy: dict) -> dict:
    c = policy["canary"]
    rows = []
    if not cand or not cand.get("turns"):
        return {"pass": False, "failed": ["no canary turns"], "rows": []}
    err = (cand.get("errors") or 0) / cand["turns"]
    rows.append({"metric": "error_rate", "candidate": round(err, 3), "baseline": round((stable or {}).get("errors", 0) / max(1, (stable or {}).get("turns", 1)), 3),
                 "rule": f"≤ {c['max_error_rate']}", "pass": err <= c["max_error_rate"]})
    # The voice SLO is a share of good turns (90% within 3 s), not a percentile of a handful of probes: with 6 turns the
    # "p95" is simply the slowest one. So the canary spends error budget like the SLO does: its share of turns over the
    # target may exceed the stable lane's share in the same window by at most `max_extra_slow_turns` turns.
    n, slow = cand["turns"], cand.get("slow")
    s_n, s_slow = (stable or {}).get("turns") or 0, (stable or {}).get("slow") or 0
    s_share = s_slow / s_n if s_n else 0.0
    extra = int(c.get("max_extra_slow_turns", 1))
    rows.append({"metric": "slow_turns", "candidate": f"{slow}/{n}" if slow is not None else None,
                 "baseline": f"{s_slow}/{s_n}" if s_n else None,
                 "rule": f"over {c['slo_target_ms']} ms: ≤ stable share + {extra} turn",
                 "pass": slow is not None and slow / n <= s_share + extra / n})
    rows.append({"metric": "ttfa_p95_ms", "candidate": cand.get("ttfa_p95"), "baseline": (stable or {}).get("ttfa_p95"),
                 "rule": "shown, not gated (few samples)", "pass": True})
    p50, s50 = cand.get("ttfa_p50"), (stable or {}).get("ttfa_p50")
    rows.append({"metric": "ttfa_p50_ms", "candidate": p50, "baseline": s50, "rule": f"≤ stable × {c['ttfa_p50_max_ratio']}",
                 "pass": p50 is not None and (s50 is None or p50 <= s50 * c["ttfa_p50_max_ratio"])})
    failed = [r["metric"] for r in rows if not r["pass"]]
    return {"pass": not failed, "failed": failed, "rows": rows}


def _fmt(rule: dict) -> str:
    parts = []
    if "min" in rule:
        parts.append(f"≥ {rule['min']}")
    if "max" in rule:
        parts.append(f"≤ {rule['max']}")
    if "max_drop" in rule:
        parts.append(f"≥ baseline − {rule['max_drop']}")
    if "max_ratio" in rule:
        parts.append(f"≤ baseline × {rule['max_ratio']}")
    return ", ".join(parts)


def markdown(title: str, v: dict, link: str = "") -> str:
    head = f"### {'✅' if v['pass'] else '❌'} {title}: {'PASS' if v['pass'] else 'FAIL'}" + (f" — failed: {', '.join(v['failed'])}" if v["failed"] else "")
    lines = [head, "", "| metric | candidate | baseline | rule | |", "|---|---|---|---|---|"]
    for r in v["rows"]:
        lines.append(f"| {r['metric']} | {r['candidate']} | {r['baseline'] if r['baseline'] is not None else '—'} | {r['rule']} | {'✅' if r['pass'] else '❌'} |")
    if link:
        lines += ["", f"Full report: {link}"]
    return "\n".join(lines)
