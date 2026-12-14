"use client";

// Cases as a board, after the "smooth kanban" reference. Cards glide to their new column when the
// agent moves a case on (FLIP). The one drag that does something is approving: a card in "Needs
// approval" dropped on "Fix in progress". Any other drag springs back.

import { CircleCheck, CircleDashed, Hand, Search, Wrench } from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";
import { PlatformTag } from "@/components/platform";
import { prefersReducedMotion } from "@/hooks/use-reduced-motion";
import { type CaseRow, type CaseStatus, dayTime, plural, time } from "@/lib/api";
import { cn } from "@/lib/utils";

const COLUMNS: { key: CaseStatus[]; label: string; Icon: typeof CircleCheck; empty: string }[] = [
  { key: ["open"], label: "Open", Icon: CircleDashed, empty: "No new cases." },
  { key: ["investigating"], label: "Investigating", Icon: Search, empty: "The Investigator works out the cause here." },
  { key: ["awaiting_approval"], label: "Needs approval", Icon: Hand, empty: "Fixes that cost money or speak for the brand wait here for you." },
  { key: ["resolving"], label: "Fix in progress", Icon: Wrench, empty: "Approved fixes run here." },
  { key: ["recovered", "closed"], label: "Recovered", Icon: CircleCheck, empty: "Nothing has recovered yet." },
];

const WHO: Record<CaseStatus, string> = {
  open: "MO",
  investigating: "IN",
  awaiting_approval: "You",
  resolving: "RE",
  recovered: "MO",
  closed: "MO",
};

function cover(c: CaseRow) {
  // Soft covers in the page's colours: light blue once recovered, orange while out, apricot when at risk.
  if (c.status === "recovered" || c.status === "closed")
    return "radial-gradient(120% 110% at 20% 0%, #F2F9FE 0%, #CBE7F9 45%, #A9D8F5 100%)";
  if (c.stores_out_now > 0) return "radial-gradient(120% 110% at 20% 0%, #FFD2B8 0%, #FF8A52 50%, #FF6B2C 100%)";
  return "radial-gradient(120% 110% at 20% 0%, #FFF1E6 0%, #FFD2B8 55%, #FFB08A 100%)";
}

function chip(c: CaseRow) {
  if (c.status === "recovered" || c.status === "closed") return c.recovered_at ? `Back in stock ${time(c.recovered_at)}` : "Back in stock";
  if (c.stores_out_now > 0) return `Out in ${plural(c.stores_out_now, "store")}`;
  if (c.next_predicted_out) return `Out by ${time(c.next_predicted_out)}`;
  return "At risk";
}

type Drag = { id: number; x0: number; y0: number; dx: number; dy: number; moved: boolean };

