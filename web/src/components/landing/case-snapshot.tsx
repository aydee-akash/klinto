"use client";

// A real case for the chosen cause, as an hour strip: one cell per hour, shaded by how many stores
// had none on the shelf, with the hours the case was open bracketed above and the agents' steps
// pinned below. Every number is a row from a scored eval run (see cause-cases.ts).
//
// The shade is one hue, light to dark (sequential), scaled to the case's worst hour; hours with no
// store out are paper grey. Status colours stay reserved for the map.

import { useState } from "react";
import type { CauseCase } from "@/components/landing/cause-cases";
import { cn } from "@/lib/utils";

const LIGHT = [255, 222, 204];
const DARK = [178, 58, 8];

function shade(v: number | null, peak: number): string {
  if (!v || peak <= 0) return "#ECECE8";
  const t = 0.18 + 0.82 * (v / peak);
  const [r, g, b] = LIGHT.map((l, k) => Math.round(l + (DARK[k] - l) * t));
  return `rgb(${r} ${g} ${b})`;
}

function hoursLabel(h: number): string {
  return h === 0 ? "0 h" : `+${h} h`;
}

export function CaseSnapshot({ c }: { c: CauseCase }) {
  const [hover, setHover] = useState<number | null>(null);
  const n = c.times.length;
  const peak = Math.max(0, ...c.out.map((v) => v ?? 0));
  const [o0, o1] = c.open;
  const back = c.steps[c.steps.length - 1]?.[1] ?? o1 - o0;
  const at = (i: number) => `${((i + 0.5) / n) * 100}%`;

  // Steps within a few hours of each other share one pin, so the badges never overlap.
  const near = Math.max(2, Math.round(n / 12));
  const pins = new Map<number, number[]>();
  let last = -Infinity;
  c.steps.forEach(([, h], k) => {
    const i = Math.min(n - 1, o0 + h);
    if (i - last > near) last = i;
    pins.set(last, [...(pins.get(last) ?? []), k]);
  });
  const stepAt = (i: number) => c.steps.flatMap(([label, h]) => (Math.min(n - 1, o0 + h) === i ? [label] : []));
  // Day names at midnight, kept clear of the two end labels.
  const days = c.times.flatMap((t, i) =>
    t.endsWith("00:00") && i > n * 0.25 && i < n * 0.72 ? [[i, t.slice(0, 3)] as const] : [],
  );

  const summary = `${c.sku}: at the worst hour ${peak} of ${c.city} stores had none on the shelf. The case was open ${o1 - o0} hours, from ${c.times[o0]} to ${c.times[Math.min(o1, n - 1)]}; back in stock after ${back} hours.`;

  return (
    <figure className="rounded-[18px] border border-hairline bg-gradient-to-b from-[#FFF8F3] to-white p-4">
      <figcaption className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <span className="text-[14px] font-semibold">{c.sku}</span>
        <span className="text-[12px] text-muted-foreground">
          Real case from a scored test run, {Math.round(c.confidence * 100)}% sure
        </span>
      </figcaption>

      <div className="mt-3 flex gap-8">
        <p>
          <span className="block font-serif text-[40px] leading-none">{peak}</span>
          <span className="mt-1 block text-[12px] text-ink/70">of {c.city} stores ran out</span>
        </p>
        <p>
          <span className="block font-serif text-[40px] leading-none">{back}</span>
          <span className="mt-1 block text-[12px] text-ink/70">hours to back in stock</span>
        </p>
      </div>

      <div className="relative mt-8" role="img" aria-label={summary}>
        {/* The hours the case was open. */}
        <div
          aria-hidden
          className="chart-fade absolute -top-4 h-2.5 border-x border-t border-ink/40"
          style={{ left: `${(o0 / n) * 100}%`, width: `${((Math.min(o1, n) - o0) / n) * 100}%` }}
        >
          <span className="absolute -top-[15px] left-0 whitespace-nowrap text-[11px] text-ink/70">Case open</span>
        </div>

        <div
          aria-hidden
          className="grid h-14 touch-none gap-[2px]"
          style={{ gridTemplateColumns: `repeat(${n}, minmax(0, 1fr))` }}
          onPointerMove={(e) => {
            const r = e.currentTarget.getBoundingClientRect();
            setHover(Math.max(0, Math.min(n - 1, Math.floor(((e.clientX - r.left) / r.width) * n))));
          }}
          onPointerLeave={() => setHover(null)}
        >
          {c.out.map((v, i) => (
            <span
              key={c.times[i]}
              className={cn("strip-cell rounded-[3px]", hover === i && "outline outline-2 outline-ink")}
              style={{ background: shade(v, peak), animationDelay: `${i * 14}ms` }}
            />
          ))}
        </div>

        {/* Steps pinned to the hour they happened. */}
        <div aria-hidden className="relative h-7">
          {[...pins].map(([i, ks]) => (
            <span
              key={i}
              className="relay-step absolute top-0 flex -translate-x-1/2 flex-col items-center"
              style={{ left: at(i), animationDelay: `${n * 14 + 100}ms` }}
            >
              <span className="h-1.5 w-px bg-ink/50" />
              <span className="flex gap-0.5">
                {ks.map((k) => (
                  <span
                    key={k}
                    className={cn(
                      "grid size-[18px] place-items-center rounded-full text-[10px] font-semibold",
                      k === c.steps.length - 1 ? "bg-ink text-[#F4F4F1]" : "bg-white text-ink ring-1 ring-ink/25",
                    )}
                  >
                    {k + 1}
                  </span>
                ))}
              </span>
            </span>
          ))}
        </div>

        <div aria-hidden className="relative h-4 font-mono text-[10px] text-ink/55">
          <span className="absolute left-0">{c.times[0]}</span>
          {days.map(([i, d]) => (
            <span key={i} className="absolute -translate-x-1/2" style={{ left: at(i) }}>
              {d}
            </span>
          ))}
          <span className="absolute right-0">{c.times[n - 1]}</span>
        </div>

        {hover != null && (
          <div
            aria-hidden
            className="pointer-events-none absolute bottom-[calc(100%+2px)] z-10 w-max max-w-[190px] rounded-[8px] border border-hairline bg-white px-2.5 py-1.5 text-[12px] shadow-[0_4px_12px_rgb(22_22_22/0.08)]"
            style={{ left: at(hover), transform: `translateX(${hover / n > 0.5 ? "calc(-100% + 6px)" : "-6px"})` }}
          >
            <p className="font-mono text-ink/70">{c.times[hover]}</p>
            <p>
              {c.out[hover] ?? 0} of {c.city} stores out
            </p>
            {stepAt(hover).map((label) => (
              <p key={label} className="font-semibold">
                {label}
              </p>
            ))}
          </div>
        )}
      </div>

      <div className="mt-2 flex items-center gap-2 text-[11px] text-ink/60">
        <span>No stores out</span>
        <span aria-hidden className="h-2 w-4 rounded-[2px]" style={{ background: shade(0, peak) }} />
        <span
          aria-hidden
          className="h-2 w-16 rounded-[2px]"
          style={{ background: `linear-gradient(to right, ${shade(Math.min(1, peak), peak)}, ${shade(peak, peak)})` }}
        />
        <span>
          {peak} {peak === 1 ? "store" : "stores"}
        </span>
      </div>

      <ol
        className="mt-4 grid grid-cols-1 gap-x-4 gap-y-1.5 border-t border-hairline pt-3 text-[13px] sm:grid-cols-2"
        aria-label="What happened, hours after the case opened"
      >
        {c.steps.map(([label, h], k) => (
          <li key={label} className="flex items-center gap-2">
            <span
              aria-hidden
              className={cn(
                "grid size-[18px] shrink-0 place-items-center rounded-full text-[10px] font-semibold",
                k === c.steps.length - 1 ? "bg-ink text-[#F4F4F1]" : "bg-white text-ink ring-1 ring-ink/25",
              )}
            >
              {k + 1}
            </span>
            {label}
            <span className="ml-auto font-mono text-[12px] text-ink/60 sm:ml-0">{hoursLabel(h)}</span>
          </li>
        ))}
      </ol>
    </figure>
  );
}
