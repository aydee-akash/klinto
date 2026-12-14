"use client";

// Insights, laid out after the analytics dashboard reference.
// Every number comes from this run, except the comparison card, which comes from the latest
// scored eval run and says so.

import { CountUp } from "@/components/count-up";
import Link from "next/link";
import { PlatformTag } from "@/components/platform";
import {
  type EvalResult,
  type Insights,
  multiPlatform,
  type Overview,
  type PlatformContact,
  type PlatformSummary,
  plural,
  POLICY_COLOR,
  POLICY_LABEL,
  type PulseRow,
  rupees,
} from "@/lib/api";
import { useApi } from "@/lib/live";

const inr = (n: number) => `₹${n.toLocaleString("en-IN")}`;
const HEAT = ["var(--heat-0)", "var(--heat-1)", "var(--heat-2)", "var(--heat-3)", "var(--heat-4)", "var(--heat-5)"];
const HEAT_LABELS = ["0", "1", "2", "3–4", "5–7", "8+"];
const bucket = (n: number) => (n <= 0 ? 0 : n === 1 ? 1 : n === 2 ? 2 : n <= 4 ? 3 : n <= 7 ? 4 : 5);

function Spark({ values }: { values: number[] }) {
  if (values.length < 2) return null;
  const max = Math.max(1, ...values);
  const d = values.map((v, i) => `${i ? "L" : "M"}${(i / (values.length - 1)) * 100},${28 - (v / max) * 26}`).join("");
  return (
    <svg viewBox="0 0 100 30" preserveAspectRatio="none" className="h-8 w-24" aria-hidden>
      <path d={d} fill="none" stroke="#161616" strokeWidth={1.5} vectorEffect="non-scaling-stroke" pathLength={1} className="draw" style={{ "--len": 1 } as React.CSSProperties} />
    </svg>
  );
}

function Tile({ label, value, format, note, spark }: { label: string; value: number; format?: (n: number) => string; note?: string; spark?: number[] }) {
  return (
    <div className="rounded-2xl bg-[#F4F4F1] p-4">
      <p className="text-[13px] text-muted-foreground">{label}</p>
      <div className="mt-2 flex items-end justify-between gap-2">
        <p className="text-[34px] font-serif font-light leading-none">
          <CountUp value={value} format={format} />
        </p>
        {spark && <Spark values={spark} />}
      </div>
      {note && <p className="mt-2 text-[12px] text-muted-foreground">{note}</p>}
    </div>
  );
}

/** Alerts → Cases → Cause found → Approved → Recovered, as a ribbon that narrows, like the billing flow. */
function Flow({ flow }: { flow: Insights["flow"] }) {
  const stages = [
    { label: "Alerts", value: flow.alerts },
    { label: "Cases", value: flow.cases },
    { label: "Cause found", value: flow.cause_found },
    { label: "Fix approved", value: flow.approved },
    { label: "Recovered", value: flow.recovered },
  ];
  const max = Math.max(1, ...stages.map((s) => s.value));
  // Square-root widths so 78 alerts and 4 cases both stay visible.
  const h = (v: number) => 8 + (Math.sqrt(v) / Math.sqrt(max)) * 92;
  const W = 500;
  const step = W / (stages.length - 1);
  const top = (i: number) => 60 - h(stages[i].value) / 2;
  const bot = (i: number) => 60 + h(stages[i].value) / 2;
  let d = `M0,${top(0)}`;
  for (let i = 1; i < stages.length; i++) {
    const x0 = (i - 1) * step;
    const x1 = i * step;
    d += ` C${x0 + step / 2},${top(i - 1)} ${x1 - step / 2},${top(i)} ${x1},${top(i)}`;
  }
  d += ` L${W},${bot(stages.length - 1)}`;
  for (let i = stages.length - 1; i > 0; i--) {
    const x0 = (i - 1) * step;
    const x1 = i * step;
    d += ` C${x1 - step / 2},${bot(i)} ${x0 + step / 2},${bot(i - 1)} ${x0},${bot(i - 1)}`;
  }
  d += " Z";
  return (
    <figure>
      <svg viewBox={`0 -4 ${W} 128`} className="h-32 w-full" role="img" aria-label={stages.map((s) => `${s.label} ${s.value}`).join(", ")}>
        <defs>
          <linearGradient id="flow-fill" x1="0" x2="1">
            <stop offset="0" stopColor="#FF6B2C" stopOpacity="0.95" />
            <stop offset="1" stopColor="#A9D8F5" stopOpacity="1" />
          </linearGradient>
          <clipPath id="flow-reveal">
            <rect x="0" y="-4" height="128" width={W} className="flow-reveal" />
          </clipPath>
        </defs>
        <path d={d} fill="url(#flow-fill)" clipPath="url(#flow-reveal)" />
        {stages.map((s, i) => (
          <line key={s.label} x1={i * step} x2={i * step} y1={0} y2={120} stroke="#FFFFFF" strokeWidth={2} />
        ))}
      </svg>
      <figcaption className="mt-2 grid grid-cols-5 text-[12px]">
        {stages.map((s, i) => (
          <span key={s.label} className={i === 0 ? "" : i === stages.length - 1 ? "text-right" : "text-center"}>
            <span className="block font-serif text-[22px] font-light">{s.value}</span>
            <span className="text-muted-foreground">{s.label}</span>
          </span>
        ))}
      </figcaption>
    </figure>
  );
}