export function CaseBoard({
  cases,
  onOpen,
  onApprove,
  showPlatform = false,
}: {
  cases: CaseRow[];
  onOpen: (id: number) => void;
  onApprove?: (id: number, yes?: boolean) => void;
  /** Runs with two platforms: tag each card with its platform. */
  showPlatform?: boolean;
}) {
  const [drag, setDrag] = useState<Drag | null>(null);
  const [overApprove, setOverApprove] = useState(false);
  const cards = useRef(new Map<number, HTMLElement>());
  const rects = useRef(new Map<number, DOMRect>());
  const approveCol = useRef<HTMLElement | null>(null);

  // FLIP: when a case changes column, slide its card from where it was to where it is now.
  useLayoutEffect(() => {
    const reduce = prefersReducedMotion();
    for (const [id, el] of cards.current) {
      const now = el.getBoundingClientRect();
      const before = rects.current.get(id);
      if (before && !reduce && (before.left !== now.left || before.top !== now.top)) {
        el.animate(
          [{ transform: `translate(${before.left - now.left}px, ${before.top - now.top}px)` }, { transform: "translate(0,0)" }],
          { duration: 520, easing: "cubic-bezier(0.2, 0.8, 0.2, 1)" },
        );
      }
      rects.current.set(id, now);
    }
  }, [cases]);

  const inApprove = (x: number, y: number) => {
    const r = approveCol.current?.getBoundingClientRect();
    return !!r && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
  };

  function onPointerDown(e: React.PointerEvent, c: CaseRow) {
    if (e.button !== 0) return;
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    setDrag({ id: c.id, x0: e.clientX, y0: e.clientY, dx: 0, dy: 0, moved: false });
  }
  function onPointerMove(e: React.PointerEvent, c: CaseRow) {
    if (!drag || drag.id !== c.id) return;
    const dx = e.clientX - drag.x0;
    const dy = e.clientY - drag.y0;
    const moved = drag.moved || Math.hypot(dx, dy) > 6;
    setDrag({ ...drag, dx, dy, moved });
    setOverApprove(moved && c.status === "awaiting_approval" && inApprove(e.clientX, e.clientY));
  }
  function onPointerUp(e: React.PointerEvent, c: CaseRow) {
    if (!drag || drag.id !== c.id) return;
    const el = cards.current.get(c.id);
    if (!drag.moved) {
      setDrag(null);
      onOpen(c.id);
      return;
    }
    const approve = c.status === "awaiting_approval" && inApprove(e.clientX, e.clientY) && onApprove;
    if (approve) onApprove(c.id);
    else if (el && !prefersReducedMotion()) {
      // Spring back to the slot it came from.
      el.animate(
        [{ transform: `translate(${drag.dx}px, ${drag.dy}px) rotate(3deg) scale(1.03)` }, { transform: "translate(0,0)" }],
        { duration: 420, easing: "cubic-bezier(0.3, 1.45, 0.5, 1)" },
      );
    }
    setDrag(null);
    setOverApprove(false);
  }

  return (
    <div className="grid grid-flow-col auto-cols-[minmax(205px,1fr)] gap-3 overflow-x-auto pb-2">
      {COLUMNS.map((col) => {
        const list = cases.filter((c) => col.key.includes(c.status));
        const isApprove = col.key[0] === "resolving";
        return (
          <section
            key={col.label}
            ref={isApprove ? (el) => void (approveCol.current = el) : undefined}
            aria-labelledby={`col-${col.label}`}
            className={cn(
              "min-h-[280px] rounded-2xl border border-transparent bg-[#F4F4F1] p-2.5 transition-colors",
              isApprove && overApprove && "border-orange bg-orange/10",
            )}
          >
            <h3 id={`col-${col.label}`} className="flex items-center gap-2 px-1 pb-2.5 text-[14px] font-semibold">
              <col.Icon aria-hidden className="size-4 text-muted-foreground" />
              {col.label}
              <span className="font-normal text-muted-foreground">{list.length}</span>
            </h3>
            {list.length === 0 ? (
              <p className="rounded-lg border border-dashed border-hairline p-3 text-[13px] text-muted-foreground">{col.empty}</p>
            ) : (
              <ul className="space-y-2.5">
                {list.map((c) => {
                  const dragging = drag?.id === c.id && drag.moved;
                  return (
                    <li key={c.id}>
                      <button
                        type="button"
                        data-case-card={c.id}
                        ref={(el) => {
                          if (el) cards.current.set(c.id, el);
                          else cards.current.delete(c.id);
                        }}
                        onPointerDown={(e) => onPointerDown(e, c)}
                        onPointerMove={(e) => onPointerMove(e, c)}
                        onPointerUp={(e) => onPointerUp(e, c)}
                        onClick={(e) => e.detail === 0 && onOpen(c.id)} // keyboard: Enter or Space
                        style={dragging ? { transform: `translate(${drag.dx}px, ${drag.dy}px) rotate(3deg) scale(1.03)` } : undefined}
                        className={cn(
                          "block w-full touch-none select-none overflow-hidden rounded-xl border border-hairline bg-white text-left transition-shadow",
                          dragging ? "relative z-30 cursor-grabbing shadow-[0_24px_50px_-12px_rgb(0_0_0/0.35)]" : "cursor-grab hover:border-black/25",
                        )}
                      >
                        <span className="relative block h-16" style={{ background: cover(c) }}>
                          <span className="absolute bottom-2 left-2.5 rounded-full bg-white/90 px-2 py-0.5 text-[12px] text-ink">
                            {chip(c)}
                          </span>
                          {showPlatform && (
                            <PlatformTag
                              platform={c.platform}
                              name={c.platform_name}
                              className="absolute right-2.5 top-2 rounded-full bg-white/90 px-2 py-0.5 text-[12px] text-ink"
                            />
                          )}
                        </span>
                        <span className="block px-3 pb-3 pt-2.5">
                          <span className="block text-[15px] font-medium leading-snug">{c.sku_name}</span>
                          {c.cause && (
                            <span className="mt-1.5 block text-[12px] leading-snug">
                              <span className="font-semibold">{c.cause.label}</span>
                              {c.cause.also.length > 0 && ` plus ${c.cause.also.join(", ").toLowerCase()}`}
                              <span className="text-muted-foreground">, {Math.round(c.cause.confidence * 100)}% sure</span>
                            </span>
                          )}
                          <span className="mt-2 flex items-center justify-between text-[12px] text-muted-foreground">
                            <span>Opened {dayTime(c.opened_at)}</span>
                            <span className="rounded-full border border-hairline px-1.5 py-px text-[11px] text-ink/80">{WHO[c.status]}</span>
                          </span>
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        );
      })}
    </div>
  );
}
