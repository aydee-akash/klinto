"use client";

import { AnimatedList } from "@/components/animated-list";
import { PixelIcon } from "@/components/pixel-icon";
import { AGENTS, ASK_COLOR, type AgentId, agent, describe } from "@/lib/agents";
import { type Activity, type AgentCount, type CaseRow, plural, shortDate, time } from "@/lib/api";

function Dots() {
  return (
    <span className="typing-dots" aria-hidden>
      <span>.</span>
      <span>.</span>
    </span>
  );
}

/** The agents' identity colours were picked for the dark board, so each icon keeps a small ink tile. */
function Tile({ children, size = 22 }: { children: React.ReactNode; size?: number }) {
  return (
    <span className="grid shrink-0 place-items-center rounded-[6px] bg-ink" style={{ width: size, height: size }}>
      {children}
    </span>
  );
}

const times = (n: number) => (n === 1 ? "once" : n === 2 ? "twice" : `${n.toLocaleString("en-IN")} times`);

/** One or two plain sentences on what an agent has done in this run, from the counts and the cases. */
function summary(id: AgentId, counts: AgentCount[], cases: CaseRow[]): string {
  const n = (actor: string, action: string, test: (c: AgentCount) => boolean = () => true) =>
    counts.filter((c) => c.actor === actor && c.action === action && test(c)).reduce((t, c) => t + c.n, 0);
  switch (id) {
    case "monitor": {
      const alerts = n("monitor", "alert_raised");
      if (!alerts) return "No stockouts or risks spotted yet.";
      const reopened = n("monitor", "case_reopened");
      const recovered = n("monitor", "case_recovered");
      return (
        `Raised ${plural(alerts, "alert")} and grouped them into ${plural(n("monitor", "case_opened"), "case")}` +
        `${reopened ? `, reopening cases ${times(reopened)}` : ""}. ` +
        (recovered ? `Saw stock come back ${times(recovered)}.` : "Nothing has recovered yet.")
      );
    }
    case "investigator": {
      const found = n("investigator", "cause_found");
      if (!found) return "No case to investigate yet.";
      const byCause = new Map<string, number>();
      for (const c of cases) if (c.cause) byCause.set(c.cause.label, (byCause.get(c.cause.label) ?? 0) + 1);
      const list = [...byCause].sort((x, y) => y[1] - x[1]).map(([label, k]) => `${label} (${plural(k, "case")})`);
      return `Named a cause ${times(found)}.${list.length ? ` ${list.join(", ")}.` : ""}`;
    }
    case "resolver": {
      const proposed = n("resolver", "action_proposed");
      if (!proposed) return "No fixes planned yet.";
      const done = n("resolver", "action_executed");
      const dropped = n("resolver", "action_superseded");
      const waiting = cases.reduce((t, c) => t + (c.awaiting_approval ?? 0), 0);
      return (
        `Proposed ${plural(proposed, "fix", "fixes")}: carried out ${done}, dropped ${dropped} once stock came back.` +
        (waiting ? ` ${waiting} ${waiting === 1 ? "waits" : "wait"} for your approval.` : "")
      );
    }
    case "communicator": {
      const sent = n("communicator", "tool_call", (c) => c.tool === "send_email");
      return sent
        ? `Sent ${plural(sent, "email")} to the platform and logistics partners.`
        : "No emails sent yet. Emails that speak for the brand wait for your approval first.";
    }
    case "ads": {
      const paused = n("ads", "tool_call", (c) => c.tool === "set_ads" && c.active === false);
      const resumed = n("ads", "tool_call", (c) => c.tool === "set_ads" && c.active === true);
      if (!paused && !resumed) return "No ads changed yet.";
      return `Paused ads on empty shelves ${times(paused)} and turned them back on ${times(resumed)} when stock returned.`;
    }
  }
}