/** Stores by hour of day, a dot per cell, shaded by how many product-hours were out (one hue). */
function HeatGrid({ heat }: { heat: Insights["heat"] }) {
  const byArea = new Map<string, number[]>();
  for (const r of heat) {
    const row = byArea.get(r.area) ?? Array(24).fill(0);
    row[r.hour] = r.hours_out;
    byArea.set(r.area, row);
  }
  const rows = [...byArea.entries()].sort((a, b) => b[1].reduce((x, y) => x + y, 0) - a[1].reduce((x, y) => x + y, 0)).slice(0, 12);
  return (
    <figure>
      <div className="overflow-x-auto">
        <table className="border-separate border-spacing-[3px] text-[11px]">
          <caption className="sr-only">Product-hours out of stock by store and hour of day</caption>
          <thead>
            <tr>
              <th className="sr-only">Store</th>
              {Array.from({ length: 24 }, (_, h) => (
                <th key={h} scope="col" className="w-3 font-normal text-muted-foreground">
                  {h % 6 === 0 ? h : <span className="sr-only">{h}</span>}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map(([area, hours]) => (
              <tr key={area}>
                <th scope="row" className="whitespace-nowrap pr-2 text-left font-normal text-ink">
                  {area}
                </th>
                {hours.map((v, h) => (
                  <td key={h} className="p-0">
                    <span
                      title={`${area}, ${String(h).padStart(2, "0")}:00: ${v} product-hours out`}
                      className="fade-up block size-3 rounded-full"
                      style={{ background: HEAT[bucket(v)], animationDelay: `${h * 30}ms` }}
                    />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <figcaption className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-muted-foreground">
        Product-hours out:
        {HEAT_LABELS.map((l, i) => (
          <span key={l} className="inline-flex items-center gap-1">
            <span aria-hidden className="size-2.5 rounded-full" style={{ background: HEAT[i] }} />
            {l}
          </span>
        ))}
      </figcaption>
    </figure>
  );
}

function DailyBars({ daily }: { daily: Insights["daily"] }) {
  const max = Math.max(1, ...daily.map((d) => d.hours_out));
  return (
    <figure>
      <div className="flex h-36 items-end gap-2" role="img" aria-label={daily.map((d) => `${d.day}: ${d.hours_out} product-hours out`).join(", ")}>
        {daily.map((d, i) => (
          <div key={d.day} className="flex h-full flex-1 flex-col justify-end text-center">
            <span className="mb-1 text-[12px]">{d.hours_out}</span>
            <span
              className="block rounded-t-[4px] bg-blue fade-up"
              style={{ height: `${Math.max(1.5, (d.hours_out / max) * 100)}%`, animationDelay: `${i * 60}ms` }}
            />
            <span className="mt-1.5 text-[11px] text-muted-foreground">
              {new Date(`${d.day}T00:00:00+05:30`).toLocaleDateString("en-IN", { weekday: "short", timeZone: "Asia/Kolkata" })}
            </span>
          </div>
        ))}
      </div>
      <figcaption className="mt-2 text-[12px] text-muted-foreground">Product-hours out of stock per day, all stores</figcaption>
    </figure>
  );
}

/** Two platforms side by side: how often each ran out, the cases, and how each account manager answered. */
function PlatformsCard({ rows, contacts }: { rows: PlatformSummary[]; contacts: PlatformContact[] }) {
  const maxHours = Math.max(1, ...rows.map((r) => r.hours_out));
  const am = (r: PlatformSummary) => contacts.find((c) => c.platform === r.code && c.counterpart === "platform_am");
  const support = (r: PlatformSummary) => contacts.find((c) => c.platform === r.code && c.counterpart === "support");
  const anySupport = rows.some((r) => (support(r)?.requests ?? 0) > 0);
  const noEmails = <span className="text-muted-foreground">No emails yet</span>;
  const replyTime = (c?: PlatformContact) =>
    !c || c.requests === 0 ? noEmails : c.median_reply_hours == null ? <span className="text-muted-foreground">No reply yet</span> : `${plural(c.median_reply_hours, "hour")}`;
  const agreed = (c?: PlatformContact) =>
    !c || c.requests === 0 ? noEmails : (
      <>
        {c.agreed} of {plural(c.requests, "request")}
        {c.needs_more > 0 && <span className="block text-[12px] text-muted-foreground">{c.needs_more} asked for more</span>}
        {c.declined > 0 && <span className="block text-[12px] text-muted-foreground">{c.declined} declined</span>}
      </>
    );

  const sections: { title: string; rows: [string, (r: PlatformSummary) => React.ReactNode][] }[] = [
    {
      title: "Stockouts and cases",
      rows: [
        ["Stores that ran out", (r) => `${r.stores_hit} of ${r.stores}`],
        [
          "Product-hours out of stock",
          (r) => (
            <>
              {r.hours_out.toLocaleString("en-IN")}
              <span aria-hidden className="mt-1.5 block h-1.5 rounded-full bg-[#E4E4E1]">
                <span className="block h-full rounded-full bg-blue" style={{ width: `${Math.max(2, (r.hours_out / maxHours) * 100)}%` }} />
              </span>
            </>
          ),
        ],
        ["Cases", (r) => (r.cases === 0 ? <span className="text-muted-foreground">None</span> : `${r.cases}, ${r.recovered} recovered`)],
        ["Cases the platform caused", (r) => r.platform_responsible_cases],
      ],
    },
    {
      title: anySupport ? "Their account managers and support desks" : "Their account managers",
      rows: [
        ["Account manager", (r) => r.am_name ?? <span className="text-muted-foreground">Not named</span>],
        ["Typical reply time", (r) => replyTime(am(r))],
        ["Agreed", (r) => agreed(am(r))],
        ...(anySupport
          ? ([
              ["Support desk reply time", (r) => replyTime(support(r))],
              ["Support desk agreed", (r) => agreed(support(r))],
            ] as [string, (r: PlatformSummary) => React.ReactNode][])
          : []),
      ],
    },
  ];

  return (
    <section aria-labelledby="platforms-h" className="rounded-xl border border-hairline p-4">
      <h3 id="platforms-h" className="text-[15px] font-semibold">
        {rows.map((r) => r.name).join(" and ")}, side by side
      </h3>
      <p className="mt-1 text-[13px] text-muted-foreground">
        This run so far. Reply time is the median from Klinto&apos;s email to the answer.
      </p>
      <div className="mt-1 grid gap-x-8 lg:grid-cols-2">
        {sections.map((sec) => (
          <table key={sec.title} className="mt-3 w-full table-fixed text-[13px]">
            <caption className="pb-1 text-left text-[12px] text-muted-foreground">{sec.title}</caption>
            <colgroup>
              <col className="w-[40%]" />
              {rows.map((r) => (
                <col key={r.code} />
              ))}
            </colgroup>
            <thead className="text-left">
              <tr className="border-b border-hairline">
                <td />
                {rows.map((r) => (
                  <th key={r.code} scope="col" className="py-2 pr-3 font-semibold">
                    <PlatformTag platform={r.code} name={r.name} />
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-hairline">
              {sec.rows.map(([label, cell]) => (
                <tr key={label} className="align-top">
                  <th scope="row" className="py-2 pr-3 text-left font-normal text-muted-foreground">
                    {label}
                  </th>
                  {rows.map((r) => (
                    <td key={r.code} className="py-2 pr-3">
                      {cell(r)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        ))}
      </div>
    </section>
  );
}

export function InsightsView({ runId, overview, pulse }: { runId: number; overview: Overview; pulse: PulseRow[] }) {
  const { data, error } = useApi<Insights>(`/api/runs/${runId}/insights`);
  if (error) return <p role="alert">{error}</p>;
  if (!data) return <p className="text-muted-foreground">Loading insights…</p>;
  const hoursOut = data.daily.reduce((a, d) => a + d.hours_out, 0);
  const multi = multiPlatform(overview.run);

  return (
    <div className="space-y-5">
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Tile label="Product-hours out of stock" value={hoursOut} spark={pulse.filter((r) => r.stores_out != null).map((r) => r.stores_out ?? 0)} note="Line: stores out, last 36 hours" />
        <Tile label="Sales lost, estimated" value={overview.lost_revenue_est} format={inr} note="Forecast units not sold, at MRP less 5%" />
        <Tile label="Ad money spent while out" value={overview.ad_spend_while_out} format={inr} note="Ads still running on empty shelves" />
        <Tile label="Cases opened" value={data.flow.cases} note={`${data.flow.recovered} recovered`} />
      </div>

      {multi && (data.by_platform?.length ?? 0) > 1 && (
        <PlatformsCard rows={data.by_platform!} contacts={data.contacts_by_platform ?? []} />
      )}

      <div className="grid gap-5 lg:grid-cols-2">
        <section aria-labelledby="flow-h" className="rounded-xl border border-hairline p-4">
          <h3 id="flow-h" className="text-[15px] font-semibold">
            Stockout flow
          </h3>
          <div className="mt-3">
            <Flow flow={data.flow} />
          </div>
        </section>
        <section aria-labelledby="daily-h" className="rounded-xl border border-hairline p-4">
          <h3 id="daily-h" className="mb-3 text-[15px] font-semibold">
            Day by day
          </h3>
          <DailyBars daily={data.daily} />
        </section>
      </div>

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
        <section aria-labelledby="heat-h" className="rounded-xl border border-hairline p-4">
          <h3 id="heat-h" className="text-[15px] font-semibold">
            When stores run out
          </h3>
          <p className="mb-3 mt-1 text-[13px] text-muted-foreground">
            {multi
              ? "The 12 areas with the most hours out, both apps together, by hour of day."
              : "The 12 stores with the most hours out, by hour of day."}
          </p>
          <HeatGrid heat={data.heat} />
        </section>
        <div className="space-y-5">
          <VersusCard />
          <section aria-labelledby="cause-h" className="rounded-xl border border-hairline p-4">
            <h3 id="cause-h" className="text-[15px] font-semibold">
              Causes that keep coming back
            </h3>
            <table className="mt-3 w-full text-[13px]">
              <thead className="text-left text-muted-foreground">
                <tr className="border-b border-hairline">
                  <th className="py-2 pr-2 font-medium">Cause</th>
                  <th className="py-2 pr-2 text-right font-medium">Cases</th>
                  <th className="py-2 pr-2 text-right font-medium">How sure</th>
                  <th className="py-2 text-right font-medium">Recovered</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-hairline">
                {data.causes.length === 0 ? (
                  <tr>
                    <td colSpan={4} className="py-3 text-muted-foreground">
                      Fills in as the Investigator names causes.
                    </td>
                  </tr>
                ) : (
                  data.causes.map((c) => (
                    <tr key={`${c.cause}-${c.variant}`}>
                      <td className="py-2 pr-2">{c.label}</td>
                      <td className="py-2 pr-2 text-right">{c.cases}</td>
                      <td className="py-2 pr-2 text-right">{Math.round(c.confidence * 100)}%</td>
                      <td className="py-2 text-right">{c.recovered}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </section>
        </div>
      </div>
    </div>
  );
}

/** Klinto against alert only and doing nothing, from the latest scored eval run (not this run). */
function VersusCard() {
  const { data } = useApi<EvalResult[]>("/api/evals");
  const r = (data ?? []).find((x) => x.outcomes && x.policies.length > 1);
  const o = r?.outcomes;
  const policies = r ? r.policies.filter((p) => o?.[p]) : [];
  const max = Math.max(1, ...policies.map((p) => o![p]!.lost_revenue));
  return (
    <section aria-labelledby="vs-h" className="rounded-xl border border-hairline p-4">
      <h3 id="vs-h" className="text-[15px] font-semibold">
        Sales lost with Klinto, against alert only and doing nothing
      </h3>
      {!r ? (
        <p className="mt-2 max-w-prose text-[14px] text-muted-foreground">
          Appears after the first eval run. Numbers here only ever come from real scored runs.
        </p>
      ) : (
        <>
          <p className="mt-1 text-[13px] text-muted-foreground">
            Across the {r.summary?.scenarios ?? ""} eval scenarios, same customers for each.{" "}
            <Link href="/evals" className="underline underline-offset-4">
              See the evals
            </Link>
          </p>
          <ul className="mt-3 space-y-2 text-[13px]">
            {policies.map((p) => (
              <li key={p} className="grid grid-cols-[84px_minmax(0,1fr)] items-center gap-2">
                <span>{POLICY_LABEL[p]}</span>
                <span className="flex items-center gap-2">
                  <span
                    aria-hidden
                    className="h-4 rounded-r-[4px]"
                    style={{ width: `${(o![p]!.lost_revenue / max) * 70}%`, background: POLICY_COLOR[p] }}
                  />
                  {rupees(o![p]!.lost_revenue)}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
