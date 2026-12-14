"use client";

// The front page, after the Melius site: dotted paper, a big serif voice, a turning ring of cards,
// a dark "brief" bar, the agents on a node canvas, the six causes in a folder, and a dark close.

import { ArrowRight, ArrowUpRight, History } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { AgentsBand } from "@/components/landing/agents-band";
import { CausesFolder } from "@/components/landing/causes-folder";
import { GlobeSection } from "@/components/landing/globe-section";
import { HeroRing } from "@/components/landing/hero-ring";
import { PlatformsSection } from "@/components/landing/platforms-section";
import { Mark } from "@/components/mark";
import { PlaneLoader } from "@/components/plane-loader";
import { useReducedMotion } from "@/hooks/use-reduced-motion";
import { getJSON, type LiveState, postJSON, type Run, type Scenario } from "@/lib/api";
import { useLive } from "@/lib/live";

const BRIEF = [
  "Why did Masala Potato Chips run out in HSR Layout?",
  "Was it the brand's shipment, or the platform's reorder level?",
  "Pause the ads there, draft the fix, wait for one click.",
];

/** Types each line of the brief, holds it, then moves to the next. */
function useTypewriter(lines: string[]) {
  const reduced = useReducedMotion();
  const [state, setState] = useState({ line: 0, chars: 0 });
  useEffect(() => {
    if (reduced) return;
    const full = lines[state.line].length;
    const t = setTimeout(
      () => setState((s) => (s.chars < full ? { ...s, chars: s.chars + 1 } : { line: (s.line + 1) % lines.length, chars: 0 })),
      state.chars < full ? 38 : 2200,
    );
    return () => clearTimeout(t);
  }, [state, lines, reduced]);
  return reduced ? lines[0] : lines[state.line].slice(0, state.chars);
}

const HEADLINE = ["Find", "out", "why", "it", "ran", "out."];
const DEMO_NOTE = "Simulates demand during an India vs Australia cricket final";

function ago(iso: string): string {
  const min = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  if (min < 1) return "just now";
  if (min < 60) return `${min} min ago`;
  const h = Math.round(min / 60);
  if (h < 48) return `${h} h ago`;
  return `${Math.round(h / 24)} days ago`;
}

/** "Last run 4 min ago · run 51 · 20 dark stores", from the API; nothing if it can't be reached. */
function LiveStatus() {
  const [run, setRun] = useState<Run | null>(null);
  const [, tick] = useState(0);
  useEffect(() => {
    getJSON<Run[]>("/api/runs")
      .then((r) => setRun(r[0] ?? null))
      .catch(() => setRun(null));
    const t = setInterval(() => tick((n) => n + 1), 30000);
    return () => clearInterval(t);
  }, []);
  if (!run?.created_at) return null;
  return (
    <p className="fade-up mx-auto mb-5 flex w-fit items-center gap-2 font-mono text-[11.5px] text-muted-foreground">
      <span aria-hidden className="live-dot size-1.5 rounded-full bg-orange" />
      Last run {ago(run.created_at)} · run {run.id} · 20 dark stores
    </p>
  );
}

