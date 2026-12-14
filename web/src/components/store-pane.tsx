"use client";

import { ChevronRight } from "lucide-react";
import { PlatformTag } from "@/components/platform";
import { StatusMark } from "@/components/status";
import { CASE_STATUS_LABEL, type CaseRow, type Store, type Truck } from "@/lib/api";

/** The drawer for one store, opened by clicking its marker: shelf stock, what is short, and the case behind it. */
export function StorePane({
  store: s,
  cases,
  truck,
  multi,
  onOpenCase,
}: {
  store: Store;
  /** Open cases for products this store is short of, on this store's platform. */
  cases: CaseRow[];
  truck?: Truck;
  multi: boolean;
  onOpenCase: (id: number) => void;
}) {
  const pct = s.target_units ? Math.round((s.stock_units / s.target_units) * 100) : 0;
  const short: [string, string[]][] = [
    ["Out", s.out_skus],
    ["Orders failing", s.failing_skus],
    ["At risk", s.risk_skus],
  ];
  return (
    <div className="space-y-5 text-[14px]">
      <div>
        <p className="text-[12px] text-muted-foreground">
          <span className="font-mono">{s.code}</span>
          {multi && (
            <>
              {" "}
              <PlatformTag platform={s.platform} />
            </>
          )}
        </p>
        <StatusMark status={s.status} className="mt-2" />
      </div>

      <section aria-labelledby="store-stock-h">
        <h3 id="store-stock-h" className="text-[13px] font-semibold">
          Stock
        </h3>
        <p className="mt-1 font-serif text-[40px] font-light leading-none tracking-tight">
          {pct}
          <span className="ml-1 text-[14px] text-muted-foreground">% of shelf target</span>
        </p>
        <p className="mt-1 text-muted-foreground">
          {s.stock_units.toLocaleString("en-IN")} of {s.target_units.toLocaleString("en-IN")} units
        </p>
        {short.some(([, l]) => l.length) && (
          <dl className="mt-3 space-y-1">
            {short
              .filter(([, l]) => l.length)
              .map(([k, l]) => (
                <div key={k}>
                  <dt className="inline text-muted-foreground">{k}: </dt>
                  <dd className="inline font-mono text-[13px]">{l.join(", ")}</dd>
                </div>
              ))}
          </dl>
        )}
        {truck && (
          <p className="mt-2 text-muted-foreground">
            Truck on the way: {truck.units.toLocaleString("en-IN")} units of {truck.skus} products
          </p>
        )}
      </section>

      <section aria-labelledby="store-cause-h" className="border-t border-hairline pt-4">
        <h3 id="store-cause-h" className="text-[13px] font-semibold">
          Cause
        </h3>
        {cases.length === 0 ? (
          <p className="mt-1 text-muted-foreground">
            {s.status === "fine" ? "Nothing is short here." : "No case is open for this store yet."}
          </p>
        ) : (
          <ul className="mt-2 space-y-2">
            {cases.map((c) => (
              <li key={c.id}>
                <button
                  type="button"
                  data-case-chip={c.id}
                  onClick={() => onOpenCase(c.id)}
                  className="grid w-full grid-cols-[minmax(0,1fr)_auto] items-center gap-3 rounded-[8px] border border-hairline p-3 text-left hover:bg-[#F1F1EE]"
                >
                  <span className="min-w-0">
                    <span className="block font-medium">{c.sku_name}</span>
                    <span className="block text-muted-foreground">
                      {c.cause ? `${c.cause.label}, ${Math.round(c.cause.confidence * 100)}% sure` : "Cause not found yet"}
                    </span>
                    <span className="block text-[12px] text-muted-foreground">
                      Case {c.id}, {CASE_STATUS_LABEL[c.status].toLowerCase()}
                    </span>
                  </span>
                  <ChevronRight aria-hidden className="size-4 text-muted-foreground" />
                  <span className="sr-only">Open the case</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
