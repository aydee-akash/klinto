"use client";

// The hero: a slowly turning ring of cards seen from outside, so only the far half shows and it
// reads as a concave wall (after the Melius hero). Every number on a card is a real row from a
// scored eval run (klinto_eval, 8 Dec 2026): cricket_final run 101, short_shipment run 131,
// po_unfilled run 125, po_missed_slot run 122, rejection run 128, delisted run 104. Shelf counts
// are store_hourly rows from run 101; prices and shelf life come from the simulator's SKU table.

import { Mark } from "@/components/mark";

const STORES: [string, number, number][] = [
  ["Koramangala", 12.9352, 77.6245],
  ["Indiranagar", 12.9719, 77.6412],
  ["HSR Layout", 12.9116, 77.6474],
  ["Whitefield", 12.9698, 77.75],
  ["Jayanagar", 12.9299, 77.5826],
  ["JP Nagar", 12.9063, 77.5857],
  ["BTM Layout", 12.9166, 77.6101],
  ["Marathahalli", 12.9569, 77.7011],
  ["Bellandur", 12.926, 77.6762],
  ["Electronic City", 12.8452, 77.6602],
  ["Malleshwaram", 13.0035, 77.571],
  ["Rajajinagar", 12.9915, 77.556],
  ["Hebbal", 13.0358, 77.597],
  ["Yelahanka", 13.1007, 77.5963],
  ["Banashankari", 12.9255, 77.5468],
  ["Basavanagudi", 12.9406, 77.5738],
  ["Sarjapur Road", 12.901, 77.687],
  ["Frazer Town", 12.998, 77.615],
  ["Halasuru", 12.9767, 77.6262],
  ["Kalyan Nagar", 13.028, 77.64],
];

type Tone = "orange" | "sky" | "ink";
type Card =
  /** A real case: what ran out, where and when, the cause, who owned the fix, how long it took. */
  | { kind: "case"; name: string; tone: Tone; when: string; cause: string; owner: string }
  /** A product with no case in the runs above: just its shelf facts. */
  | { kind: "product"; name: string; tone: Tone; aisle: string; facts: string }
  /** Shelf counts for five products in one store at one hour. */
  | { kind: "store"; area: string; at: string; stock: number[] }
  | { kind: "map" }
  | { kind: "example" };

// Bars on the store cards, in this order.
const SHELF = ["Cola", "Lemon", "Masala", "Nacho", "Salted"];

const CARDS: Card[] = [
  { kind: "case", name: "Masala Potato Chips 52 g", tone: "orange", when: "OOS Fri 09:00 · 16 stores", cause: "reorder level halved", owner: "SwiftCart, 35 h" },
  { kind: "store", area: "HSR Layout", at: "Fri 06 Nov 21:00", stock: [16, 18, 0, 0, 18] },
  { kind: "case", name: "Cola 750 ml", tone: "sky", when: "OOS Sat 02:00 · 19 stores", cause: "PO-00007 144/936", owner: "Tara Foods, 25 h" },
  { kind: "map" },
  { kind: "product", name: "Mango Lassi 200 ml", tone: "orange", aisle: "Dairy", facts: "₹30 MRP · 30-day life" },
  { kind: "store", area: "Indiranagar", at: "Fri 06 Nov 10:00", stock: [41, 28, 18, 27, 45] },
  { kind: "case", name: "Nacho Crisps 60 g", tone: "ink", when: "OOS Wed 19:00 · Indiranagar", cause: "reorder level low", owner: "SwiftCart, 3 h" },
  { kind: "example" },
  { kind: "case", name: "Fresh Paneer 200 g", tone: "sky", when: "Delisted Wed 10:00 · 4 stores", cause: "listing switched off", owner: "SwiftCart, 9 h" },
  { kind: "store", area: "Koramangala", at: "Fri 06 Nov 21:00", stock: [18, 31, 0, 0, 0] },
  { kind: "product", name: "Lemon Soda 600 ml", tone: "orange", aisle: "Beverages", facts: "₹35 MRP · 180-day life" },
  { kind: "case", name: "Whole Wheat Atta 5 kg", tone: "ink", when: "OOS Sun 13:00 · BTM Layout", cause: "PO-00014 missed slot", owner: "Logistics, 14 h" },
  { kind: "store", area: "Whitefield", at: "Fri 06 Nov 10:00", stock: [41, 32, 14, 10, 45] },
  { kind: "case", name: "Aloo Bhujia 200 g", tone: "sky", when: "OOS Fri 21:00 · BTM Layout", cause: "PO-00019 unconfirmed", owner: "Tara Foods, 14 h" },
  { kind: "case", name: "Set Curd 400 g", tone: "orange", when: "OOS Fri 20:00 · 4 stores", cause: "QC: 29% shelf life", owner: "Tara Foods, 15 h" },
  { kind: "store", area: "Bellandur", at: "Fri 06 Nov 10:00", stock: [43, 19, 14, 15, 42] },
];

