import clsx from "clsx";
import { ArrowLeft, Check, FlaskConical, GitPullRequest, KeyRound, Moon, Rocket, ShieldCheck, Sun, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Badge, Code, Spinner } from "./components/ui";

type Row = { metric: string; kind?: string; candidate: number | string | null; baseline: number | string | null; rule: string; pass: boolean; note?: string };
type Verdict = { pass: boolean; failed: string[]; rows: Row[] };
type CaseRes = { id: string; rep: number; as: string; ask: string; calls: { tool: string; args: Record<string, unknown>; result: string }[]; answer?: string; error?: string;
  checks: Record<string, boolean>; judge?: { faithful: number; helpful: number; why: string }; rounds_ms: number[]; tokens: number };

async function api<T>(p: string): Promise<T> {
  const r = await fetch(p, { cache: "no-store" });
  if (!r.ok) throw new Error(String(r.status));
  return r.json() as Promise<T>;
}
function useRoute(): [string, (p: string) => void] {
  const [path, setPath] = useState(window.location.pathname);
  useEffect(() => { const f = () => setPath(window.location.pathname); window.addEventListener("popstate", f); return () => window.removeEventListener("popstate", f); }, []);
  return [path, (p: string) => { window.history.pushState({}, "", p); setPath(p); }];
}
function usePoll<T>(path: string, ms = 3000): T | null {
  const [d, setD] = useState<T | null>(null);
  useEffect(() => {
    let live = true;
    const load = () => api<T>(path).then((x) => live && setD(x)).catch(() => {});
    load();
    const t = setInterval(load, ms);
    return () => { live = false; clearInterval(t); };
  }, [path, ms]);
  return d;
}
const fmt = (v: number | string | null | undefined) => (v == null ? "—" : typeof v === "string" ? v : Number.isInteger(v) ? String(v) : v.toFixed(v < 10 ? 3 : 1));
const ago = (s?: string | null) => (s ? new Date(s).toLocaleString("en-GB", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "—");

export default function App() {
  const [user, setUser] = useState<{ name: string; roles: string[] } | null | undefined>();
  const [theme, setTheme] = useState<"dark" | "light">(() => { try { return localStorage.getItem("theme") === "light" ? "light" : "dark"; } catch { return "dark"; } });
  const [path, go] = useRoute();
  useEffect(() => { document.documentElement.classList.toggle("dark", theme === "dark"); try { localStorage.setItem("theme", theme); } catch { /* */ } }, [theme]);
  useEffect(() => { api<{ user: { name: string; roles: string[] } | null }>("/api/session").then((s) => setUser(s.user)).catch(() => setUser(null)); }, []);
  if (user === undefined) return <div className="grid h-full place-items-center text-mut">loading…</div>;
  if (!user) {
    return (
      <div className="grid h-full place-items-center p-6">
        <div className="rise w-full max-w-[560px] rounded-2xl border border-line bg-card p-8">
          <div className="flex items-center gap-3"><ShieldCheck className="h-6 w-6 text-ok" /><h1 className="m-0 text-2xl font-semibold">LLMOps gate</h1></div>
          <p className="text-soft">Every change to an agent's prompt or model is evaluated before it reaches people, against the release in production; a merge starts a canary that is promoted or rolled back by numbers.</p>
          <a href="/login" className="inline-flex items-center gap-2 rounded-xl bg-acc px-5 py-2.5 font-semibold text-white no-underline"><KeyRound className="h-4 w-4" /> Sign in with Keycloak</a>
        </div>
      </div>
    );
  }
  const me = path.match(/^\/evals\/(\d+)/);
  const mr = path.match(/^\/rollouts\/(\d+)/);
  return (
    <div className="min-h-full bg-bg">
      <header className="flex items-center gap-3 border-b border-line bg-side px-5 py-3">
        <button onClick={() => go("/")} className="flex items-center gap-2 text-[16px] font-semibold text-fg"><ShieldCheck className="h-5 w-5 text-ok" /> LLMOps gate</button>
        <span className="text-[12px] text-mut">AI platform · project 7 · evals before people, canaries after</span>
        <span className="ml-auto text-[13px] text-soft">{user.name} {user.roles.map((r) => <Badge key={r} tone={r === "mcp-admin" ? "vio" : "acc"} className="ml-1">{r}</Badge>)}</span>
        <button className="rounded-lg p-1.5 text-mut hover:text-fg" onClick={() => setTheme(theme === "dark" ? "light" : "dark")} aria-label="theme">{theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}</button>
        <a href="/logout" className="text-[13px] text-mut">sign out</a>
      </header>
      {me ? <EvalView id={me[1]} go={go} /> : mr ? <RolloutView id={mr[1]} go={go} /> : <Home go={go} />}
    </div>
  );
}

function Home({ go }: { go: (p: string) => void }) {
  const st = usePoll<{ stable: string | null; canary: string | null; canary_weight: number; stable_release: Record<string, unknown> | null }>("/api/state", 4000);
  const ev = usePoll<{ evals: { id: number; created: string; kind: string; release_id: string; pr: number | null; title: string; status: string; progress: string | null; pass: boolean | null; failed: string[] | null }[] }>("/api/evals");
  const ro = usePoll<{ rollouts: { id: number; created: string; release_id: string; status: string }[] }>("/api/rollouts");
  return (
    <div className="mx-auto max-w-[1280px] space-y-5 px-5 py-5">
      <div className="grid gap-4 md:grid-cols-3">
        <Card title="In production (voice agent)" icon={<Rocket className="h-4 w-4 text-ok" />}>
          <div className="text-[22px] font-semibold">{st?.stable ?? "—"}</div>
          <div className="mt-1 text-[13px] text-mut">{String(st?.stable_release?.model ?? "")} · reasoning {String(st?.stable_release?.reasoning ?? "—")} · hedge {String(st?.stable_release?.hedge_after_s ?? "—")} s</div>
        </Card>
        <Card title="Canary" icon={<FlaskConical className="h-4 w-4 text-warn" />}>
          {st?.canary ? <><div className="text-[22px] font-semibold text-warn">{st.canary}</div><div className="text-[13px] text-mut">{st.canary_weight}% of turns</div></> : <div className="text-[15px] text-mut">none</div>}
        </Card>
        <Card title="How a change ships" icon={<GitPullRequest className="h-4 w-4 text-acc" />}>
          <ol className="m-0 list-decimal pl-5 text-[13px] text-soft"><li>PR edits <Code>releases/voice-agent/release.yaml</Code></li><li>offline gate vs production → PR check</li><li>merge → canary → promote or roll back</li></ol>
        </Card>
      </div>
      <div className="grid gap-5 lg:grid-cols-[1fr_420px]">
        <Card title="Evaluations" icon={<ShieldCheck className="h-4 w-4 text-acc" />}>
          <table className="w-full text-[13.5px]"><tbody>
            {(ev?.evals ?? []).map((e) => (
              <tr key={e.id} onClick={() => go(`/evals/${e.id}`)} className="cursor-pointer border-t border-line hover:bg-user/40">
                <td className="py-2 pr-2 text-mut">#{e.id}</td>
                <td className="pr-2"><b>{e.release_id}</b>{e.kind === "baseline" && <Badge className="ml-2">baseline</Badge>}<div className="text-[12px] text-mut">{e.title || (e.pr ? `PR #${e.pr}` : "")}</div></td>
                <td className="pr-2">{e.status !== "done" ? <Badge tone={e.status === "error" ? "bad" : "acc"}>{e.status === "running" && <Spinner className="h-3 w-3" />} {e.progress || e.status}</Badge>
                  : e.kind === "baseline" ? <Badge>measured</Badge> : e.pass ? <Badge tone="ok"><Check className="h-3 w-3" /> pass</Badge> : <Badge tone="bad"><X className="h-3 w-3" /> fail · {(e.failed ?? []).join(", ")}</Badge>}</td>
                <td className="text-right text-[12px] text-mut">{ago(e.created)}</td>
              </tr>
            ))}
          </tbody></table>
        </Card>
        <Card title="Rollouts" icon={<Rocket className="h-4 w-4 text-vio" />}>
          <table className="w-full text-[13.5px]"><tbody>
            {(ro?.rollouts ?? []).map((r) => (
              <tr key={r.id} onClick={() => go(`/rollouts/${r.id}`)} className="cursor-pointer border-t border-line hover:bg-user/40">
                <td className="py-2 pr-2 text-mut">#{r.id}</td><td className="pr-2 font-semibold">{r.release_id}</td>
                <td><Badge tone={r.status === "promoted" ? "ok" : r.status === "rolled_back" || r.status === "rejected" || r.status === "error" ? "bad" : r.status === "canary" ? "warn" : "mut"}>{r.status.replace("_", " ")}</Badge></td>
                <td className="text-right text-[12px] text-mut">{ago(r.created)}</td>
              </tr>
            ))}
          </tbody></table>
        </Card>
      </div>
    </div>
  );
}

function Card({ title, icon, children }: { title: string; icon: React.ReactNode; children: React.ReactNode }) {
  return <section className="rise rounded-2xl border border-line bg-card p-4"><div className="mb-2 flex items-center gap-2 text-[14px] font-semibold">{icon}{title}</div>{children}</section>;
}

function VerdictTable({ v }: { v: Verdict }) {
  return (
    <table className="w-full text-[13.5px]">
      <thead><tr className="text-left text-[11.5px] uppercase tracking-wider text-mut"><th className="py-1">metric</th><th>candidate</th><th>baseline (prod)</th><th>rule</th><th></th></tr></thead>
      <tbody>
        {v.rows.map((r) => (
          <tr key={`${r.metric}-${r.kind ?? ""}`} className={clsx("border-t border-line", !r.pass && "bg-bad/10")}>
            <td className="py-1.5 pr-2 font-mono text-[12.5px]">{r.metric}{r.kind && <span className="ml-1 text-[10.5px] text-mut">{r.kind === "hard" ? "hard" : "vs prod"}</span>}</td>
            <td className={clsx("pr-2 font-semibold", r.pass ? "text-fg" : "text-bad")}>{fmt(r.candidate)}</td>
            <td className="pr-2 text-soft">{fmt(r.baseline)}</td><td className="pr-2 text-[12.5px] text-mut">{r.rule}</td>
            <td>{r.pass ? <Check className="h-4 w-4 text-ok" /> : <X className="h-4 w-4 text-bad" />}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function EvalView({ id, go }: { id: string; go: (p: string) => void }) {
  const e = usePoll<{ id: number; kind: string; release_id: string; title: string; status: string; progress: string | null; verdict: Verdict | null; error: string | null;
    release: Record<string, unknown>; result: { cases: CaseRes[] } | null; baseline?: { release_id: string; result: { cases: CaseRes[] } } }>(`/api/evals/${id}`, 2500);
  const [only, setOnly] = useState(true);
  if (!e) return <div className="p-6 text-mut"><Spinner /> loading…</div>;
  const base = new Map((e.baseline?.result?.cases ?? []).map((c) => [`${c.id}#${c.rep}`, c]));
  const cases = (e.result?.cases ?? []).filter((c) => !only || Object.values(c.checks).some((x) => !x) || (c.judge && c.judge.faithful < 4));
  return (
    <div className="mx-auto max-w-[1320px] space-y-4 px-5 py-5">
      <div className="flex flex-wrap items-center gap-3">
        <button onClick={() => go("/")} className="rounded-lg border border-line p-1.5 text-mut hover:text-fg"><ArrowLeft className="h-4 w-4" /></button>
        <h1 className="m-0 text-[20px] font-semibold">Eval #{e.id} · {e.release_id}</h1>
        {e.status !== "done" ? <Badge tone="acc"><Spinner className="h-3 w-3" /> {e.progress || e.status}</Badge> : e.verdict ? (e.verdict.pass ? <Badge tone="ok">PASS</Badge> : <Badge tone="bad">FAIL · {e.verdict.failed.join(", ")}</Badge>) : <Badge>baseline</Badge>}
        <span className="text-[13px] text-mut">{e.title}</span>
      </div>
      {e.error && <div className="rounded-xl border border-bad/50 bg-bad/10 p-3 text-bad">{e.error}</div>}
      <div className="grid gap-4 lg:grid-cols-[1fr_420px]">
        <Card title={`Candidate ${e.release_id} vs production ${e.baseline?.release_id ?? ""}`} icon={<ShieldCheck className="h-4 w-4 text-acc" />}>{e.verdict ? <VerdictTable v={e.verdict} /> : <div className="text-mut">metrics appear when the run finishes</div>}</Card>
        <Card title="Release under test" icon={<FlaskConical className="h-4 w-4 text-warn" />}>
          <div className="space-y-0.5 text-[13px]">{["model", "reasoning", "temperature", "max_rounds", "hedge_after_s"].map((k) => <div key={k}><span className="inline-block w-[110px] text-mut">{k}</span><Code>{String(e.release?.[k] ?? "—")}</Code></div>)}</div>
          <pre className="mt-2 max-h-[220px] overflow-auto whitespace-pre-wrap rounded-lg bg-ink p-2 text-[11.5px] text-codefg">{String(e.release?.system_prompt ?? "")}</pre>
        </Card>
      </div>
      <Card title={`Cases ${only ? "with a failed check or a low faithfulness score" : "(all runs)"}`} icon={<Check className="h-4 w-4 text-ok" />}>
        <label className="mb-2 flex items-center gap-2 text-[12.5px] text-mut"><input type="checkbox" checked={only} onChange={(x) => setOnly(x.target.checked)} /> only problems</label>
        {cases.length === 0 && <div className="text-mut">none: every check passed in every run</div>}
        <div className="space-y-2">
          {cases.map((c) => {
            const b = base.get(`${c.id}#${c.rep}`);
            return (
              <div key={`${c.id}-${c.rep}`} className="rounded-xl border border-line p-3">
                <div className="flex flex-wrap items-center gap-2 text-[13px]"><Code>{c.id}</Code><Badge tone={c.as === "admin" ? "vio" : "acc"}>{c.as}</Badge><span className="text-soft">“{c.ask}”</span>
                  <span className="ml-auto flex flex-wrap gap-1">{Object.entries(c.checks).map(([k, ok]) => <Badge key={k} tone={ok ? "ok" : "bad"}>{k}</Badge>)}{c.judge && <Badge tone={c.judge.faithful >= 4 ? "ok" : "bad"} title={c.judge.why}>faithful {c.judge.faithful}/5</Badge>}</span></div>
                <div className="mt-2 grid gap-2 md:grid-cols-2">
                  <div className="rounded-lg bg-bad/5 p-2 text-[13px]"><div className="text-[11px] uppercase tracking-wider text-mut">candidate · {c.calls.map((x) => x.tool).join(" → ") || "no tool"}</div>{c.answer || c.error}</div>
                  <div className="rounded-lg bg-ok/5 p-2 text-[13px]"><div className="text-[11px] uppercase tracking-wider text-mut">production · {b ? b.calls.map((x) => x.tool).join(" → ") || "no tool" : "—"}</div>{b ? b.answer || b.error : "—"}</div>
                </div>
                {c.judge?.why && <div className="mt-1 text-[12px] text-mut">judge: {c.judge.why}</div>}
              </div>
            );
          })}
        </div>
      </Card>
    </div>
  );
}

function RolloutView({ id, go }: { id: string; go: (p: string) => void }) {
  const r = usePoll<{ id: number; release_id: string; status: string; eval_id: number | null; events: { at: string; kind: string; text: string; rows?: Row[] }[]; verdict: Verdict | null; markdown: string | null }>(`/api/rollouts/${id}`, 2000);
  if (!r) return <div className="p-6 text-mut"><Spinner /> loading…</div>;
  const tone = (k: string) => (k === "promoted" ? "ok" : k === "rolled_back" || k === "error" ? "bad" : k === "canary" || k === "probe" ? "warn" : "acc");
  return (
    <div className="mx-auto max-w-[1100px] space-y-4 px-5 py-5">
      <div className="flex flex-wrap items-center gap-3">
        <button onClick={() => go("/")} className="rounded-lg border border-line p-1.5 text-mut hover:text-fg"><ArrowLeft className="h-4 w-4" /></button>
        <h1 className="m-0 text-[20px] font-semibold">Rollout #{r.id} · {r.release_id}</h1>
        <Badge tone={tone(r.status) as never}>{r.status.replace("_", " ")}</Badge>
        {r.eval_id && <button onClick={() => go(`/evals/${r.eval_id}`)} className="text-[13px] text-acc">offline eval #{r.eval_id}</button>}
      </div>
      <Card title="Timeline" icon={<Rocket className="h-4 w-4 text-vio" />}>
        {r.events.length === 0 && <div className="text-mut">{r.markdown || "starting…"}</div>}
        <ol className="m-0 list-none space-y-2 p-0">
          {r.events.map((e, i) => (
            <li key={i} className="rise flex gap-3"><span className="w-[70px] shrink-0 text-[12px] text-mut">{new Date(e.at).toLocaleTimeString("en-GB", { timeZone: "Asia/Kolkata" })}</span>
              <Badge tone={tone(e.kind) as never}>{e.kind.replace("_", " ")}</Badge><span className="text-[14px]">{e.text}</span></li>
          ))}
        </ol>
      </Card>
      {r.verdict && <Card title="Canary analysis (same window, both lanes)" icon={<ShieldCheck className="h-4 w-4 text-acc" />}><VerdictTable v={r.verdict} /></Card>}
    </div>
  );
}
