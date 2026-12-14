"use client";

// How a case moves through the agents, drawn as a node canvas on a dark dotted board sitting in the
// orange-to-light-blue band (after the Melius node canvas). Connectors draw in, then work flows along them.

import { useEffect, useRef, useState } from "react";

import { useReveal } from "@/hooks/use-reveal";

type Node = { id: string; title: string; chip: string; line: string; col: number; row: number; art: React.ReactNode };

// The small pictures on each card show one real thing that agent did in the cricket-final eval run
// (run 101, klinto_eval, 8 Dec 2026): an alert row, evidence rows, a shipment, an email, ad pauses.

function SparkArt() {
  return (
    <div aria-hidden>
      <svg viewBox="0 0 120 40" className="h-9 w-full">
        <path d="M0,30 C20,28 30,22 45,24 S70,10 85,14 120,6 120,6" fill="none" stroke="#A9D8F5" strokeWidth="1.5" strokeDasharray="3 3" />
        <path d="M0,32 C20,30 30,26 45,27 S62,30 70,12 85,4 96,2" fill="none" stroke="#FF6B2C" strokeWidth="2" />
        <circle cx="96" cy="2.5" r="3" fill="#FF6B2C" />
      </svg>
      <p className="mt-1.5 font-mono text-[10px] leading-snug text-ink/75">
        Sarjapur Rd · 13 left
        <br />
        Masala out by 14:00
      </p>
    </div>
  );
}
function RowsArt() {
  const rows = ["store_hourly · 17 sold", "forecasts · 3.0 due", "events · IND vs AUS"];
  return (
    <ul className="space-y-1" aria-hidden>
      {rows.map((r) => (
        <li key={r} className="flex items-center gap-1.5 font-mono text-[10px] text-ink/75">
          <span className="size-1.5 shrink-0 rounded-full bg-[#FF6B2C]" />
          <span className="truncate">{r}</span>
        </li>
      ))}
    </ul>
  );
}
function ShelfArt() {
  return (
    <div className="space-y-0.5 font-mono text-[10px] leading-snug text-ink/75" aria-hidden>
      <p>TF-BLR-DC → hub</p>
      <p>268 units · 2 days</p>
      <p className="text-muted-foreground">split by OR-Tools</p>
    </div>
  );
}
function MailArt() {
  return (
    <div className="rounded-md border border-[#E2E2DE] p-2" aria-hidden>
      <p className="font-mono text-[10px] text-muted-foreground">To: SwiftCart AM</p>
      <p className="mt-1 text-[11.5px] leading-snug text-ink">Reorder levels too low for Masala Potato Chips in 16 stores</p>
    </div>
  );
}
function ToggleArt() {
  return (
    <div aria-hidden>
      <div className="flex items-center justify-between">
        <span className="font-mono text-[10px] text-ink/75">HSR · Masala chips</span>
        <span className="relative h-5 w-9 shrink-0 rounded-full bg-[#DADAD6]">
          <span className="absolute left-0.5 top-0.5 size-4 rounded-full bg-white shadow-[0_1px_2px_rgb(0_0_0/0.2)]" />
        </span>
      </div>
      <p className="mt-1 font-mono text-[10px] text-muted-foreground">37 pauses in the final</p>
    </div>
  );
}

// The desktop board is a grid, so every card lines up and every gap is the same:
// a zigzag over five evenly spaced columns, Monitor, Resolver and Communicator on top, the
// Investigator and the Ads controller below between them. Connectors are measured from the cards.
const NODES: Node[] = [
  { id: "monitor", title: "Monitor", chip: "statsforecast", line: "Spots a store running dry, or about to.", col: 1, row: 1, art: <SparkArt /> },
  { id: "investigator", title: "Investigator", chip: "Claude Sonnet 5.5", line: "Names the cause, with every claim tied to a data row.", col: 2, row: 2, art: <RowsArt /> },
  { id: "resolver", title: "Resolver", chip: "OR-Tools", line: "Picks the fix. The optimizer splits the stock.", col: 3, row: 1, art: <ShelfArt /> },
  { id: "communicator", title: "Communicator", chip: "Claude Haiku 5.5", line: "Drafts the email to the platform. You approve it.", col: 5, row: 1, art: <MailArt /> },
  { id: "ads", title: "Ads controller", chip: "Runs on its own", line: "Pauses ads where shelves are empty.", col: 4, row: 2, art: <ToggleArt /> },
];

