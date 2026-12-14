"use client";

import {
  ArrowRight,
  Check,
  ChevronDown,
  ChevronRight,
  CircleCheck,
  CircleDashed,
  CircleSlash,
  Clock,
  Gauge,
  Hand,
  Mail,
  MailOpen,
  Megaphone,
  Search,
  Store,
  Timer,
  Wrench,
  X,
} from "lucide-react";
import { motion, useReducedMotion } from "motion/react";
import { forwardRef, useState } from "react";
import { AskBox } from "@/components/ask-box";
import { CaseProgress } from "@/components/case-progress";
import { CountUp } from "@/components/count-up";
import { HourChart } from "@/components/hour-chart";
import { PixelIcon } from "@/components/pixel-icon";
import { PlatformShape } from "@/components/platform";
import { SlideButton } from "@/components/slide-button";
import { STATUS, StatusMark } from "@/components/status";
import { agent } from "@/lib/agents";
import {
  type Action,
  ALERT_LABEL,
  CASE_STATUS_LABEL,
  type CaseDetail,
  dayTime,
  type Message,
  PLATFORM_NAME,
  plural,
  RESPONSIBLE_LABEL,
  type RunPlatforms,
  type Status,
  rupees,
  time,
} from "@/lib/api";
import { useApi } from "@/lib/live";

const ACTION_LABEL: Record<string, string> = {
  case_opened: "Opened the case",
  case_reopened: "Reopened the case",
  case_recovered: "Marked it recovered",
  investigation_started: "Started reading the evidence",
  cause_found: "Named the cause",
  action_proposed: "Proposed an action",
  action_executed: "Carried out an action",
  action_failed: "An action failed",
  action_approved: "Approved the fix",
  action_rejected: "Rejected the fix",
  action_superseded: "Dropped a proposal that was no longer needed",
  tool_call: "Called a tool",
};

const TABLE_LABEL: Record<string, string> = {
  alerts: "alert",
  store_hourly: "store hour",
  warehouse_hourly: "hub stock",
  platform_transfers: "transfer",
  purchase_orders: "PO",
  po_events: "PO event",
  shipments: "shipment",
  qc_inspections: "QC check",
  batches: "batch",
  reorder_levels: "reorder level",
  listings: "listing",
  external_events: "event",
  forecasts: "forecast",
};

const COUNTERPART: Record<Message["counterpart"], string> = {
  platform_am: "SwiftCart",
  logistics: "FleetLine Logistics",
  support: "SwiftCart support",
};

/** Who a message went to, by name, on runs with two platforms ("Arjun at Minuto"). */
function contactName(m: Message, fallback: string, plat: RunPlatforms | null): string {
  if (m.counterpart === "logistics") return COUNTERPART.logistics;
  const code = m.platform ?? fallback;
  const p = plat?.platforms.find((x) => x.code === code);
  const platformName = p?.name ?? PLATFORM_NAME[code as keyof typeof PLATFORM_NAME] ?? code;
  if (m.counterpart === "support") return p?.support_name ?? `${platformName} support`;
  return p?.am_name ? `${p.am_name} at ${platformName}` : platformName;
}

const OUTCOME: Record<NonNullable<Message["outcome"]>, string> = {
  agreed: "Agreed",
  needs_more: "Asked for more",
  declined: "Declined",
};

const ACTION_STATUS: Record<Action["status"], { label: string; Icon: typeof Check }> = {
  proposed: { label: "Waiting for approval", Icon: Clock },
  approved: { label: "Approved, runs next hour", Icon: CircleDashed },
  executed: { label: "Done", Icon: CircleCheck },
  rejected: { label: "Rejected", Icon: CircleSlash },
  failed: { label: "Failed", Icon: X },
  superseded: { label: "No longer needed", Icon: CircleSlash },
};

/** One case, sliding in from the right over the map. */
type Decide = (id: number, approve: boolean) => void;