// Flat, quiet fills: a slight top-to-bottom shift instead of a mesh-like radial blend.
const TONES: Record<Tone, string> = {
  orange: "bg-[linear-gradient(170deg,#FF8448_0%,#FF6B2C_70%)] text-ink",
  sky: "bg-[linear-gradient(170deg,#BCE1F8_0%,#A9D8F5_70%)] text-ink",
  ink: "bg-[linear-gradient(170deg,#262625_0%,#161616_70%)] text-[#F4F4F1]",
};

function MiniMap() {
  const lats = STORES.map((s) => s[1]);
  const lngs = STORES.map((s) => s[2]);
  const [a, b, c, d] = [Math.min(...lats), Math.max(...lats), Math.min(...lngs), Math.max(...lngs)];
  // Stores with no Masala Potato Chips at Fri 06 Nov 21:00 in run 101.
  const out = new Set(["Koramangala", "Indiranagar", "HSR Layout", "Whitefield", "JP Nagar", "BTM Layout", "Marathahalli", "Bellandur", "Basavanagudi"]);
  return (
    <svg viewBox="0 0 100 120" className="h-full w-full">
      {STORES.map(([n, lat, lng]) => {
        const x = 10 + ((lng - c) / (d - c)) * 80;
        const y = 110 - ((lat - a) / (b - a)) * 100;
        return out.has(n) ? (
          <circle key={n} cx={x} cy={y} r={3.2} fill="none" stroke="#FF6B2C" strokeWidth={1.6} />
        ) : (
          <circle key={n} cx={x} cy={y} r={2.2} fill="#A9D8F5" />
        );
      })}
    </svg>
  );
}

