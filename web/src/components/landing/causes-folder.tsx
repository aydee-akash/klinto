"use client";

// The six causes, after the Melius "Agencies" folder: a white folder card with tabs stacked behind
// it, small evidence cards floating around it, and an orange segmented bar to switch cause.
// The words come from the spec. Each evidence card names a kind of data row and shows one real
// claim of that kind, as the Investigator wrote it in a scored eval run (klinto_eval, 8 Dec 2026).

import { Megaphone, Search, Send, Wrench } from "lucide-react";
import { useState } from "react";
import { CAUSE_CASES } from "@/components/landing/cause-cases";
import { CaseSnapshot } from "@/components/landing/case-snapshot";
import { useReveal } from "@/hooks/use-reveal";
import { cn } from "@/lib/utils";

type Cause = {
  id: string;
  tab: string;
  title: string;
  who: string;
  tells: string;
  fix: string;
  evidence: [string, string, string][];
};

const CAUSES: Cause[] = [
  {
    id: "short",
    tab: "Shipped too little",
    title: "The brand shipped too little",
    who: "Brand",
    tells: "The platform's warehouse is empty too, and the last shipment arrived short.",
    fix: "Draft an urgent shipment, or move stock from a slower city.",
    evidence: [
      ["Shipment", "Units sent against units ordered", "PO-00007 · 144 of 936 units sent"],
      ["Platform warehouse", "Stock on hand, hour by hour", "Mother hub · 5 units · Fri 14:00"],
      ["Brand warehouse", "What could ship today", "PO-00022 · no stock at brand DC"],
    ],
  },
  {
    id: "po",
    tab: "PO problem",
    title: "A purchase order went wrong",
    who: "Brand",
    tells: "A PO was raised but never filled, or the warehouse delivery slot was missed.",
    fix: "Chase the PO, rebook the slot, and alert the logistics partner.",
    evidence: [
      ["Purchase order", "Raised, confirmed, still open", "PO-00031 · 600 units · unconfirmed"],
      ["Delivery slot", "Booked time against arrival", "PO-00014 · missed Fri 14:00 slot"],
      ["Logistics partner", "Who was carrying it", "Emailed re PO-00014, PO-00029"],
    ],
  },
  {
    id: "platform",
    tab: "Platform not moving stock",
    title: "The platform isn't moving stock to stores",
    who: "Platform",
    tells: "The warehouse has stock but the dark stores don't. Each store's reorder level is set too low.",
    fix: "Email the platform account manager with the evidence, asking to raise the reorder level.",
    evidence: [
      ["Reorder level", "Per store, against real demand", "JP Nagar · 12, cut from 30"],
      ["Platform warehouse", "Stock sitting unused", "Mother hub · 657 units · Thu 22:00"],
      ["Transfers", "Refills that never left", "Indiranagar asked 58 · sent 0"],
    ],
  },
  {
    id: "spike",
    tab: "Demand spike",
    title: "Demand jumped past the forecast",
    who: "Neither",
    tells: "Sales ran far above forecast: an ad push, a festival, rain or a cricket match.",
    fix: "Raise the next order and update the forecast for that area.",
    evidence: [
      ["Hourly sales", "Against the forecast band", "Koramangala · 17 sold vs 3.0 fcst"],
      ["Ad spend", "Campaigns live in that area", "37 campaigns paused in the final"],
      ["Event", "What was happening in the city", "IND vs AUS final · Fri 19:00–00:00"],
    ],
  },
  {
    id: "listing",
    tab: "Listing problem",
    title: "The listing broke",
    who: "Platform",
    tells: "The product was delisted, not serviceable in the area, or shows stock that isn't there.",
    fix: "Raise a platform ticket with the data attached.",
    evidence: [
      ["Listing", "Live, delisted or hidden", "Koramangala · delisted Wed 10:00"],
      ["Serviceability", "Which pin codes can order", "Bellandur · unserviceable Wed 10:00"],
      ["Stock count", "Shown against sold", "Jayanagar · shows 33 · 2 cancelled"],
    ],
  },
  {
    id: "rejected",
    tab: "Rejected at warehouse",
    title: "The batch was turned away",
    who: "Brand",
    tells: "It failed the quality check: short shelf life or damaged packaging.",
    fix: "Flag the batch to the brand warehouse and arrange a replacement.",
    evidence: [
      ["Quality check", "Pass or fail, with the reason", "1,520 of 1,520 rejected · shelf life"],
      ["Batch", "Made on, best before", "TF261106-12-0028 · 29% life left"],
      ["Replacement", "Stock that can go instead", "Urgent shipment · 771 units"],
    ],
  },
];