export const CaseDrawer = forwardRef<HTMLElement, { id: number; onClose: () => void; onApprove?: Decide; multi?: boolean }>(
  function CaseDrawer({ id, onClose, onApprove, multi = false }, ref) {
    const { data: c, error } = useApi<CaseDetail>(`/api/cases/${id}`);

    return (
      <aside
        ref={ref}
        aria-labelledby="case-title"
        className="card slide-in-right fixed inset-x-2 bottom-2 top-2 z-40 flex flex-col overflow-hidden rounded-2xl sm:inset-x-auto sm:right-3 sm:top-3 sm:bottom-3 sm:w-[560px] xl:top-[76px]"
      >
        <div className="flex items-center justify-between gap-3 border-b border-hairline px-5 py-3">
          <p className="text-[13px] text-muted-foreground">Case {id}</p>
          <SlideButton icon={ArrowRight} tone="quiet" width={150} onClick={onClose}>
            Close
          </SlideButton>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-8 pt-4">
          {error && <p role="alert">{error}</p>}
          {!c && !error && <p className="text-muted-foreground">Loading the case…</p>}
          {c && <Body c={c} onApprove={onApprove} multi={multi} />}
        </div>
      </aside>
    );
  },
);

function Body({ c, onApprove, multi }: { c: CaseDetail; onApprove?: Decide; multi: boolean }) {
  // Two platforms: name the platform, its hub and its people. One platform: exactly as before.
  const { data: plat } = useApi<RunPlatforms>(multi ? `/api/runs/${c.run_id}/platforms` : null);
  const nameOf = (code: string | null | undefined) =>
    plat?.platforms.find((p) => p.code === code)?.name ?? PLATFORM_NAME[code as keyof typeof PLATFORM_NAME] ?? c.platform_name;
  const responsible = (() => {
    if (!c.cause) return "";
    if (!multi) return RESPONSIBLE_LABEL[c.cause.responsible];
    const who = nameOf(c.cause.responsible_platform ?? c.platform);
    if (c.cause.responsible === "platform") return who;
    if (c.cause.responsible === "shared") return `Brand and ${who}`;
    return RESPONSIBLE_LABEL[c.cause.responsible];
  })();
  const storesOut = c.stores.filter((s) => s.status !== "fine").length;
  const areaById = new Map(c.stores.map((s) => [s.id, s.area]));
  const logLine = (e: CaseDetail["audit"][number]) => {
    if (e.action !== "alert_raised") return ACTION_LABEL[e.action] ?? e.action.replaceAll("_", " ");
    const area = areaById.get(Number(e.details.store_id)) ?? "a store";
    const kind = ALERT_LABEL[e.details.kind as keyof typeof ALERT_LABEL]?.toLowerCase() ?? "alert";
    return `Flagged ${area}: ${kind}`;
  };

  const pct = c.cause ? Math.round(c.cause.confidence * 100) : null;
  const hoursOut = c.timeline.filter((t) => t.stores_out > 0).length;
  let i = 0; // reveal order

  return (
    <>
      <Reveal i={i++}>
        <div className="flex flex-wrap items-center gap-2">
          <StatusChip status={c.status} />
          {multi && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-hairline px-2.5 py-1 text-[12px]">
              <PlatformShape platform={c.platform} />
              {c.platform_name}
              {c.hub_code && <span className="font-mono text-muted-foreground">{c.hub_code}</span>}
            </span>
          )}
        </div>
        <h2 id="case-title" className="mt-3 font-serif text-[38px] leading-[1.02] tracking-tight">
          {c.sku_name}
        </h2>
        <p className="mt-1 text-[14px] text-muted-foreground">
          Opened <span className="font-mono text-[13px]">{dayTime(c.opened_at)}</span>
          {c.recovered_at && (
            <>
              , recovered <span className="font-mono text-[13px]">{dayTime(c.recovered_at)}</span>
            </>
          )}
        </p>
        {c.cause && (
          <div className="mt-3 flex flex-wrap items-center gap-2 text-[13px]">
            <span className="rounded-full bg-orange px-2.5 py-1 font-semibold text-ink">{c.cause.label}</span>
            {c.cause.also.map((x) => (
              <span key={x} className="rounded-full bg-sky px-2.5 py-1 text-ink">
                plus {x}
              </span>
            ))}
            <span className="rounded-full border border-hairline px-2.5 py-1">Responsible: {responsible}</span>
          </div>
        )}
      </Reveal>

      <Reveal i={i++}>
        <OutBars c={c} storesOut={storesOut} />
      </Reveal>

      <Reveal i={i++}>
        <ul className="mt-3 grid grid-cols-2 gap-3">
          <Stat icon={Store} label={`of ${plural(c.stores.length, "store")} out now`} value={storesOut} />
          <Stat
            icon={Gauge}
            label={pct == null ? "Cause not named yet" : "sure of the cause"}
            value={pct}
            format={(n) => `${n}%`}
          />
          <Stat icon={Megaphone} label="ad money spent while out" value={c.ad_spend_while_out} format={rupees} />
          <Stat icon={Timer} label="hours with a store out" value={hoursOut} />
        </ul>
      </Reveal>

      <Reveal i={i++}>
        <Approval c={c} onApprove={onApprove} />
      </Reveal>

      <Reveal i={i++}>
        <CaseProgress c={c} />
      </Reveal>

      <Reveal i={i++}>
        <section aria-labelledby="why" className="mt-6">
          <h3 id="why" className="text-[15px] font-semibold">
            Why it happened
          </h3>
          {c.cause ? (
            <>
              <p className="mt-1.5 text-[15px] leading-relaxed">{c.cause.summary}</p>
              <ul className="mt-3 space-y-2">
                {c.cause.causes.map((k) => (
                  <li key={k.cause} className="rounded-xl border border-hairline p-3">
                    <div className="flex items-baseline justify-between gap-3">
                      <span className="font-semibold">{k.label}</span>
                      <span className="text-[13px] text-muted-foreground">{Math.round(k.confidence * 100)}% sure</span>
                    </div>
                    <div aria-hidden className="mt-2 h-1.5 overflow-hidden rounded-full bg-[#E4E4E1]">
                      <div className="grow-x h-full rounded-full bg-orange" style={{ width: `${k.confidence * 100}%` }} />
                    </div>
                    {k.explanation && <p className="mt-2 text-[14px]">{k.explanation}</p>}
                    {k.evidence.length > 0 && (
                      <details className="group mt-2 text-[13px]">
                        <summary className="flex cursor-pointer list-none items-center gap-1 text-muted-foreground [&::-webkit-details-marker]:hidden">
                          <ChevronRight aria-hidden className="size-3.5 transition-transform group-open:rotate-90" />
                          {plural(k.evidence.length, "data row")} behind this
                        </summary>
                        <ol className="mt-2 space-y-1.5">
                          {k.evidence.map((e) => (
                            <li
                              key={`${e.source_table}-${e.source_row_id}`}
                              className="grid grid-cols-[minmax(0,1fr)_auto] gap-3"
                            >
                              <span>{e.claim}</span>
                              <span className="whitespace-nowrap font-mono text-[12px] text-muted-foreground">
                                {TABLE_LABEL[e.source_table] ?? e.source_table} {e.source_row_id}
                              </span>
                            </li>
                          ))}
                        </ol>
                      </details>
                    )}
                  </li>
                ))}
              </ul>
              <p className="mt-2 text-[12px] text-muted-foreground">
                {c.cause.method === "llm" ? `Investigated by ${c.cause.model ?? "Claude"}` : "Investigated by the rule checks"},{" "}
                {dayTime(c.cause.at)}
                {c.findings.length > 1 && `, ${plural(c.findings.length, "look")} so far`}.
              </p>
            </>
          ) : (
            <p className="mt-1.5 flex gap-2.5 text-[14px] text-muted-foreground">
              <span className="mt-1">
                <PixelIcon kind="idle" color="#FF6B2C" size={12} />
              </span>
              The Investigator is reading the evidence. It will name one of six causes, say who is responsible, and link every
              claim to its data row.
            </p>
          )}
        </section>
      </Reveal>

      <Reveal i={i++}>
        <Actions
          actions={c.actions}
          messages={c.messages}
          contact={(m) => (multi ? contactName(m, c.platform, plat) : COUNTERPART[m.counterpart])}
        />
      </Reveal>

      <Reveal i={i++}>
        <StoreTiles stores={c.stores} />
      </Reveal>

      <Reveal i={i++}>
        <Charts c={c} multi={multi} />
      </Reveal>

      <Reveal i={i++}>
        <section aria-labelledby="ask-case" className="mt-6 rounded-2xl bg-paper p-4">
          <h3 id="ask-case" className="text-[15px] font-semibold">
            Ask about this case
          </h3>
          <AskBox runId={c.run_id} caseId={c.id} className="mt-2" />
        </section>
      </Reveal>

      <Reveal i={i++}>
        <details className="group mt-6 rounded-xl border border-hairline">
          <summary className="flex cursor-pointer list-none items-center justify-between gap-3 p-3 text-[14px] font-medium [&::-webkit-details-marker]:hidden">
            <span>
              Alerts and log
              <span className="ml-1.5 font-normal text-muted-foreground">
                {plural(c.alerts.length, "alert")}, {plural(c.audit.length, "step")}
              </span>
            </span>
            <ChevronDown aria-hidden className="size-4 transition-transform group-open:rotate-180" />
          </summary>
          <div className="border-t border-hairline p-3">
            <h3 className="text-[13px] font-semibold">Alerts</h3>
            <ol className="mt-1 divide-y divide-hairline text-[13px]">
              {c.alerts.slice(-30).map((al) => (
                <li key={al.id} className="grid grid-cols-[minmax(0,1fr)_auto] gap-3 py-2">
                  <span>
                    <span className="font-mono text-[12px] text-muted-foreground">{time(al.ts)}</span> {al.area}:{" "}
                    {ALERT_LABEL[al.kind].toLowerCase()}
                    {al.predicted_out_at && ` by ${time(al.predicted_out_at)}`}, {plural(al.stock_units, "unit")} left
                  </span>
                  <span className="font-mono text-[12px] text-muted-foreground">row {al.source_row_id}</span>
                </li>
              ))}
            </ol>
            <h3 className="mt-4 text-[13px] font-semibold">Log</h3>
            <ol className="mt-2 space-y-1.5 text-[12px]">
              {c.audit.slice(-30).map((e) => (
                <li key={e.id} className="flex gap-2">
                  <span className="shrink-0 font-mono text-muted-foreground">{dayTime(e.sim_ts)}</span>
                  <span className="mt-[3px]">
                    <PixelIcon kind={agent(e.actor).icon} color={agent(e.actor).color} active={false} size={10} />
                  </span>
                  <span>
                    {logLine(e)}
                    {e.actor !== "monitor" && agent(e.actor).name === e.actor && ` (${e.actor})`}
                  </span>
                </li>
              ))}
            </ol>
          </div>
        </details>
      </Reveal>
    </>
  );
}

