"use client";

// Where the stock comes from: the globe on a dark dotted board, beside the route a product takes in
// the simulator, hop by hop. Every hop and timing is from sim/config.py.

import dynamic from "next/dynamic";
import { useReveal } from "@/hooks/use-reveal";

const SupplyGlobe = dynamic(() => import("@/components/landing/supply-globe").then((m) => m.SupplyGlobe), {
  ssr: false,
  loading: () => null,
});

const HOPS: { place: string; who: string; note: string; dot: string }[] = [
  { place: "Tara Foods Chennai DC", who: "Brand", note: "Back-up stock, one city over", dot: "bg-orange" },
  { place: "Tara Foods Bengaluru DC", who: "Brand", note: "Ships to the platform against purchase orders", dot: "bg-orange" },
  { place: "SwiftCart mother hub", who: "Platform", note: "Refills each store to its reorder level", dot: "bg-ink ring-2 ring-white" },
  { place: "20 dark stores", who: "Platform", note: "Trucks leave 06:00, 14:00 and 22:00, two hours on the road", dot: "bg-blue" },
];

export function GlobeSection() {
  const ref = useReveal<HTMLDivElement>();
  return (
    <section aria-labelledby="globe-h" className="dots px-3 py-20 sm:px-6 sm:py-28">
      <div ref={ref} className="reveal mx-auto grid max-w-[1180px] items-center gap-8 lg:grid-cols-[minmax(0,0.85fr)_minmax(0,1.15fr)]">
        <div>
          <h2 id="globe-h" className="text-balance font-serif text-[40px] leading-[1.02] tracking-[-0.02em] sm:text-[60px]">
            From the warehouse to the shelf
          </h2>
          <p className="mt-4 max-w-[46ch] text-pretty text-[16px] leading-relaxed text-muted-foreground">
            A product passes through the brand’s hands, then the platform’s. A&nbsp;gap at any hop empties a shelf, and the
            hop decides who fixes it.
          </p>
          <ol className="card mt-8 rounded-[22px] p-2">
            {HOPS.map((h, i) => (
              <li key={h.place} className="relative grid grid-cols-[20px_minmax(0,1fr)_auto] items-start gap-3 rounded-2xl px-3 py-3">
                {i < HOPS.length - 1 && (
                  <span aria-hidden className="absolute left-[21px] top-[26px] h-[calc(100%-6px)] border-l-2 border-dashed border-orange/50" />
                )}
                <span aria-hidden className={`relative mt-1 size-3 rounded-full ${h.dot}`} />
                <span className="min-w-0">
                  <span className="block font-serif text-[20px] leading-tight">{h.place}</span>
                  <span className="block text-[13px] text-muted-foreground">{h.note}</span>
                </span>
                <span className={`rounded-full px-2.5 py-0.5 text-[12px] font-medium ${h.who === "Brand" ? "bg-[#FFE3D3]" : "bg-sky"}`}>
                  {h.who}
                </span>
              </li>
            ))}
          </ol>
        </div>

        <figure className="dots-dark relative aspect-square overflow-hidden rounded-[28px] shadow-[0_10px_24px_-12px_rgb(0_0_0/0.45)]">
          {/* Soft orange-to-blue glow behind the globe, like the band. */}
          <div aria-hidden className="absolute inset-[12%] rounded-full bg-[radial-gradient(circle_at_35%_35%,rgb(255_107_44/0.35),rgb(169_216_245/0.18)_55%,transparent_70%)] blur-2xl" />
          <div className="absolute inset-0" aria-hidden>
            <SupplyGlobe />
          </div>
          <p className="sr-only">
            A turning globe that flies down to south India, showing routes from Tara Foods’ Chennai and Bengaluru warehouses to
            the SwiftCart mother hub, and from the hub to 20 dark stores in Bengaluru.
          </p>
          <p className="pointer-events-none absolute bottom-3 right-3 rounded-full bg-white/85 px-2 py-0.5 text-[10px] text-ink">
            © OpenStreetMap contributors, OpenMapTiles, OpenFreeMap
          </p>
          <figcaption className="pointer-events-none absolute left-4 top-4 flex flex-wrap gap-2 text-[12px] text-[#F4F4F1]">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-ink px-2.5 py-1">
              <span aria-hidden className="h-0.5 w-3 bg-orange" /> Brand to platform
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-ink px-2.5 py-1">
              <span aria-hidden className="h-0.5 w-3 bg-[#6FB8EC]" /> Platform to stores
            </span>
          </figcaption>
        </figure>
      </div>
    </section>
  );
}