function CardFace({ card }: { card: Card }) {
  if (card.kind === "case" || card.kind === "product") {
    const dark = card.tone === "ink";
    return (
      <div className={`flex h-full flex-col justify-between rounded-[18px] p-4 ${TONES[card.tone]}`}>
        <span className={`self-start rounded-full px-2 py-0.5 text-[11px] font-medium ${dark ? "bg-white/15" : "bg-white/70 text-ink"}`}>
          {card.kind === "case" ? "Case from an eval run" : card.aisle}
        </span>
        <div>
          <p className="font-serif text-[24px] leading-[1.04] tracking-[-0.01em]">{card.name}</p>
          {card.kind === "case" ? (
            <p className={`mt-2.5 space-y-0.5 font-mono text-[10px] leading-snug ${dark ? "text-[#D6D6D2]" : "text-ink/80"}`}>
              <span className="block">{card.when}</span>
              <span className="block">Cause: {card.cause}</span>
              <span className="block">Fix: {card.owner}</span>
            </p>
          ) : (
            <p className="mt-2.5 font-mono text-[10px] leading-snug text-ink/80">{card.facts}</p>
          )}
        </div>
      </div>
    );
  }
  if (card.kind === "store") {
    const empty = card.stock.filter((n) => n === 0).length;
    const top = 50;
    return (
      <div className="flex h-full flex-col justify-between rounded-[18px] bg-white p-4 text-ink">
        <p className="font-mono text-[10.5px] text-muted-foreground">SwiftCart dark store</p>
        <div>
          <div className="flex items-end gap-1.5 border-b border-[#DADAD6]" aria-hidden>
            {card.stock.map((n, i) => (
              <div key={i} className="flex w-6 flex-col items-center gap-0.5">
                <span className="font-mono text-[9.5px] text-ink/70">{n}</span>
                <span
                  className={`w-full rounded-t-[3px] ${n === 0 ? "border border-b-0 border-dashed border-[#DF4A22]" : "bg-[#A9D8F5]"}`}
                  style={{ height: `${Math.max(6, (n / top) * 64)}px` }}
                />
              </div>
            ))}
          </div>
          <div className="mt-1 flex gap-1.5 font-mono text-[8.5px] text-muted-foreground" aria-hidden>
            {SHELF.map((l) => (
              <span key={l} className="w-6 truncate text-center">{l.slice(0, 3)}</span>
            ))}
          </div>
        </div>
        <div>
          <p className="font-serif text-[24px] leading-none tracking-[-0.01em]">{card.area}</p>
          <p className={`mt-1.5 text-[12px] font-medium ${empty ? "text-[#B8391A]" : "text-[#1F6CB4]"}`}>
            {empty ? `${empty} of 5 shelves empty` : "All 5 shelves stocked"}
          </p>
          <p className="mt-0.5 font-mono text-[10px] text-muted-foreground">Checked {card.at}</p>
        </div>
      </div>
    );
  }
  if (card.kind === "map") {
    return (
      <div className="dots-dark flex h-full flex-col rounded-[18px] p-4 text-[#F4F4F1]">
        <p className="font-mono text-[10.5px] text-[#B9B9B4]">Bengaluru · 20 stores</p>
        <div className="min-h-0 flex-1">
          <MiniMap />
        </div>
        <p className="font-mono text-[10px] text-[#B9B9B4]">Masala chips out in 9 · Fri 21:00</p>
      </div>
    );
  }
  return (
    <div className="flex h-full flex-col justify-between rounded-[18px] bg-[#F7F7F5] p-4 text-ink">
      <div className="flex items-center gap-2">
        <Mark size={18} />
        <span className="text-[12px] text-muted-foreground">Cricket final, run 101</span>
      </div>
      <div>
        <p className="font-serif text-[22px] leading-[1.08] tracking-[-0.01em]">Salted chips sold 17 an hour, against 3 forecast</p>
        <p className="mt-2 font-mono text-[10.5px] text-ink/70">Koramangala · Fri 19:00 · 90% sure</p>
      </div>
      <div className="flex flex-wrap gap-1.5 text-[11px]">
        <span className="rounded-full bg-[#FF6B2C] px-2 py-0.5 font-medium">Ads paused</span>
        <span className="rounded-full bg-[#A9D8F5] px-2 py-0.5 font-medium">Shipment: 268 units</span>
      </div>
    </div>
  );
}

export function HeroRing() {
  const n = CARDS.length;
  const R = 640;
  return (
    <div className="ring-stage relative mx-auto h-[250px] w-full overflow-hidden sm:h-[380px] [perspective:1300px]" aria-hidden>
      <div className="absolute left-1/2 top-1/2 origin-center scale-[0.62] [transform-style:preserve-3d] sm:scale-100">
        <div className="ring" style={{ "--rz": `${-140}px` } as React.CSSProperties}>
          {CARDS.map((card, i) => (
            <div
              key={i}
              className="absolute -left-[110px] -top-[145px] h-[290px] w-[220px] [backface-visibility:hidden]"
              style={{ transform: `rotateY(${(i * 360) / n}deg) translateZ(${-R}px)` }}
            >
              <div className="h-full w-full rounded-[18px] shadow-[0_6px_14px_-6px_rgb(0_0_0/0.25)] ring-1 ring-black/5">
                <CardFace card={card} />
              </div>
            </div>
          ))}
        </div>
      </div>
      {/* Fade the edges into the paper so the ring seems to come out of it. The fade is wide and
          solid at the very edge, so the most foreshortened cards (squashed text) are hidden. */}
      <div className="pointer-events-none absolute inset-y-0 left-0 w-[24%] bg-gradient-to-r from-paper from-25% via-paper/70 to-transparent" />
      <div className="pointer-events-none absolute inset-y-0 right-0 w-[24%] bg-gradient-to-l from-paper from-25% via-paper/70 to-transparent" />
    </div>
  );
}
