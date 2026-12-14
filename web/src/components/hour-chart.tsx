"use client";

import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { dayTime, time } from "@/lib/api";

type Kind = "line" | "area" | "bar";

/**
 * One measure over simulated hours. One series per chart (the title names it), so no legend.
 * Thin 2px line, recessive grid, hover tooltip with the exact hour and value.
 */
export function HourChart<T extends { ts: string }>({
  title,
  data,
  dataKey,
  color = "#161616",
  kind = "line",
  format = (v: number) => v.toLocaleString("en-IN"),
  height = 150,
  markFrom,
}: {
  title: string;
  data: T[];
  dataKey: keyof T & string;
  color?: string;
  kind?: Kind;
  format?: (v: number) => string;
  height?: number;
  markFrom?: string;
}) {
  const axis = { stroke: "var(--muted-foreground)", fontSize: 12, tickLine: false, axisLine: false };
  const common = {
    data,
    margin: { top: 8, right: 8, bottom: 0, left: 0 },
  };
  const children = (
    <>
      <CartesianGrid vertical={false} stroke="var(--border)" />
      {markFrom && (
        <ReferenceLine
          x={markFrom}
          stroke="rgb(22 22 22 / 0.45)"
          strokeDasharray="3 3"
          label={{ value: "Case opened", position: "insideTopRight", fontSize: 11, fill: "var(--muted-foreground)" }}
        />
      )}
      <XAxis dataKey="ts" tickFormatter={time} minTickGap={36} {...axis} />
      <YAxis width={44} tickFormatter={(v: number) => format(v)} allowDecimals={false} {...axis} />
      <Tooltip
        cursor={{ stroke: "var(--muted-foreground)", strokeWidth: 1, fill: "var(--muted)" }}
        content={({ active, payload, label }) =>
          active && payload?.length ? (
            <div className="card rounded-md px-2.5 py-1.5 text-[13px]">
              <div>{dayTime(String(label))}</div>
              <div className="font-semibold">{format(Number(payload[0].value))}</div>
            </div>
          ) : null
        }
      />
    </>
  );

  return (
    <figure className="min-w-0">
      <figcaption className="mb-2 text-[13px] font-semibold text-muted-foreground">{title}</figcaption>
      <div style={{ height }} role="img" aria-label={`${title}, hourly chart`}>
        <ResponsiveContainer width="100%" height="100%">
          {kind === "bar" ? (
            <BarChart {...common} barCategoryGap={2}>
              {children}
              <Bar dataKey={dataKey as string} fill={color} radius={[3, 3, 0, 0]} isAnimationActive={false} />
            </BarChart>
          ) : kind === "area" ? (
            <AreaChart {...common}>
              {children}
              <Area
                type="stepAfter"
                dataKey={dataKey as string}
                stroke={color}
                strokeWidth={2}
                fill={color}
                fillOpacity={0.15}
                isAnimationActive={false}
              />
            </AreaChart>
          ) : (
            <LineChart {...common}>
              {children}
              <Line
                type="monotone"
                dataKey={dataKey as string}
                stroke={color}
                strokeWidth={2}
                dot={false}
                isAnimationActive={false}
              />
            </LineChart>
          )}
        </ResponsiveContainer>
      </div>
    </figure>
  );
}
