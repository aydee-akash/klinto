"use client";

import Link from "next/link";
import { cn } from "@/lib/utils";

export type View = "map" | "cases" | "insights" | "ads";

const ITEMS: { view: View; label: string }[] = [
  { view: "map", label: "Live map" },
  { view: "cases", label: "Cases" },
  { view: "insights", label: "Insights" },
  { view: "ads", label: "Ads" },
];

/** The dark nav pill. The open view is a white pill inside it. */
export function GlassNav({ view, onView, activeCases }: { view: View; onView: (v: View) => void; activeCases: number }) {
  return (
    <nav aria-label="Views" className="pill-dark flex max-w-full items-center gap-0.5 overflow-x-auto rounded-full p-1">
      {ITEMS.map((it) => (
        <button
          key={it.view}
          type="button"
          aria-current={view === it.view ? "page" : undefined}
          onClick={() => onView(view === it.view && it.view !== "map" ? "map" : it.view)}
          className={cn(
            "h-9 shrink-0 rounded-full px-3.5 text-[14px] transition-colors",
            view === it.view ? "bg-[#F4F4F1] font-medium text-ink" : "text-[#D6D6D2] hover:bg-white/10 hover:text-white",
          )}
        >
          {it.label}
          {it.view === "cases" && activeCases > 0 && (
            <span className="ml-1.5 rounded-full bg-orange px-1.5 py-px text-[11px] font-semibold text-ink">{activeCases}</span>
          )}
        </button>
      ))}
      <Link href="/evals" className="h-9 shrink-0 rounded-full px-3.5 text-[14px] leading-9 text-[#D6D6D2] hover:bg-white/10 hover:text-white">
        Evals
      </Link>
    </nav>
  );
}
