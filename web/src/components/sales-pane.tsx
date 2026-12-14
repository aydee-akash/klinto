"use client";

import { useState } from "react";
import { CountUp } from "@/components/count-up";
import { dayTime, type PulseRow, time } from "@/lib/api";

const W = 320;
const H = 84;

/** City units sold per hour against the forecast, with the hours ahead as forecast only. */
function Sparkline({ rows }: { rows: PulseRow[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const max = Math.max(1, ...rows.map((r) => Math.max(r.sold ?? 0, r.forecast ?? 0)));
  const x = (i: number) => (i / Math.max(1, rows.length - 1)) * W;
  const y = (v: number) => H - 4 - (v / max) * (H - 12);
  const line = (key: "sold" | "forecast") => {
    let d = "";
    rows.forEach((r, i) => {
      const v = r[key];
      if (v == null) return;
      d += `${d ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
    });
    return d;
  };
  const nowIdx = rows.findLastIndex((r) => r.sold != null);
  const h = hover != null ? rows[hover] : null;

  return (
    <figure className="relative">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="h-[84px] w-full overflow-visible"
        role="img"
        aria-label="City units sold per hour against the forecast, last 36 hours and 6 hours ahead"
        onPointerMove={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          setHover(Math.round(((e.clientX - r.left) / r.width) * (rows.length - 1)));
        }}
        onPointerLeave={() => setHover(null)}
      >
        <path d={line("forecast")} fill="none" stroke="#2F86D6" strokeWidth={1.5} strokeDasharray="3 4" vectorEffect="non-scaling-stroke" />
        <path
          d={line("sold")}
          fill="none"
          stroke="#161616"
          strokeWidth={2}
          vectorEffect="non-scaling-stroke"
          pathLength={1}
          className="draw"
          style={{ "--len": 1 } as React.CSSProperties}
        />
        {nowIdx >= 0 && rows[nowIdx].sold != null && (
          <>
            <line x1={x(nowIdx)} x2={x(nowIdx)} y1={0} y2={H} stroke="rgb(22 22 22 / 0.15)" vectorEffect="non-scaling-stroke" />
            <circle cx={x(nowIdx)} cy={y(rows[nowIdx].sold ?? 0)} r={4} fill="#FF6B2C" stroke="#161616" strokeWidth={1.5} />
            <circle cx={x(nowIdx)} cy={y(rows[nowIdx].sold ?? 0)} r={10} fill="rgb(255 107 44 / 0.22)" />
          </>
        )}
        {h && hover != null && (
          <line x1={x(hover)} x2={x(hover)} y1={0} y2={H} stroke="rgb(22 22 22 / 0.4)" vectorEffect="non-scaling-stroke" />
        )}
      </svg>
      {h && hover != null && (
        <div
          className="card pointer-events-none absolute -top-16 z-10 rounded-lg px-2.5 py-1.5 text-[12px]"
          style={{ left: `clamp(0px, calc(${(hover / (rows.length - 1)) * 100}% - 70px), calc(100% - 150px))` }}
        >
          <div className="text-muted-foreground">{dayTime(h.ts)}</div>
          <div>Sold: {h.sold != null ? h.sold.toLocaleString("en-IN") : "not yet"}</div>
          <div>Forecast: {h.forecast != null ? Math.round(h.forecast).toLocaleString("en-IN") : "none"}</div>
        </div>
      )}
      <figcaption className="mt-1.5 flex justify-between text-[12px] text-muted-foreground">
        <span>{rows[0] && time(rows[0].ts)}</span>
        <span className="flex gap-3">
          <span className="inline-flex items-center gap-1.5">
            <span aria-hidden className="h-0.5 w-3 bg-ink" /> Sold
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span aria-hidden className="w-3 border-t-[1.5px] border-dashed border-blue" /> Forecast
          </span>
        </span>
        <span>{rows.at(-1) && time(rows.at(-1)!.ts)}</span>
      </figcaption>
    </figure>
  );
}

/** The Sales drawer: city units sold last hour against the forecast, and the day's line. */
export function SalesPane({ rows }: { rows: PulseRow[] }) {
  const last = rows.findLast((r) => r.sold != null);
  const vs = last?.forecast ? Math.round(((last.sold ?? 0) / last.forecast - 1) * 100) : null;
  return (
    <div>
      <p className="text-[44px] font-serif font-light leading-none tracking-tight">
        <CountUp value={last?.sold ?? 0} />
        <span className="ml-1.5 text-[14px] font-normal text-muted-foreground">units sold last hour</span>
      </p>
      <p className="mt-1.5 text-[13px] text-muted-foreground">
        {vs == null ? "No forecast for this hour yet" : `${vs >= 0 ? "+" : ""}${vs}% against the forecast for the city`}
      </p>
      <div className="mt-6">{rows.length > 1 ? <Sparkline rows={rows} /> : <p className="text-[13px] text-muted-foreground">Not enough hours yet.</p>}</div>
    </div>
  );
}
