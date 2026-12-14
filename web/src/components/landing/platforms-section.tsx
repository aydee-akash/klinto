"use client";

// The two quick commerce apps in the simulator, side by side. Both are invented. Every number is
// from the code: stores, hubs, truck times and slots from sim/config.py (SWIFTCART, MINUTO), and
// the account managers' reply times and the evidence they ask for from sim/counterparts.py
// (PLATFORM_RULES, NEEDS_MORE).

import { PlatformShape } from "@/components/platform";
import { useReveal } from "@/hooks/use-reveal";
import type { PlatformCode } from "@/lib/api";

type Fact = { label: string; value: React.ReactNode };

/** Times and codes in the data face, the commas and words around them in the body face. */
function Mono({ children }: { children: string }) {
  return <span className="font-mono text-[13px]">{children}</span>;
}

function Times({ list }: { list: string[] }) {
  return (
    <>
      {list.map((t, i) => (
        <span key={t}>
          {i > 0 && (i === list.length - 1 ? " and " : ", ")}
          <Mono>{t}</Mono>
        </span>
      ))}
    </>
  );
}

/** One day at the hub, from sim/config.py: refill trucks (departure hours, hours on the road)
 * and the brand's delivery slots (start hours, slot length). */
type Day = { trucks: number[]; lead: number; slots: number[]; slotHours: number };

const DAY: Record<PlatformCode, Day> = {
  swiftcart: { trucks: [6, 14, 22], lead: 2, slots: [10, 15], slotHours: 2 },
  minuto: { trucks: [5, 11, 16, 20], lead: 3, slots: [8, 13, 18], slotHours: 1 },
};

const hh = (h: number) => `${String(h % 24).padStart(2, "0")}:00`;

/** A 24-hour strip on a dark board: truck runs in orange, delivery slots in blue. The bars grow in
 * when the section scrolls into view; a clock line sweeps the day. Both stop under reduced motion. */
function DayStrip({ name, day }: { name: string; day: Day }) {
  const lanes = [
    {
      label: "Trucks to stores",
      bars: day.trucks.map((t) => ({ from: t, hours: day.lead, tip: `Out ${hh(t)}, at stores ${hh(t + day.lead)}` })),
      bar: "bg-orange",
    },
    {
      label: "Brand delivery slots",
      bars: day.slots.map((t) => ({ from: t, hours: day.slotHours, tip: `Slot ${hh(t)} to ${hh(t + day.slotHours)}` })),
      bar: "bg-sky",
    },
  ];
  let n = 0;
  return (
    <figure className="dots-dark relative mt-6 overflow-hidden rounded-[16px] px-4 pb-3 pt-4 text-[#F4F4F1]">
      <div aria-hidden className="pointer-events-none absolute -right-10 -top-16 size-48 rounded-full bg-[radial-gradient(circle,rgb(255_107_44/0.28),transparent_70%)] blur-xl" />
      <figcaption className="relative mb-3 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <span className="font-serif text-[18px] leading-none">A day at {name}’s hub</span>
        <span className="flex items-center gap-3 text-[12px] text-[#C9C9C4]">
          <span className="inline-flex items-center gap-1.5">
            <span aria-hidden className="h-2 w-4 rounded-full bg-orange" />
            Trucks
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span aria-hidden className="h-2 w-4 rounded-full bg-sky" />
            Slots
          </span>
        </span>
      </figcaption>
      <div className="relative">
        {lanes.map((lane) => (
          <div key={lane.label} className="mb-2">
            <p className="mb-1 text-[11.5px] text-[#B9B9B4]">{lane.label}</p>
            <div className="relative h-5 rounded-full bg-white/[0.07]">
              {lane.bars.map((b) => (
                <span
                  key={b.from}
                  className={`day-bar group/bar absolute inset-y-0.5 rounded-full ${lane.bar}`}
                  style={{ left: `${(b.from / 24) * 100}%`, width: `${(b.hours / 24) * 100}%`, transitionDelay: `${300 + n++ * 110}ms` }}
                >
                  <span
                    role="tooltip"
                    className={`pointer-events-none absolute bottom-[calc(100%+6px)] z-10 whitespace-nowrap ${
                      // Anchored to the side with room, so early and late bars stay on screen.
                      b.from < 8 ? "left-0" : b.from + b.hours > 16 ? "right-0" : "left-1/2 -translate-x-1/2"
                    } rounded-[6px] bg-white px-2 py-1 font-mono text-[11px] text-ink opacity-0 shadow-[0_4px_12px_rgb(0_0_0/0.3)] group-hover/bar:opacity-100 motion-safe:transition-opacity`}
                  >
                    {b.tip}
                  </span>
                </span>
              ))}
            </div>
          </div>
        ))}
        {/* The clock: sweeps the day over 12 seconds, so the strip reads as a schedule in motion. */}
        <span aria-hidden className="day-clock pointer-events-none absolute inset-y-0 w-px bg-white/50" />
        <div aria-hidden className="mt-1 flex justify-between font-mono text-[10.5px] text-[#9A9A95]">
          {[0, 6, 12, 18, 24].map((h) => (
            <span key={h}>{String(h).padStart(2, "0")}</span>
          ))}
        </div>
      </div>
      <p className="sr-only">
        Trucks leave at {day.trucks.map(hh).join(", ")} and take {day.lead} hours. Brand delivery slots start at{" "}
        {day.slots.map(hh).join(", ")} and last {day.slotHours} hours.
      </p>
    </figure>
  );
}