const LINKS: [string, string][] = [
  ["monitor", "investigator"],
  ["investigator", "resolver"],
  ["resolver", "communicator"],
  ["resolver", "ads"],
];

/** S-curves from the right edge of one card to the left edge of the next, re-measured on resize. */
function useLinks(box: React.RefObject<HTMLDivElement | null>) {
  const [paths, setPaths] = useState<string[]>([]);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const measure = () => {
      const o = el.getBoundingClientRect();
      const rect = (id: string) => el.querySelector(`[data-node="${id}"]`)?.getBoundingClientRect();
      setPaths(
        LINKS.flatMap(([a, b]) => {
          const r1 = rect(a);
          const r2 = rect(b);
          if (!r1 || !r2) return [];
          const x1 = r1.right - o.left;
          const y1 = r1.top + r1.height / 2 - o.top;
          const x2 = r2.left - o.left;
          const y2 = r2.top + r2.height / 2 - o.top;
          const mid = (x1 + x2) / 2;
          return [`M${x1},${y1} C${mid},${y1} ${mid},${y2} ${x2},${y2}`];
        }),
      );
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [box]);
  return paths;
}

export function AgentsBand() {
  const ref = useReveal<HTMLDivElement>();
  const board = useRef<HTMLDivElement>(null);
  const links = useLinks(board);
  return (
    <section id="agents" aria-labelledby="agents-h" className="band px-3 py-16 sm:px-6 sm:py-24">
      <div className="mx-auto max-w-[1180px]">
        <h2 id="agents-h" className="max-w-[18ch] font-serif text-[40px] leading-[1.02] tracking-[-0.02em] text-ink sm:text-[60px]">
          How a case gets worked
        </h2>
        <p className="mt-4 max-w-[52ch] text-[16px] leading-relaxed text-ink/80">
          Each agent only gets the tools it needs. The Monitor cannot send email, and no agent can approve its own action.
        </p>

        <div ref={ref} className="reveal dots-dark mt-10 rounded-[28px] p-4 shadow-[0_10px_24px_-12px_rgb(0_0_0/0.45)] sm:p-8">
          {/* Desktop: a grid of equal cards with curved connectors between them. */}
          <div ref={board} className="relative hidden auto-rows-fr grid-cols-5 gap-x-8 gap-y-12 lg:grid lg:p-4 xl:gap-x-10">
            <svg className="pointer-events-none absolute inset-0 h-full w-full overflow-visible" aria-hidden>
              {links.map((d, i) => (
                <g key={i}>
                  <path d={d} fill="none" stroke="rgb(255 107 44 / 0.35)" strokeWidth="2" pathLength={1} className="draw" style={{ "--len": 1, animationDelay: `${300 + i * 250}ms` } as React.CSSProperties} />
                  <path d={d} fill="none" stroke="#FF6B2C" strokeWidth="2" className="flow" />
                </g>
              ))}
            </svg>
            {NODES.map((n) => (
              <NodeCard key={n.id} node={n} className="relative h-full" style={{ gridColumn: n.col, gridRow: n.row }} />
            ))}
          </div>
          {/* Phones and tablets: the same nodes in a column with a line between them. */}
          <ol className="relative space-y-4 lg:hidden">
            <span aria-hidden className="absolute bottom-6 left-6 top-6 w-px border-l-2 border-dashed border-[#FF6B2C]/60" />
            {NODES.map((n) => (
              <li key={n.id} className="relative">
                <NodeCard node={n} />
              </li>
            ))}
          </ol>
        </div>
      </div>
    </section>
  );
}

function NodeCard({ node, className = "relative", style }: { node: Node; className?: string; style?: React.CSSProperties }) {
  return (
    <div data-node={node.id} className={`flex flex-col rounded-2xl bg-white p-4 text-ink shadow-[0_4px_10px_-4px_rgb(0_0_0/0.55)] ${className}`} style={style}>
      <span className="self-start rounded-full bg-orange px-2.5 py-0.5 text-[11px] font-semibold text-ink">{node.chip}</span>
      <h3 className="mt-2 font-serif text-[24px] leading-none tracking-tight lg:text-[21px] xl:text-[24px]">{node.title}</h3>
      <p className="mt-1.5 text-[13px] leading-snug text-muted-foreground">{node.line}</p>
      <div className="mt-auto pt-3">{node.art}</div>
    </div>
  );
}
