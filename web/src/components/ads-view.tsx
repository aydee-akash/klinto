"use client";

import { CountUp } from "@/components/count-up";
import { type Ads, dayTime } from "@/lib/api";
import { useApi } from "@/lib/live";

const inr = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;

/** Ad spend, and how much of it went on products that were not on the shelf. */
export function AdsView({ runId }: { runId: number }) {
  const { data, error } = useApi<Ads>(`/api/runs/${runId}/ads`);
  if (error) return <p role="alert">{error}</p>;
  if (!data) return <p className="text-muted-foreground">Loading ads…</p>;

  const { totals } = data;
  const wasted = data.by_sku.filter((s) => s.spend_while_out > 0).slice(0, 8);
  const max = Math.max(1, ...wasted.map((s) => s.spend_while_out));
  const hourly = data.hourly;
  const hMax = Math.max(1, ...hourly.map((h) => h.spend_while_out));

  return (
    <div className="space-y-5">
      <div className="grid gap-3 sm:grid-cols-3">
        {[
          { label: "Ad spend, whole run", value: totals.spend },
          { label: "Spent while the product was out", value: totals.spend_while_out },
          { label: "Saved by pausing, estimated", value: data.saved_est ?? 0 },
        ].map((t) => (
          <div key={t.label} className="rounded-2xl bg-[#F4F4F1] p-4">
            <p className="text-[13px] text-muted-foreground">{t.label}</p>
            <p className="mt-2 text-[34px] font-serif font-light leading-none">
              <CountUp value={Math.round(t.value)} format={inr} />
            </p>
          </div>
        ))}
      </div>

      <div className="grid gap-5 lg:grid-cols-2">
        <section aria-labelledby="waste-h" className="rounded-xl border border-hairline p-4">
          <h3 id="waste-h" className="text-[15px] font-semibold">
            Spent on empty shelves, by product
          </h3>
          {wasted.length === 0 ? (
            <p className="mt-2 text-[14px] text-muted-foreground">No ad money has gone on out-of-stock products.</p>
          ) : (
            <ol className="mt-3 space-y-2">
              {wasted.map((s) => (
                <li key={s.code} className="grid grid-cols-[minmax(0,170px)_minmax(0,1fr)] items-center gap-3 text-[13px]">
                  <span className="truncate" title={s.name}>
                    {s.name}
                  </span>
                  <span className="flex items-center gap-2">
                    <span className="fade-up h-2.5 rounded-r-[4px] bg-blue" style={{ width: `${Math.max(2, (s.spend_while_out / max) * 100)}%` }} aria-hidden />
                    <span className="shrink-0">{inr(s.spend_while_out)}</span>
                  </span>
                </li>
              ))}
            </ol>
          )}
        </section>

        <section aria-labelledby="hourly-h" className="rounded-xl border border-hairline p-4">
          <h3 id="hourly-h" className="text-[15px] font-semibold">
            Spent while out, hour by hour
          </h3>
          <div className="mt-3 flex h-28 items-end gap-px" role="img" aria-label="Ad spend while out of stock per hour, last 48 hours">
            {hourly.map((h) => (
              <span
                key={h.ts}
                title={`${dayTime(h.ts)}: ${inr(h.spend_while_out)}`}
                className="flex-1 rounded-t-[2px] bg-blue"
                style={{ height: `${(h.spend_while_out / hMax) * 100}%`, minHeight: h.spend_while_out > 0 ? 2 : 0 }}
              />
            ))}
          </div>
          <p className="mt-1.5 flex justify-between text-[11px] text-muted-foreground">
            <span>{hourly[0] && dayTime(hourly[0].ts)}</span>
            <span>{hourly.at(-1) && dayTime(hourly.at(-1)!.ts)}</span>
          </p>
        </section>
      </div>

      <section aria-labelledby="paused-h" className="rounded-xl border border-hairline p-4">
        <h3 id="paused-h" className="text-[15px] font-semibold">
          Paused campaigns
        </h3>
        {data.paused.length === 0 ? (
          <p className="mt-2 text-[14px] text-muted-foreground">
            None yet. The Ads controller pauses a product&apos;s ads in the stores where it runs out, and resumes them when stock
            is back. It switches on in a later build step.
          </p>
        ) : (
          <ul className="mt-2 divide-y divide-hairline text-[13px]">
            {data.paused.map((p) => (
              <li key={p.campaign_id} className="flex justify-between py-2">
                <span>
                  {p.sku_name ?? p.sku_code} in {p.area}
                </span>
                <span className="text-muted-foreground">
                  paused {dayTime(p.ts)} by {p.actor === "ads" ? "the Ads controller" : p.actor}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