/** What each agent is doing now and what it has done in this run: the Agents drawer. */
export function AgentList({
  lines,
  counts,
  cases,
  running,
  paused,
  latestTs,
  waitingApproval,
  watching,
  onShowLog,
}: {
  lines: Activity[];
  counts: AgentCount[] | null;
  cases: CaseRow[];
  running: boolean;
  paused: boolean;
  latestTs: string;
  waitingApproval: number;
  /** Stores the Monitor watches (20, or 30 with Minuto). */
  watching?: number;
  onShowLog: (agent: AgentId) => void;
}) {
  const now = new Date(latestTs).getTime();
  const lineFor = (id: string) => {
    const a = AGENTS.find((x) => x.id === id)!;
    if (paused) return { text: "Paused", busy: false };
    if (!running) return { text: "Run finished", busy: false };
    const last = lines.find((l) => l.actor === id);
    if (last && now - new Date(last.sim_ts).getTime() <= 3_600_000) return { text: describe(last), busy: true };
    if (id === "monitor") return { text: watching ? `Watching ${watching} stores` : a.busy, busy: true };
    return { text: a.idle, busy: false };
  };

  return (
    <div className="text-[14px]">
      <p className="text-muted-foreground">What each agent is doing, and what it has done in this run.</p>
      <ul className="mt-4 divide-y divide-hairline">
        {AGENTS.map((a) => {
          const line = lineFor(a.id);
          const last = lines.find((l) => l.actor === a.id);
          return (
            <li key={a.id} data-agent={a.id} className="flex items-start gap-3 py-4 first:pt-0">
              <Tile>
                <PixelIcon kind={a.icon} color={a.color} active={line.busy} size={14} />
              </Tile>
              <div className="min-w-0 flex-1">
                <p className="flex flex-wrap items-baseline justify-between gap-x-3">
                  <span className="font-medium">{a.name}</span>
                  <span className="text-[13px] text-muted-foreground">
                    {line.text}
                    {line.busy && <Dots />}
                  </span>
                </p>
                <p className="mt-1.5">{counts ? summary(a.id, counts, cases) : "Counting…"}</p>
                {last && (
                  <p className="mt-1.5 text-[12px] text-muted-foreground">
                    Last: {describe(last)}, {shortDate(last.sim_ts)} <span className="font-mono">{time(last.sim_ts)}</span>
                  </p>
                )}
                <button
                  type="button"
                  onClick={() => onShowLog(a.id)}
                  className="mt-2 rounded-[8px] border border-hairline px-2.5 py-1 text-[12px] hover:bg-[#F1F1EE]"
                >
                  Show its log
                </button>
              </div>
            </li>
          );
        })}
      </ul>
      {waitingApproval > 0 && (
        <p className="mt-2 flex items-start gap-3 border-t border-hairline pt-4">
          <Tile>
            <PixelIcon kind="ask" color={ASK_COLOR} size={14} />
          </Tile>
          <span>
            <span className="font-medium">
              Asking you
              <Dots />
            </span>
            <span className="block text-muted-foreground">
              {waitingApproval} {waitingApproval === 1 ? "fix needs" : "fixes need"} your approval. Open Cases to decide.
            </span>
          </span>
        </p>
      )}
    </div>
  );
}

/** Every agent action in the run, newest first, each line wrapped in full: the Log drawer. New entries spring in on top. */
export function LogList({
  entries,
  only,
  onOnly,
}: {
  entries: Activity[] | null;
  /** Show one agent's entries only (null: everyone, people included). */
  only: AgentId | null;
  onOnly: (agent: AgentId | null) => void;
}) {
  if (!entries) return <p className="text-[14px] text-muted-foreground">Loading the log…</p>;
  const shown = only ? entries.filter((e) => e.actor === only) : entries;
  const chip = (on: boolean) =>
    `h-8 rounded-[8px] border px-2.5 text-[12px] ${on ? "border-ink bg-ink text-[#F4F4F1]" : "border-hairline hover:bg-[#F1F1EE]"}`;
  return (
    <>
      <div role="group" aria-label="Whose entries" className="mb-4 flex flex-wrap gap-1.5">
        <button type="button" aria-pressed={!only} onClick={() => onOnly(null)} className={chip(!only)}>
          Everyone
        </button>
        {AGENTS.map((a) => (
          <button key={a.id} type="button" aria-pressed={only === a.id} onClick={() => onOnly(a.id)} className={chip(only === a.id)}>
            {a.name}
          </button>
        ))}
      </div>
      {shown.length === 0 ? (
        <p className="text-[14px] text-muted-foreground">{only ? `The ${agent(only).name} has not done anything yet.` : "The agents have not done anything yet."}</p>
      ) : (
        <LogEntries key={only ?? "all"} entries={shown} />
      )}
    </>
  );
}

function LogEntries({ entries }: { entries: Activity[] }) {
  return (
    <AnimatedList
      items={entries}
      getKey={(e) => e.id}
      className="flex flex-col gap-2 text-[13px]"
      itemClassName="grid grid-cols-[auto_minmax(0,1fr)_auto] items-start gap-x-3 rounded-[10px] border border-hairline bg-white p-3"
      data-agent-log
    >
      {(e) => (
        <>
          <span className="grid size-9 place-items-center rounded-[8px] bg-ink">
            <PixelIcon kind={agent(e.actor).icon} color={agent(e.actor).color} active={false} size={14} />
          </span>
          <span className="min-w-0 break-words">
            <span className="block font-medium leading-snug">{describe(e)}</span>
            <span className="mt-0.5 block text-[12px] text-muted-foreground">
              {agent(e.actor).name}, {shortDate(e.sim_ts)}
            </span>
          </span>
          <time dateTime={e.sim_ts} className="font-mono text-[11px] leading-5 text-muted-foreground">
            {time(e.sim_ts)}
          </time>
        </>
      )}
    </AnimatedList>
  );
}