const ALWAYS = "Pause ads on that product in the stores that ran out, and resume them when stock is back.";

// What the agent does, in order: tell the cause, run its fix, and (every time) stop the ads.
const STEPS = [
  { label: "How the agent tells", Icon: Search, tone: "bg-paper" },
  { label: "The fix", Icon: Wrench, tone: "bg-[#FFF1E8]" },
  { label: "Always", Icon: Megaphone, tone: "bg-paper" },
];

// Where the three floating cards sit around the folder, and how they tilt.
// Fixed pixel offsets from the folder's top, so the cards stay put when a tab makes the folder taller.
const FLOAT = [
  "left-[-25%] top-[80px] [--tilt:-5deg] [--dur:7s]",
  "right-[-25%] top-[-40px] [--tilt:4deg] [--dur:6s]",
  "right-[-23%] top-[380px] [--tilt:-3deg] [--dur:8s]",
];

export function CausesFolder() {
  const [i, setI] = useState(3);
  const c = CAUSES[i];
  const ref = useReveal<HTMLDivElement>();

  return (
    <section id="causes" aria-labelledby="causes-h" className="dots px-4 py-20 sm:px-6 sm:py-28">
      <div className="mx-auto max-w-[1100px]">
        <h2
          id="causes-h"
          className="mx-auto max-w-[20ch] text-center font-serif text-[40px] leading-[1.02] tracking-[-0.02em] sm:text-[60px]"
        >
          Six reasons a shelf goes empty
        </h2>
        <p className="mx-auto mt-4 max-w-[54ch] text-center text-[16px] leading-relaxed text-muted-foreground">
          Every case is filed under one of them, or two at once, with the evidence linked. The cause decides who fixes it.
        </p>

        <div className="mt-10 flex justify-center">
          <div role="tablist" aria-label="Causes" className="flex max-w-full gap-1 overflow-x-auto rounded-full bg-[#E4E4E1] p-1">
            {CAUSES.map((x, k) => (
              <button
                key={x.id}
                id={`tab-${x.id}`}
                role="tab"
                type="button"
                aria-selected={k === i}
                aria-controls={`cause-${x.id}`}
                tabIndex={k === i ? 0 : -1}
                onClick={() => setI(k)}
                onKeyDown={(e) => {
                  if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
                  const next = (k + (e.key === "ArrowRight" ? 1 : CAUSES.length - 1)) % CAUSES.length;
                  setI(next);
                  document.getElementById(`tab-${CAUSES[next].id}`)?.focus();
                }}
                className={cn(
                  "press h-10 shrink-0 whitespace-nowrap rounded-full px-4 text-[14px]",
                  k === i ? "bg-orange font-semibold text-ink" : "text-ink/75 hover:bg-white active:bg-[#F4F4F1]",
                )}
              >
                {x.tab}
              </button>
            ))}
          </div>
        </div>
        <div ref={ref} className="reveal relative mx-auto mt-16 max-w-[860px] sm:mt-20">
          {/* The folder's tabs, stacked behind the card. */}
          <div aria-hidden className="absolute -top-7 left-6 h-16 w-[42%] rounded-t-[22px] bg-[#A9D8F5]" />
          <div aria-hidden className="absolute -top-4 left-[30%] h-16 w-[38%] rounded-t-[22px] bg-[#FFB08A]" />
          <div aria-hidden className="absolute -top-2 right-6 h-16 w-[30%] rounded-t-[22px] bg-[#E4E4E1]" />

          <div
            role="tabpanel"
            id={`cause-${c.id}`}
            aria-labelledby={`tab-${c.id}`}
            className="card relative min-h-[340px] rounded-[26px] p-6 sm:p-10"
          >
            <div key={c.id} className="fade-up grid gap-8 sm:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)]">
              <div>
                <p className="text-[13px] text-muted-foreground">
                  Usually down to: {c.who === "Neither" ? "nobody, it's demand" : `the ${c.who.toLowerCase()}`}
                </p>
                <h3 className="mt-2 font-serif text-[34px] leading-[1.04] tracking-tight sm:text-[44px]">{c.title}</h3>
                {CAUSE_CASES[c.id] && (
                  <div className="mt-6">
                    <CaseSnapshot c={CAUSE_CASES[c.id]} />
                  </div>
                )}
              </div>
              <div>
                <ol className="space-y-2.5 text-[15px] leading-relaxed">
                  {STEPS.map(({ label, Icon, tone }, k) => (
                    <li key={label} className={cn("flex gap-3 rounded-[18px] p-4", tone)}>
                      <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-[10px] bg-white">
                        <Icon className="size-4" strokeWidth={2} />
                      </span>
                      <div className="min-w-0">
                        <p className="font-semibold">{label}</p>
                        <p className="mt-0.5 text-ink/75">{[c.tells, c.fix, ALWAYS][k]}</p>
                      </div>
                    </li>
                  ))}
                </ol>
                {/* What the agent actually sent in the case on the left (from the same scored run). */}
                {CAUSE_CASES[c.id]?.fix && (
                  <div className="mt-2.5 flex gap-3 rounded-[18px] border border-dashed border-[#7DB9DE] bg-[#EEF7FD] p-4 text-[15px] leading-relaxed">
                    <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-[10px] bg-white">
                      <Send className="size-4" strokeWidth={2} />
                    </span>
                    <div className="min-w-0">
                      <p className="font-semibold">In this case</p>
                      <p className="mt-0.5 text-ink/75">{CAUSE_CASES[c.id].fix}</p>
                      <p className="mt-2 inline-flex rounded-full bg-white px-2.5 py-0.5 text-[12px] text-ink ring-1 ring-[#7DB9DE]">
                        {CAUSE_CASES[c.id].fixTier === "needs_approval"
                          ? `Waited for one click, approved ${CAUSE_CASES[c.id].fixWait ?? 0} h later`
                          : "Low risk, so it ran on its own"}
                      </p>
                    </div>
                  </div>
                )}
              </div>
            </div>
          </div>

          {/* Evidence cards floating around the folder (wide screens only; listed as chips otherwise). */}
          {c.evidence.map(([tag, text, sample], k) => (
            <div key={`${c.id}-${tag}`} aria-hidden className={cn("bob absolute hidden w-[190px] xl:block", FLOAT[k])}>
              <div className="fade-up card rounded-2xl p-3" style={{ animationDelay: `${k * 90}ms` }}>
                <span className="inline-block rounded-full bg-sky px-2 py-0.5 text-[11px] font-semibold text-ink">{tag}</span>
                <p className="mt-2 text-[13px] leading-snug text-ink">{text}</p>
                <p className="mt-2.5 border-t border-[#EDEDEA] pt-2 font-mono text-[10.5px] leading-snug text-ink/75">{sample}</p>
              </div>
            </div>
          ))}
          <ul className="mt-4 flex flex-wrap gap-2 xl:hidden">
            {c.evidence.map(([tag, text]) => (
              <li key={tag} className="rounded-full bg-sky px-3 py-1 text-[12px] text-ink">
                <span className="font-semibold">{tag}</span>: {text}
              </li>
            ))}
          </ul>
        </div>
      </div>
    </section>
  );
}