/** Each block rises in a beat after the one above it when the case opens; still under reduced motion. */
function Reveal({ i, children }: { i: number; children: React.ReactNode }) {
  const reduced = useReducedMotion();
  return (
    <motion.div
      initial={reduced ? false : { opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{
        type: "spring",
        stiffness: 380,
        damping: 34,
        delay: Math.min(i, 8) * 0.045,
      }}
    >
      {children}
    </motion.div>
  );
}

const CHIP: Record<CaseDetail["status"], { Icon: typeof Check; tone: string }> = {
  open: { Icon: CircleDashed, tone: "bg-white border border-hairline" },
  investigating: { Icon: Search, tone: "bg-white border border-hairline" },
  awaiting_approval: { Icon: Hand, tone: "bg-orange" },
  resolving: { Icon: Wrench, tone: "bg-sky" },
  recovered: { Icon: CircleCheck, tone: "bg-white border border-hairline" },
  closed: { Icon: CircleCheck, tone: "bg-white border border-hairline" },
};

function StatusChip({ status }: { status: CaseDetail["status"] }) {
  const { Icon, tone } = CHIP[status];
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[12px] font-medium text-ink ${tone}`}>
      <Icon aria-hidden className="size-3.5" />
      {CASE_STATUS_LABEL[status]}
    </span>
  );
}

/** The headline: sales lost so far, beside stores out hour by hour as small bars. */
function OutBars({ c, storesOut }: { c: CaseDetail; storesOut: number }) {
  const hours = c.timeline.slice(-96); // the whole case on a normal run, so it agrees with the chart below
  const peak = Math.max(1, ...hours.map((h) => h.stores_out));
  const worst = hours.reduce((m, h) => Math.max(m, h.stores_out), 0);
  return (
    <section aria-labelledby="lost-h" className="mt-5 rounded-2xl border border-hairline bg-white p-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 id="lost-h" className="text-[13px] text-muted-foreground">
            Sales lost so far, estimated
          </h3>
          <p className="mt-1 font-serif text-[40px] leading-none">
            <CountUp value={c.lost_revenue_est} start={0} format={rupees} />
          </p>
          <p className="mt-1.5 text-[13px] text-muted-foreground">{plural(c.lost_units_est, "unit")} not sold</p>
        </div>
        <p className="text-right text-[13px]">
          {storesOut > 0 ? <StatusMark status="out" label={`${storesOut} out`} /> : <StatusMark status="fine" label="All back" />}
        </p>
      </div>
      {hours.length > 1 && (
        <figure className="mt-4">
          <div aria-hidden className="flex h-16 items-end gap-[2px]">
            {hours.map((h, k) => (
              <div
                key={h.ts}
                title={`${time(h.ts)}: ${plural(h.stores_out, "store")} out`}
                className="grow-y min-w-0 flex-1 rounded-t-[3px] bg-out"
                style={{
                  height: h.stores_out ? `${Math.max(8, (h.stores_out / peak) * 100)}%` : "2px",
                  opacity: h.stores_out ? 1 : 0.25,
                  animationDelay: `${k * 14}ms`,
                }}
              />
            ))}
          </div>
          <figcaption className="mt-1.5 flex justify-between font-mono text-[11px] text-muted-foreground">
            <span>{time(hours[0].ts)}</span>
            <span className="font-sans">Stores out each hour, at most {worst}</span>
            <span>{time(hours[hours.length - 1].ts)}</span>
          </figcaption>
        </figure>
      )}
    </section>
  );
}

function Stat({
  icon: Icon,
  label,
  value,
  format,
}: {
  icon: typeof Check;
  label: string;
  value: number | null;
  format?: (n: number) => string;
}) {
  return (
    <li className="flex items-start gap-3 rounded-2xl border border-hairline bg-white p-3">
      <span className="grid size-9 shrink-0 place-items-center rounded-[10px] bg-paper">
        <Icon aria-hidden className="size-4" />
      </span>
      <div className="flex min-w-0 flex-col-reverse">
        <span className="mt-1 text-[12px] leading-snug text-muted-foreground">{label}</span>
        <span className="font-serif text-[26px] leading-none">
          {value == null ? "–" : <CountUp value={value} start={0} format={format} />}
        </span>
      </div>
    </li>
  );
}

const ORDER: Record<Status, number> = {
  out: 0,
  failing: 1,
  at_risk: 2,
  fine: 3,
};

/** Stores as small tiles, trouble first; the fine ones fold away. */
function StoreTiles({ stores }: { stores: CaseDetail["stores"] }) {
  const [all, setAll] = useState(false);
  const sorted = [...stores].sort((x, y) => ORDER[x.status] - ORDER[y.status] || x.area.localeCompare(y.area));
  const trouble = sorted.filter((s) => s.status !== "fine");
  const fine = sorted.length - trouble.length;
  const shown = all || trouble.length === 0 ? sorted : trouble;
  return (
    <section aria-labelledby="stores" className="mt-6">
      <h3 id="stores" className="text-[15px] font-semibold">
        Stores in this case
      </h3>
      <ul className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
        {shown.map((s) => {
          const st = STATUS[s.status];
          return (
            <li key={s.id} className="rounded-xl border border-hairline bg-white px-3 py-2">
              <p className="truncate text-[13px] font-medium">{s.area}</p>
              <p className="mt-0.5 flex items-center justify-between gap-2 text-[12px]">
                <span className="inline-flex items-center gap-1">
                  <st.Icon aria-hidden className={`size-3.5 ${st.text}`} strokeWidth={2.25} />
                  {st.label}
                </span>
                <span className="font-mono text-muted-foreground">{s.stock_units ?? "–"}</span>
              </p>
            </li>
          );
        })}
      </ul>
      {fine > 0 && trouble.length > 0 && (
        <button
          type="button"
          onClick={() => setAll((v) => !v)}
          aria-expanded={all}
          className="mt-2 h-9 rounded-[8px] px-2 text-[13px] text-muted-foreground underline-offset-4 hover:underline"
        >
          {all ? "Show only stores in trouble" : `Show ${plural(fine, "store")} that are fine`}
        </button>
      )}
      <p className="sr-only">The number on each tile is units on the shelf.</p>
    </section>
  );
}

const CHARTS = [
  { key: "stores_out", label: "Stores out" },
  { key: "store_stock", label: "Shelf units" },
  { key: "units_sold", label: "Sold" },
  { key: "hub_stock", label: "Hub" },
] as const;

/** One hourly chart at a time, picked from a small row of buttons. */
function Charts({ c, multi }: { c: CaseDetail; multi: boolean }) {
  const [pick, setPick] = useState<(typeof CHARTS)[number]["key"]>("stores_out");
  const title = {
    stores_out: "Stores out of stock",
    store_stock: "Units on store shelves, whole city",
    units_sold: "Units sold per hour",
    hub_stock: multi ? `Units at the ${c.platform_name} hub` : "Units at the mother hub",
  }[pick];
  return (
    <section aria-labelledby="charts" className="mt-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id="charts" className="text-[15px] font-semibold">
          Hour by hour
        </h3>
        <div role="group" aria-label="Chart to show" className="flex gap-1 rounded-[10px] bg-paper p-1">
          {CHARTS.map((ch) => (
            <button
              key={ch.key}
              type="button"
              aria-pressed={pick === ch.key}
              onClick={() => setPick(ch.key)}
              className="h-8 rounded-[8px] px-2.5 text-[12px] aria-pressed:bg-white aria-pressed:font-medium aria-pressed:shadow-[0_0_0_1px_var(--hairline)]"
            >
              {ch.label}
            </button>
          ))}
        </div>
      </div>
      <div className="mt-2">
        <HourChart
          key={pick}
          title={title}
          data={c.timeline}
          dataKey={pick}
          kind={pick === "stores_out" ? "area" : pick === "units_sold" ? "bar" : "line"}
          color={pick === "stores_out" ? "#DF4A22" : pick === "units_sold" ? "#2F86D6" : "#161616"}
          markFrom={pick === "units_sold" ? undefined : c.opened_at}
        />
      </div>
    </section>
  );
}

/** The fix waiting for a person: what will happen, the emails that will go out, and the buttons. */
function Approval({ c, onApprove }: { c: CaseDetail; onApprove?: Decide }) {
  const waiting = c.actions.filter((a) => a.status === "proposed" && a.tier === "needs_approval");
  if (waiting.length === 0) return null;
  return (
    <section aria-labelledby="approve-h" className="mt-4 rounded-2xl bg-[#FFF1E8] p-4">
      <h3 id="approve-h" className="text-[15px] font-semibold">
        Needs your approval
      </h3>
      <p className="mt-0.5 text-[13px] text-muted-foreground">
        These cost money or speak for the brand, so they wait for one click.
      </p>
      <ul className="mt-3 space-y-2">
        {waiting.map((a) => (
          <li key={a.id} className="rounded-xl bg-white p-3">
            <p className="text-[14px] font-medium">{a.title}</p>
            {a.params.subject && (
              <details className="mt-1.5 text-[13px]">
                <summary className="cursor-pointer text-muted-foreground">Read the email: {a.params.subject}</summary>
                <p className="mt-2 whitespace-pre-line rounded-lg bg-paper p-3">{a.params.body}</p>
                <p className="mt-1 text-[12px] text-muted-foreground">
                  {plural(a.evidence_count, "data row")} attached
                  {typeof a.params.model === "string" && a.params.model ? `, written by ${a.params.model}` : ""}.
                </p>
              </details>
            )}
          </li>
        ))}
      </ul>
      {onApprove && <ApproverField />}
      {onApprove && (
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <SlideButton icon={Check} width={200} onClick={() => onApprove(c.id, true)} data-approve>
            Approve fix
          </SlideButton>
          <button
            type="button"
            onClick={() => onApprove(c.id, false)}
            className="h-10 rounded-full px-4 text-[14px] underline-offset-4 hover:underline"
          >
            Reject
          </button>
        </div>
      )}
    </section>
  );
}

/** The name that goes in the approval log (sign-in comes later). Kept in this browser. */
function ApproverField() {
  const [name, setName] = useState(() => (typeof window === "undefined" ? "" : (localStorage.getItem("klinto-approver") ?? "")));
  return (
    <label className="mt-3 flex items-center gap-2 text-[13px]">
      <span className="text-muted-foreground">Approving as</span>
      <input
        value={name}
        onChange={(e) => {
          setName(e.target.value);
          if (e.target.value.trim()) localStorage.setItem("klinto-approver", e.target.value.trim());
          else localStorage.removeItem("klinto-approver");
        }}
        placeholder="Your name"
        autoComplete="name"
        className="h-8 w-44 rounded-full border border-hairline bg-white px-3 text-[13px] text-ink"
      />
    </label>
  );
}

/** What the agents did on this case, with the emails threaded under the action that sent them. */
function Actions({ actions, messages, contact }: { actions: Action[]; messages: Message[]; contact: (m: Message) => string }) {
  const [showAds, setShowAds] = useState(false);
  const shown = actions.filter((a) => !(a.status === "proposed" && a.tier === "needs_approval"));
  const ads = shown.filter((a) => a.kind === "pause_ads" || a.kind === "resume_ads");
  const rest = shown.filter((a) => a.kind !== "pause_ads" && a.kind !== "resume_ads");
  return (
    <section aria-labelledby="did" className="mt-6">
      <h3 id="did" className="text-[15px] font-semibold">
        What Klinto did
      </h3>
      {shown.length === 0 ? (
        <p className="mt-1.5 text-[14px] text-muted-foreground">Nothing yet. Actions appear here as the agents act.</p>
      ) : (
        <ol className="mt-2 space-y-2">
          {rest.map((a) => {
            const st = ACTION_STATUS[a.status];
            const thread = messages.filter((m) => m.action_id === a.id);
            return (
              <li key={a.id} className="rounded-xl border border-hairline p-3 text-[14px]">
                <div className="flex items-start gap-2.5">
                  <st.Icon aria-hidden className="mt-0.5 size-4 shrink-0" />
                  <div className="min-w-0 flex-1">
                    <p className="font-medium">{a.title}</p>
                    <p className="text-[12px] text-muted-foreground">
                      {st.label}
                      {a.tier === "auto" ? ", ran on its own" : a.approved_by ? `, approved by ${a.approved_by}` : ""}
                      {a.executed_at ? `, ${dayTime(a.executed_at)}` : `, proposed ${dayTime(a.sim_ts)}`}
                    </p>
                  </div>
                </div>
                {thread.length > 0 && (
                  <ol className="mt-2 space-y-1.5 border-l-2 border-hairline pl-3">
                    {thread.map((m) => (
                      <li key={m.id} className="text-[13px]">
                        <details>
                          <summary className="cursor-pointer">
                            {m.direction === "out" ? (
                              <Mail aria-hidden className="mr-1.5 inline size-3.5" />
                            ) : (
                              <MailOpen aria-hidden className="mr-1.5 inline size-3.5" />
                            )}
                            {m.direction === "out" ? `To ${contact(m)}` : `${contact(m)} replied`}
                            {m.outcome && `: ${OUTCOME[m.outcome]}`}
                            <span className="text-muted-foreground">, {time(m.sim_ts)}</span>
                          </summary>
                          <p className="mt-1.5 font-medium">{m.subject}</p>
                          <p className="mt-1 whitespace-pre-line rounded-lg bg-paper p-3">{m.body}</p>
                        </details>
                      </li>
                    ))}
                  </ol>
                )}
              </li>
            );
          })}
          {ads.length > 0 && (
            <li className="rounded-xl border border-hairline p-3 text-[14px]">
              <button type="button" onClick={() => setShowAds((v) => !v)} aria-expanded={showAds} className="text-left">
                <span className="font-medium">Ads paused and resumed {plural(ads.length, "time")}</span>
                <span className="block text-[12px] text-muted-foreground">
                  The Ads controller stops spend where the product cannot be bought. {showAds ? "Hide" : "Show"} each step.
                </span>
              </button>
              {showAds && (
                <ol className="mt-2 space-y-1 text-[13px]">
                  {ads.map((a) => (
                    <li key={a.id}>
                      {dayTime(a.sim_ts)}: {a.title.toLowerCase()} ({(a.params.stores as string[] | undefined)?.join(", ")})
                    </li>
                  ))}
                </ol>
              )}
            </li>
          )}
        </ol>
      )}
    </section>
  );
}