export function Landing() {
  const router = useRouter();
  const { runId: lastRun } = useLive();
  const [scenario, setScenario] = useState<Scenario | null>(null);
  const [starting, setStarting] = useState(false);
  const [startName, setStartName] = useState("cricket_final");
  const [error, setError] = useState<string | null>(null);
  const typed = useTypewriter(BRIEF);

  useEffect(() => {
    getJSON<Scenario[]>("/api/scenarios")
      .then((all) => setScenario(all.find((s) => s.name === "cricket_final") ?? null))
      .catch(() => setError("Can't reach the Klinto API on port 8000. Start it, then reload."));
  }, []);

  async function start(name = "cricket_final") {
    setStartName(name);
    setStarting(true);
    setError(null);
    try {
      const s = await postJSON<LiveState>("/api/live", { scenario: name, speed: 1 });
      router.push(s.run_id ? `/live?run=${s.run_id}` : "/live");
    } catch (e) {
      setError((e as Error).message);
      setStarting(false);
    }
  }

  return (
    <div className="dots min-h-dvh text-ink">
      <header className="sticky top-0 z-30 flex items-center justify-between gap-3 px-3 py-3 sm:px-6 sm:py-4">
        <nav aria-label="Site" className="pill-dark glow-rim glow-cool flex items-center gap-1 rounded-full py-1.5 pl-3 pr-1.5">
          <Mark size={22} />
          <span className="mr-2 font-serif text-[20px] leading-none">Klinto</span>
          <a href="#agents" className="hidden rounded-full px-3 py-1.5 text-[14px] text-[#D6D6D2] press hover:bg-white/10 hover:text-white active:bg-white/15 sm:block">
            Agents
          </a>
          <a href="#platforms" className="hidden rounded-full px-3 py-1.5 text-[14px] text-[#D6D6D2] press hover:bg-white/10 hover:text-white active:bg-white/15 md:block">
            Platforms
          </a>
          <a href="#causes" className="hidden rounded-full px-3 py-1.5 text-[14px] text-[#D6D6D2] press hover:bg-white/10 hover:text-white active:bg-white/15 sm:block">
            Causes
          </a>
          <Link href="/evals" className="rounded-full px-3 py-1.5 text-[14px] text-[#D6D6D2] press hover:bg-white/10 hover:text-white active:bg-white/15">
            Evals
          </Link>
        </nav>
        <div className="flex items-center gap-2">
          {lastRun && (
            <Link
              href={`/live?run=${lastRun}`}
              title={`Opens run ${lastRun}`}
              className="glow-btn glow-cool hidden! h-10 px-4 text-[14px] font-medium sm:inline-flex!"
            >
              <History aria-hidden className="size-4" />
              <span className="glow-text">View a past investigation</span>
            </Link>
          )}
          <button
            type="button"
            onClick={() => start()}
            disabled={starting}
            title={DEMO_NOTE}
            className="glow-btn glow-warm h-10 px-5 text-[14px] font-semibold"
          >
            <span className="glow-text">Run the live demo</span>
          </button>
        </div>
      </header>

      <section aria-labelledby="hero-h" className="relative px-4 pb-16 pt-10 sm:pt-14">
        <LiveStatus />
        <h1 id="hero-h" className="mx-auto max-w-[20ch] text-center font-serif text-[54px] font-normal leading-[0.96] tracking-[-0.02em] sm:text-[104px]">
          {HEADLINE.map((w, i) => (
            <span key={i} className="rise" style={{ animationDelay: `${120 + i * 90}ms` }}>
              {w}
              {i < HEADLINE.length - 1 && " "}
            </span>
          ))}
        </h1>
        <p className="fade-up mx-auto mt-6 max-w-2xl text-center text-[17px] leading-relaxed text-muted-foreground" style={{ animationDelay: "700ms" }}>
          When a product runs out in a dark store, Klinto checks if it was a late order, a rejected batch, a broken listing or a
          spike in demand, and gets the right side to fix it.
        </p>

        <div className="mt-8">
          <HeroRing />
        </div>

        <div className="pill-dark mx-auto -mt-6 flex max-w-[640px] items-center gap-3 rounded-full py-2 pl-5 pr-2 sm:-mt-10">
          <p className="min-w-0 flex-1 truncate text-[15px] text-[#E9E9E5]" aria-live="off">
            <span className="sr-only">For example: </span>
            {typed}
            <span aria-hidden className="caret ml-0.5 inline-block h-[1.05em] w-[2px] translate-y-[3px] bg-orange" />
          </p>
          <button
            type="button"
            onClick={() => start()}
            disabled={starting}
            aria-label="Run the live demo"
            title={DEMO_NOTE}
            className="grid size-11 shrink-0 place-items-center rounded-full bg-orange text-ink press hover:-translate-y-0.5 hover:bg-[#FF8148] active:bg-[#F25E1F] disabled:opacity-60"
          >
            <ArrowUpRight className="size-5" strokeWidth={2.25} />
          </button>
        </div>
        <p className="mx-auto mt-4 max-w-[60ch] text-center text-[14px] text-muted-foreground">
          {scenario
            ? `The live demo: ${DEMO_NOTE.charAt(0).toLowerCase()}${DEMO_NOTE.slice(1)}, in a simulated Bengaluru of 20 dark stores and 15 products.`
            : "The demo runs a simulated Bengaluru with 20 dark stores and 15 products."}
        </p>
        {error && (
          <p role="alert" className="mx-auto mt-3 max-w-[60ch] text-center text-[14px] font-medium text-[#B8391A]">
            {error}
          </p>
        )}
      </section>

      <GlobeSection />
      <PlatformsSection onRunBoth={() => start("two_platforms")} busy={starting} />
      <AgentsBand />
      <CausesFolder />

      <section aria-labelledby="close-h" className="dots-dark px-4 pb-10 pt-24 text-[#F4F4F1] sm:px-6 sm:pt-32">
        <div className="mx-auto max-w-[1100px]">
          <h2 id="close-h" className="max-w-[16ch] font-serif text-[46px] font-normal leading-[0.98] tracking-[-0.02em] sm:text-[88px]">
            Other tools show where. Klinto finds why.
          </h2>
          <p className="mt-6 max-w-[54ch] text-[16px] leading-relaxed text-[#B9B9B4]">
            Every run is scored against the cause that was really injected, next to an alert-only baseline. Scores are published
            only from real runs.
          </p>
          <div className="mt-8 flex flex-wrap gap-3">
            <button
              type="button"
              onClick={() => start()}
              disabled={starting}
              title={DEMO_NOTE}
              className="glow-btn glow-warm h-12 px-6 text-[15px] font-semibold"
            >
              <span className="glow-text">Run the live demo</span>
              <ArrowRight aria-hidden className="size-4" />
            </button>
            <Link href="/evals" className="glow-btn glow-cool h-12 px-6 text-[15px] font-medium">
              <span className="glow-text">See the evals</span>
            </Link>
          </div>
          <footer className="mt-24 flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-6 text-[13px] text-[#9A9A95]">
            <span className="inline-flex items-center gap-2">
              <Mark size={18} /> Klinto. Simulated data, no real brand or platform.
            </span>
            <span>Every cause is injected, so the right answer is always known.</span>
          </footer>
        </div>
      </section>

      {starting && (
        <div className="fixed inset-0 z-50 grid place-items-center bg-paper/85 backdrop-blur-sm">
          <PlaneLoader
            label={
              startName === "cricket_final" && scenario
                ? `Simulating the ${scenario.jump_to_hour} hours before the trouble starts…`
                : "Simulating the hours before the trouble starts…"
            }
          />
        </div>
      )}
    </div>
  );
}
