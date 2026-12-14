"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Mark } from "@/components/mark";
import { SlideButton } from "@/components/slide-button";
import { CAUSE_LABEL, type EvalResult, type Policy, POLICY_COLOR, POLICY_LABEL, rupees } from "@/lib/api";
import { useApi, useLive } from "@/lib/live";
import { cn } from "@/lib/utils";

const pct = (x: number | null | undefined) => (x == null ? "–" : `${Math.round(x * 100)}%`);

function resultName(r: EvalResult) {
  const set = r.set === "full" ? "Full catalogue" : r.set === "ci" ? "CI set" : "Smoke set";
  const who = r.methods.includes("llm") ? (r.model ?? "Claude") : "rule checks";
  return `${set}, ${who}`;
}

export default function EvalsPage() {
  const router = useRouter();
  const { runId } = useLive();
  const { data, error } = useApi<EvalResult[]>("/api/evals");
  const results = (data ?? []).filter((r) => r.summary && r.outcomes);
  const [pick, setPick] = useState<string | null>(null);
  const r = results.find((x) => x.file === pick) ?? results[0];

  return (
    <div className="dots min-h-dvh px-4 pb-20 pt-4 text-ink sm:px-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        {/* The home page's menu, with Evals marked as the page you are on. */}
        <nav aria-label="Site" className="pill-dark glow-rim glow-cool flex items-center gap-1 rounded-full py-1.5 pl-3 pr-1.5">
          <Link href="/" className="mr-2 inline-flex items-center gap-1 rounded-full">
            <Mark size={22} />
            <span className="font-serif text-[20px] leading-none">Klinto</span>
          </Link>
          <Link href="/#agents" className="hidden rounded-full px-3 py-1.5 text-[14px] text-[#D6D6D2] press hover:bg-white/10 hover:text-white active:bg-white/15 sm:block">
            Agents
          </Link>
          <Link href="/#causes" className="hidden rounded-full px-3 py-1.5 text-[14px] text-[#D6D6D2] press hover:bg-white/10 hover:text-white active:bg-white/15 sm:block">
            Causes
          </Link>
          <Link href="/evals" aria-current="page" className="rounded-full bg-white/15 px-3 py-1.5 text-[14px] text-white">
            Evals
          </Link>
        </nav>
        <SlideButton icon={ArrowLeft} tone="quiet" width={220} onClick={() => router.push(runId ? `/live?run=${runId}` : "/")}>
          Back to live map
        </SlideButton>
      </div>

      <header className="mx-auto mt-[8vh] max-w-[1000px] text-center">
        <h1 className="font-serif text-[64px] font-[350] leading-[0.95] tracking-[-0.03em] sm:text-[96px]">Evals</h1>
        <p className="mx-auto mt-5 max-w-[60ch] text-[16px] leading-relaxed text-muted-foreground">
          Every scenario injects a known cause. Klinto, an alert-only baseline and doing nothing each face the same customers, and
          every number below comes from those scored runs.
        </p>
      </header>

      {error && (
        <p role="alert" className="card mx-auto mt-10 max-w-[1000px] rounded-2xl p-4">
          Could not load the eval results: {error}
        </p>
      )}

      {data && !r && (
        <section className="card mx-auto mt-12 max-w-[1000px] rounded-[26px] p-6 sm:p-8">
          <h2 className="font-serif text-[30px] leading-none tracking-tight">No scored runs yet</h2>
          <p className="mt-3 max-w-prose text-[15px] text-muted-foreground">
            Run <code>uv run python -m evals run --set ci</code> and the scores appear here.
          </p>
        </section>
      )}

      {r && (
        <div className="mx-auto mt-10 max-w-[1000px] space-y-5">
          {results.length > 1 && (
            <div role="group" aria-label="Eval result" className="flex flex-wrap justify-center gap-1 rounded-full bg-[#E4E4E1] p-1">
              {results.map((x) => (
                <button
                  key={x.file}
                  type="button"
                  aria-pressed={x.file === r.file}
                  onClick={() => setPick(x.file)}
                  className={cn(
                    "h-9 rounded-full px-4 text-[14px]",
                    x.file === r.file ? "bg-orange font-semibold text-ink" : "text-ink/75 hover:bg-white",
                  )}
                >
                  {resultName(x)}
                </button>
              ))}
            </div>
          )}
          <Cause r={r} />
          <Outcomes r={r} />
          <ByCause r={r} />
          <p className="text-center text-[13px] text-muted-foreground">
            From {r.file}, finished {new Date(r.finished_at).toLocaleString("en-IN")}. Klinto’s fixes were approved{" "}
            {r.approval_delay_hours ?? 1} hour after they were proposed; the alert-only person acted{" "}
            {r.alert_only_delay_hours ?? 24} hours after each alert with a generic urgent shipment and a restock email.
          </p>
        </div>
      )}
    </div>
  );
}