const PLATFORMS: { code: PlatformCode; name: string; role: string; blurb: string; facts: Fact[] }[] = [
  {
    code: "swiftcart",
    name: "SwiftCart",
    role: "In every scenario",
    blurb: "The main app the brand sells on. Steady, with generous buffers on each shelf.",
    facts: [
      { label: "Dark stores", value: "20 across Bengaluru" },
      { label: "Hub", value: <Mono>SC-BLR-MH1</Mono> },
      {
        label: "Store refills",
        value: (
          <>
            3 trucks a day at <Times list={["06:00", "14:00", "22:00"]} />, 2 hours on the road
          </>
        ),
      },
      {
        label: "Brand deliveries",
        value: (
          <>
            Slots at <Times list={["10:00", "15:00"]} />, 2 hours long, booked 18 hours ahead
          </>
        ),
      },
      {
        label: "Account manager",
        value: "Priya replies in about 2 hours and raises a reorder level once she sees the store reorder data",
      },
    ],
  },
  {
    code: "minuto",
    name: "Minuto",
    role: "Joins in the Two platforms scenario",
    blurb: "A leaner app in the same neighbourhoods: more trucks a day, but smaller buffers on each shelf.",
    facts: [
      { label: "Dark stores", value: "10, a few hundred metres from SwiftCart’s, with their own customers" },
      { label: "Hub", value: <Mono>MN-BLR-MH1</Mono> },
      {
        label: "Store refills",
        value: (
          <>
            4 trucks a day at <Times list={["05:00", "11:00", "16:00", "20:00"]} />, 3 hours on the road
          </>
        ),
      },
      {
        label: "Brand deliveries",
        value: (
          <>
            Slots at <Times list={["08:00", "13:00", "18:00"]} />, 1 hour long, booked 12 hours ahead
          </>
        ),
      },
      {
        label: "Account manager",
        value:
          "Arjun replies in about 4 hours and wants the reorder data and recent store sales before he changes anything; at most one extra truck per product a day",
      },
    ],
  },
];

export function PlatformsSection({ onRunBoth, busy }: { onRunBoth: () => void; busy: boolean }) {
  const ref = useReveal<HTMLDivElement>();
  return (
    <section id="platforms" aria-labelledby="platforms-h" className="dots scroll-mt-20 px-3 pb-20 sm:px-6 sm:pb-28">
      <div ref={ref} className="reveal mx-auto max-w-[1180px]">
        <div className="grid items-end gap-6 lg:grid-cols-[minmax(0,1fr)_auto]">
          <div>
            <h2 id="platforms-h" className="text-balance font-serif text-[40px] leading-[1.02] tracking-[-0.02em] sm:text-[60px]">
              Two apps, two sets of rules
            </h2>
            <p className="mt-4 max-w-[58ch] text-pretty text-[16px] leading-relaxed text-muted-foreground">
              SwiftCart and Minuto are invented quick commerce apps, built for the simulator. Each runs its own dark stores, hub
              and trucks. When a shelf empties, Klinto works out which app it belongs to and writes to that app’s people with the
              evidence they ask for.
            </p>
          </div>
          <button type="button" onClick={onRunBoth} disabled={busy} className="glow-btn glow-cool h-11 w-fit px-5 text-[14px] font-medium">
            <span className="glow-text">Run both platforms</span>
          </button>
        </div>

        <div className="mt-10 grid gap-4 md:grid-cols-2">
          {PLATFORMS.map((p) => (
            <article key={p.code} aria-labelledby={`plat-${p.code}`} className="card relative min-w-0 overflow-hidden rounded-[22px] p-6 sm:p-7">
              {/* The landing's orange-to-blue band, as a thin edge along the top of each card. */}
              <span aria-hidden className="absolute inset-x-0 top-0 h-1.5 bg-[linear-gradient(90deg,var(--orange),var(--sky))]" />
              <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
                <h3 id={`plat-${p.code}`} className="inline-flex items-center gap-3 font-serif text-[34px] leading-none tracking-[-0.01em]">
                  {/* The same shapes as on the live map: SwiftCart stores are round, Minuto stores square. */}
                  <PlatformShape platform={p.code} className="size-4" />
                  {p.name}
                </h3>
                <span className="mt-1 rounded-full bg-sky px-2.5 py-0.5 text-[12px] font-medium">{p.role}</span>
              </div>
              <p className="mt-3 max-w-[44ch] text-[15px] leading-relaxed text-muted-foreground">{p.blurb}</p>
              <DayStrip name={p.name} day={DAY[p.code]} />
              <dl className="mt-6 divide-y divide-hairline border-t border-hairline">
                {p.facts.map((f) => (
                  <div key={f.label} className="grid gap-1 py-3 sm:grid-cols-[150px_minmax(0,1fr)] sm:gap-4">
                    <dt className="text-[13px] text-muted-foreground">{f.label}</dt>
                    <dd className="text-[14.5px] leading-snug">{f.value}</dd>
                  </div>
                ))}
              </dl>
            </article>
          ))}
        </div>
        <p className="mt-5 text-[13px] text-muted-foreground">
          On the live map, round stores are SwiftCart’s and square stores are Minuto’s. Neither app is real.
        </p>
      </div>
    </section>
  );
}