function Cause({ r }: { r: EvalResult }) {
  const s = r.summary!;
  const tiles: [string, string, string][] = [
    ["Cause named first", pct(s.cause_accuracy), "The top cause was one that was injected"],
    ["Right at the first look", pct(s.first_finding_accuracy), "Before any re-investigation"],
    ["Every cause right", pct(s.all_causes_accuracy), "Including stacked causes, nothing extra"],
    ["Who is responsible", pct(s.responsible_accuracy), "Brand, platform, both or nobody"],
    ["Wrong blame", String(s.wrong_blame), "Brand blamed for the platform’s fault, or the reverse"],
  ];
  return (
    <section aria-labelledby="cause-h" className="card rounded-[26px] p-6 sm:p-8">
      <h2 id="cause-h" className="font-serif text-[30px] leading-none tracking-tight">
        Did it find the cause?
      </h2>
      <p className="mt-2 text-[14px] text-muted-foreground">
        {s.scenarios} scenarios, {s.injections} injected causes ({s.detected_injections} detected), {s.scored_cases} cases
        scored against the truth and {s.noise_cases} ordinary stockouts with nothing injected.
      </p>
      <dl className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        {tiles.map(([label, value, what]) => (
          <div key={label} className="flex flex-col-reverse rounded-2xl bg-[#F4F4F1] p-4">
            <dt className="mt-2 text-[13px]">
              <span className="font-semibold">{label}</span>
              <span className="mt-1 block text-[12px] leading-snug text-muted-foreground">{what}</span>
            </dt>
            <dd className="font-serif text-[40px] font-light leading-none">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function Outcomes({ r }: { r: EvalResult }) {
  const o = r.outcomes!;
  const policies = r.policies.filter((p) => o[p]);
  const max = Math.max(1, ...policies.map((p) => o[p]!.lost_revenue));
  const cmp = r.comparison ?? {};
  const vsNothing = cmp.klinto_recovered_vs_do_nothing as { revenue: number } | undefined;
  const vsAlert = cmp.klinto_recovered_vs_alert_only as { revenue: number } | undefined;
  const adSaved = cmp.klinto_ad_saved_vs_alert_only as number | undefined;

  return (
    <section aria-labelledby="out-h" className="card rounded-[26px] p-6 sm:p-8">
      <h2 id="out-h" className="font-serif text-[30px] leading-none tracking-tight">
        What it saved
      </h2>
      {(vsNothing || vsAlert) && (
        <p className="mt-3 max-w-[62ch] text-[16px] leading-relaxed">
          {vsNothing && (
            <>
              Klinto recovered <strong>{rupees(vsNothing.revenue)}</strong> of sales against doing nothing
            </>
          )}
          {vsAlert && (
            <>
              {vsNothing ? " and " : "Klinto recovered "}
              <strong>{rupees(vsAlert.revenue)}</strong> against alert only
            </>
          )}
          {adSaved != null && (
            <>
              , and spent <strong>{rupees(adSaved)}</strong> less on ads for empty shelves
            </>
          )}
          .
        </p>
      )}

      <h3 className="mt-6 text-[15px] font-semibold">Sales lost on the affected products</h3>
      <ul className="mt-3 flex flex-wrap gap-4 text-[13px]" aria-label="Legend">
        {policies.map((p) => (
          <li key={p} className="flex items-center gap-1.5">
            <span aria-hidden className="size-2.5 rounded-sm" style={{ background: POLICY_COLOR[p] }} />
            {POLICY_LABEL[p]}
          </li>
        ))}
      </ul>
      <div className="mt-3 space-y-2" aria-hidden>
        {policies.map((p) => (
          <div key={p} className="grid grid-cols-[92px_minmax(0,1fr)] items-center gap-3 text-[13px]">
            <span>{POLICY_LABEL[p]}</span>
            <span className="flex items-center gap-2">
              <span
                className="h-5 rounded-r-[4px]"
                style={{ width: `${(o[p]!.lost_revenue / max) * 82}%`, background: POLICY_COLOR[p] }}
                title={`${POLICY_LABEL[p]}: ${rupees(o[p]!.lost_revenue)} lost`}
              />
              <span>{rupees(o[p]!.lost_revenue)}</span>
            </span>
          </div>
        ))}
      </div>

      <div className="mt-6 overflow-x-auto" tabIndex={0} role="region" aria-label="Outcomes per policy">
      <table className="w-full min-w-[560px] text-[14px]">
        <caption className="sr-only">Outcomes per policy</caption>
        <thead className="text-left text-[13px] text-muted-foreground">
          <tr className="border-b border-hairline">
            <th className="py-2 pr-3 font-medium">Who responded</th>
            <th className="py-2 pr-3 text-right font-medium">Sales lost</th>
            <th className="py-2 pr-3 text-right font-medium">Units lost</th>
            <th className="py-2 pr-3 text-right font-medium">Ads on empty shelves</th>
            <th className="py-2 pr-3 text-right font-medium">Hours to recover</th>
            <th className="py-2 text-right font-medium">Wrong actions</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-hairline">
          {policies.map((p) => {
            const t = o[p]!;
            return (
              <tr key={p}>
                <th scope="row" className="py-2 pr-3 text-left font-medium">
                  <span aria-hidden className="mr-2 inline-block size-2.5 rounded-sm" style={{ background: POLICY_COLOR[p] }} />
                  {POLICY_LABEL[p]}
                </th>
                <td className="py-2 pr-3 text-right">{rupees(t.lost_revenue)}</td>
                <td className="py-2 pr-3 text-right">{t.lost_units.toLocaleString("en-IN")}</td>
                <td className="py-2 pr-3 text-right">{rupees(t.ad_spend_while_out)}</td>
                <td className="py-2 pr-3 text-right">{t.median_hours_to_recover ?? "–"}</td>
                <td className="py-2 text-right">{p === "do_nothing" ? "–" : t.wrong_actions}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      </div>
      <p className="mt-2 text-[12px] text-muted-foreground">
        Hours to recover is the median per scenario, from the case opening to every store back in stock. A wrong action is one
        that does not fit the injected cause, such as emailing the platform when the brand was at fault.
      </p>
    </section>
  );
}

function ByCause({ r }: { r: EvalResult }) {
  const s = r.summary!;
  const lost = r.lost_revenue_by_cause ?? {};
  const policies = r.policies;
  return (
    <section aria-labelledby="bycause-h" className="card rounded-[26px] p-6 sm:p-8">
      <h2 id="bycause-h" className="font-serif text-[30px] leading-none tracking-tight">
        Cause by cause
      </h2>
      <div className="mt-4 overflow-x-auto" tabIndex={0}>
        <table className="w-full min-w-[560px] text-[14px]">
          <thead className="text-left text-[13px] text-muted-foreground">
            <tr className="border-b border-hairline">
              <th className="py-2 pr-3 font-medium">Injected cause</th>
              <th className="py-2 pr-3 text-right font-medium">Cases</th>
              <th className="py-2 pr-3 text-right font-medium">Named first</th>
              <th className="py-2 pr-3 text-right font-medium">Found at all</th>
              <th className="py-2 text-right font-medium">Right variant</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-hairline">
            {Object.entries(s.by_cause).map(([cause, b]) => (
              <tr key={cause}>
                <th scope="row" className="py-2 pr-3 text-left font-medium">
                  {CAUSE_LABEL[cause] ?? cause}
                </th>
                <td className="py-2 pr-3 text-right">{b.cases}</td>
                <td className="py-2 pr-3 text-right">{pct(b.primary_accuracy)}</td>
                <td className="py-2 pr-3 text-right">{pct(b.found)}</td>
                <td className="py-2 text-right">{pct(b.variant_accuracy)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {Object.keys(lost).length > 0 && policies.length > 1 && (
        <>
          <h3 className="mt-6 text-[15px] font-semibold">Sales lost, by the scenario’s injected causes</h3>
          <div className="mt-2 overflow-x-auto" tabIndex={0}>
            <table className="w-full min-w-[560px] text-[14px]">
              <thead className="text-left text-[13px] text-muted-foreground">
                <tr className="border-b border-hairline">
                  <th className="py-2 pr-3 font-medium">Scenario causes</th>
                  {policies.map((p) => (
                    <th key={p} className="py-2 pr-3 text-right font-medium">
                      {POLICY_LABEL[p]}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-hairline">
                {Object.entries(lost).map(([key, v]) => (
                  <tr key={key}>
                    <th scope="row" className="py-2 pr-3 text-left font-medium">
                      {key
                        .split("+")
                        .map((c) => CAUSE_LABEL[c] ?? (c === "none" ? "Nothing injected" : c))
                        .join(" plus ")}
                    </th>
                    {policies.map((p: Policy) => (
                      <td key={p} className="py-2 pr-3 text-right">
                        {v[p] == null ? "–" : rupees(v[p]!)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
