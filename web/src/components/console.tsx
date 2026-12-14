"use client";

// The live console, kept quiet: a top bar (logo, views, run controls), the map below it, one status
// line on the map, and everything else behind a click. Agents, Log, Sales and a clicked store open
// one white drawer beside the map (the map shrinks to make room, it is never covered). Views pour
// down from the nav, and a case drawer comes in from the right. URL state: ?panel=agents|log|sales|ask|store
// (&store=<id>), ?view=cases|insights|ads, ?case=<id>, ?run=<id>, and on runs with two platforms
// ?platform=swiftcart|minuto (the filter for the map and the case views). With no run to show, it
// goes back to the front page.

import type { Map as MaplibreMap } from "maplibre-gl";
import { Bot, MessageCircle, ScrollText, Shuffle, TrendingUp, X } from "lucide-react";
import { toolbar } from "@/components/control-bar";
import dynamic from "next/dynamic";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { AdsView } from "@/components/ads-view";
import { AgentList, LogList } from "@/components/agent-list";
import { CaseBoard } from "@/components/case-board";
import { AskBox } from "@/components/ask-box";
import { CaseDrawer } from "@/components/case-drawer";
import { DrawerHandle } from "@/components/drawer-handle";
import { ControlBar, MapControls } from "@/components/control-bar";
import { GlassNav, type View } from "@/components/glass-nav";
import { InsightsView } from "@/components/insights-view";
import { Mark } from "@/components/mark";
import { SalesPane } from "@/components/sales-pane";
import { StorePane } from "@/components/store-pane";
import { PlaneLoader } from "@/components/plane-loader";
import { PlatformFilter, PlatformTag, type PlatformFilterValue } from "@/components/platform";
import { AGENTS, type AgentId, scenarioLabel } from "@/lib/agents";
import {
  type Activity,
  type AgentCount,
  getJSON,
  type LiveState,
  multiPlatform,
  type Overview,
  PLATFORM_NAME,
  type PlatformCode,
  type PulseRow,
  postJSON,
  type Scenario,
  shortDate,
  type Store,
  time,
} from "@/lib/api";
import { prefersReducedMotion } from "@/hooks/use-reduced-motion";
import { genie } from "@/lib/genie";
import { useApi, useLive } from "@/lib/live";
import { cn } from "@/lib/utils";
import Link from "next/link";

const NightMap = dynamic(() => import("@/components/night-map"), {
  ssr: false,
  loading: () => <div className="h-full w-full bg-paper" aria-hidden />,
});

const VIEW_TITLE: Record<Exclude<View, "map">, string> = {
  cases: "Cases",
  insights: "Insights",
  ads: "Ads",
};
type Panel = "agents" | "log" | "sales" | "ask" | "store";
const PANEL_TITLE: Record<Exclude<Panel, "store">, string> = {
  agents: "Agents",
  log: "Log",
  sales: "Sales",
  ask: "Ask Klinto",
};
const PANEL_ICON: Record<Exclude<Panel, "store">, typeof X> = { agents: Bot, log: ScrollText, sales: TrendingUp, ask: MessageCircle };
const PANEL_BUTTON: Record<Exclude<Panel, "store">, string> = {
  agents: "Agents",
  log: "Log",
  sales: "Sales",
  ask: "Ask",
};
/** Drawer beside the map (md and up) or below it (phones). */
function useWide() {
  return useSyncExternalStore(
    (cb) => {
      const m = window.matchMedia("(min-width: 768px)");
      m.addEventListener("change", cb);
      return () => m.removeEventListener("change", cb);
    },
    () => window.matchMedia("(min-width: 768px)").matches,
    () => true,
  );
}

const ACTIVE = new Set(["open", "investigating", "awaiting_approval", "resolving"]);

/** Who is approving. Sign-in comes later (Clerk); until then the name is asked once and kept. */
function approverName(): string | null {
  const saved = window.localStorage.getItem("klinto-approver");
  if (saved) return saved;
  const name = window.prompt("Your name, for the approval log:")?.trim();
  if (!name) return null;
  window.localStorage.setItem("klinto-approver", name);
  return name;
}

// The platform card's tooltip: on hover and keyboard focus, like Shuffle's.
const platformTip =
  "pointer-events-none absolute right-0 top-[calc(100%+8px)] z-40 w-64 rounded-[8px] bg-ink px-3 py-2 text-[12px] leading-snug text-[#F4F4F1] opacity-0 shadow-[0_6px_18px_rgb(22_22_22/0.18)] group-focus-within:opacity-100 group-hover:opacity-100 motion-safe:transition-opacity motion-safe:duration-150";

export function Console() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const { live, runId: latestRunId, connected, refresh } = useLive();

  const view = (["cases", "insights", "ads"].includes(params.get("view") ?? "") ? params.get("view") : "map") as View;
  const caseId = Number(params.get("case")) || null;
  const panel = (
    ["agents", "log", "sales", "ask", "store"].includes(params.get("panel") ?? "") ? params.get("panel") : null
  ) as Panel | null;
  const storeId = Number(params.get("store")) || null;
  const runParam = Number(params.get("run")) || null;
  const runId = runParam ?? live?.run_id ?? null;

  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  // The dropdown shows the run on screen until a person picks another scenario.
  const [picked, setPicked] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [map, setMap] = useState<MaplibreMap | null>(null);
  const [flyIn] = useState(true);
  const drawer = useRef<HTMLElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const side = useRef<HTMLElement>(null);
  const wide = useWide();
  // The drawer's size from the slider: width beside the map, height below it; null is the default.
  const [drawerW, setDrawerW] = useState<number | null>(null);
  const [drawerH, setDrawerH] = useState<number | null>(null);

  // URL state changes in the browser only (Next syncs useSearchParams with replaceState). Going through
  // router.replace asked the server for every click, and a filter change could hang waiting for it.
  const setParams = useCallback(
    (next: Record<string, string | null>) => {
      const q = new URLSearchParams(window.location.search);
      for (const [k, v] of Object.entries(next)) {
        if (v == null) q.delete(k);
        else q.set(k, v);
      }
      const s = q.toString();
      window.history.replaceState(null, "", s ? `${pathname}?${s}` : pathname);
    },
    [pathname],
  );

  useEffect(() => {
    getJSON<Scenario[]>("/api/scenarios")
      .then(setScenarios)
      .catch(() => setError("Can't reach the Klinto API on port 8000. Start it, then reload."));
  }, []);

  // The case drawer genies into its card on the board when the board is open (the panel's shape
  // squeezes in; its text fades where it stands), otherwise it slides back out to the right.
  const closing = useRef(false);
  const closeCase = useCallback(async () => {
    if (!caseId || closing.current) return;
    closing.current = true;
    const el = drawer.current;
    const card = document.querySelector(`[data-case-card="${caseId}"]`);
    const seen = card?.getBoundingClientRect();
    const onScreen = seen && seen.width > 0 && seen.bottom > 0 && seen.top < window.innerHeight;
    if (el && onScreen) {
      await genie(el, card);
    } else if (el) {
      const still = prefersReducedMotion();
      await el
        .animate(
          still
            ? [{ opacity: 1 }, { opacity: 0 }]
            : [
                { transform: "translateX(0)", opacity: 1 },
                { transform: "translateX(48px)", opacity: 0 },
              ],
          {
            duration: still ? 120 : 220,
            easing: "cubic-bezier(0.4, 0, 1, 1)",
            fill: "forwards",
          },
        )
        .finished.catch(() => {});
    }
    setParams({ case: null });
    closing.current = false;
  }, [caseId, setParams]);

  // When the drawer opens or closes the map changes size; zoom with it so the same stretch of city
  // stays in view instead of being cropped (and back in when it closes).
  const mapBox = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = mapBox.current;
    if (!el || !map) return;
    let last = { w: el.clientWidth, h: el.clientHeight };
    let goal: number | null = null; // where the last zoom was heading, so quick toggles don't drift
    const ro = new ResizeObserver(() => {
      const now = { w: el.clientWidth, h: el.clientHeight };
      // Follow the side that changed (width beside the drawer, height on phones), so closing undoes opening.
      const wr = now.w / last.w;
      const hr = now.h / last.h;
      const scale = Math.abs(Math.log2(wr)) >= Math.abs(Math.log2(hr)) ? wr : hr;
      // Small steps (a slider drag) add up until they are worth a zoom change.
      if (!now.w || !now.h || !Number.isFinite(scale) || Math.abs(Math.log2(scale)) < 0.05) return;
      last = now;
      map.resize();
      const base = goal != null && map.isMoving() ? goal : map.getZoom();
      goal = base + Math.log2(scale);
      map.easeTo({ zoom: goal, duration: prefersReducedMotion() ? 0 : 350 });
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [map]);

  const closePanel = useCallback(() => setParams({ panel: null, store: null, agent: null }), [setParams]);
  // One drawer at a time: the same button closes it, another button swaps what it shows.
  const togglePanel = (p: Panel) =>
    setParams(panel === p ? { panel: null, store: null, agent: null } : { panel: p, store: null, agent: null });

  // Escape closes the case drawer first, then an open view, then the side drawer.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      if (caseId) void closeCase();
      else if (view !== "map") setParams({ view: null });
      else if (panel) closePanel();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [caseId, view, panel, closeCase, closePanel, setParams]);

  async function start(name = chosen) {
    setPicked(null);
    setStarting(true);
    setError(null);
    try {
      const s = await postJSON<LiveState>("/api/live", {
        scenario: name,
        speed: 1,
      });
      setParams({
        run: s.run_id ? String(s.run_id) : null,
        case: null,
        view: null,
        platform: null,
        store: null,
        panel: panel === "store" ? null : panel,
      });
      refresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setStarting(false);
    }
  }

  async function reveal() {
    try {
      await postJSON("/api/live/reveal", {});
      refresh();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function control(body: { paused?: boolean; speed?: number }) {
    try {
      await postJSON("/api/live/control", body);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function approve(id: number, yes = true) {
    const approver = approverName();
    if (!approver) return;
    // The drafted fix flies into the Communicator's line, then the decision is recorded.
    const src =
      document.querySelector<HTMLElement>(`[data-approve]`) ?? document.querySelector<HTMLElement>(`[data-case-card="${id}"]`);
    if (src && yes) await genie(src, document.querySelector('[data-agent="communicator"]'));
    try {
      await postJSON(`/api/cases/${id}/${yes ? "approve" : "reject"}`, {
        approver,
      });
      refresh();
    } catch (e) {
      setError(`${yes ? "Approval" : "Rejection"} failed: ${(e as Error).message}`);
    }
  }

  const { data } = useApi<Overview>(runId ? `/api/runs/${runId}/overview` : null);
  const { data: pulse } = useApi<PulseRow[]>(runId ? `/api/runs/${runId}/pulse` : null);
  const { data: log } = useApi<Activity[]>(runId && panel === "log" ? `/api/runs/${runId}/log` : null);
  const { data: counts } = useApi<AgentCount[]>(runId && panel === "agents" ? `/api/runs/${runId}/agents` : null);
  const logAgent = (AGENTS.some((a) => a.id === params.get("agent")) ? params.get("agent") : null) as AgentId | null;

  // Nothing to show yet: once the socket and the runs list have answered, go back to the front page.
  useEffect(() => {
    if (runId || !connected) return;
    const t = setTimeout(() => {
      if (!latestRunId) router.replace("/");
      else setParams({ run: String(latestRunId) });
    }, 600);
    return () => clearTimeout(t);
  }, [runId, connected, latestRunId, router, setParams]);

  const onScreen = data?.run.scenario;
  const chosen = picked ?? (onScreen && onScreen !== "shuffle" ? onScreen : "cricket_final");

  if (!runId) return <div className="min-h-dvh bg-paper" />;

  const isLive = live?.run_id === runId && !live.finished;
  const state = !isLive ? "Finished" : live.paused ? "Paused" : "Running";
  const allCases = data?.cases ?? [];
  const allActive = allCases.filter((c) => ACTIVE.has(c.status));

  // Two platforms: the filter narrows the map and the case views. One platform: no filter at all.
  const multi = multiPlatform(data?.run);
  const platforms = (data?.run.platforms ?? []) as PlatformCode[];
  const asked = params.get("platform");
  const platform: PlatformFilterValue = multi && platforms.includes(asked as PlatformCode) ? (asked as PlatformCode) : "all";
  const shown = <T extends { platform: PlatformCode }>(rows: T[]) =>
    platform === "all" ? rows : rows.filter((r) => r.platform === platform);
  const stores = data ? shown(data.stores) : [];
  const storeIds = new Set(stores.map((s) => s.id));
  const cases = shown(allCases);
  const activeCases = shown(allActive);
  const setPlatform = (v: PlatformFilterValue) => setParams({ platform: v === "all" ? null : v });

  // The same product can have a case on each platform: a store shows the ones for its own platform.
  const casesFor = (s: Store) => {
    const skus = new Set([...s.out_skus, ...s.failing_skus, ...s.risk_skus]);
    return activeCases.filter((c) => skus.has(c.sku_code) && (c.platform ?? "swiftcart") === s.platform);
  };
  const selected = panel === "store" ? data?.stores.find((s) => s.id === storeId) : undefined;
  const drawerOpen = panel != null && (panel !== "store" || selected != null);
  const drawerTitle =
    panel === "store" ? (selected ? (multi ? selected.name : selected.area) : "") : panel ? PANEL_TITLE[panel] : "";
  const outCount = data ? data.counts.out + data.counts.failing : 0;

  return (
    <div ref={root} className="flex h-dvh flex-col overflow-hidden bg-paper">
      {/* Top bar: logo, the views, and the run controls. */}
      <header className="relative z-30 grid shrink-0 grid-cols-[auto_minmax(0,1fr)] items-center gap-x-3 gap-y-2 border-b border-hairline bg-white px-4 py-2.5 xl:grid-cols-[auto_minmax(0,1fr)_auto]">
        <h1>
          <Link
            href="/"
            className="pill-dark inline-flex h-9 items-center gap-2 rounded-full px-2.5 sm:pl-3 sm:pr-4"
          >
            <Mark size={20} />
            <span className="hidden font-serif text-[19px] leading-none sm:inline">Klinto</span>
            <span className="sr-only sm:hidden">Klinto</span>
            <span className="hidden text-[13px] text-[#B9B9B4] 2xl:inline"> Bengaluru dark stores</span>
            <span className="sr-only">, front page</span>
          </Link>
        </h1>
        <div className="flex min-w-0 justify-end xl:justify-center">
          <GlassNav view={view} onView={(v) => setParams({ view: v === "map" ? null : v })} activeCases={allActive.length} />
        </div>
        <div className="col-span-2 justify-self-center xl:col-span-1 xl:justify-self-end">
          <ControlBar
            live={live}
            scenarios={scenarios}
            chosen={chosen}
            onChoose={setPicked}
            onRestart={() => start()}
            onShuffle={() => start("shuffle")}
            onControl={control}
            busy={starting}
          />
        </div>
      </header>

      {/* The map, and beside it (below it on phones) the one drawer. */}
      <div className="flex min-h-0 flex-1 flex-col md:flex-row">
        <div
          ref={mapBox}
          className="console-map relative min-h-0 flex-1"
          role="region"
          aria-label={
            multi
              ? "Map of Bengaluru dark stores. Column height is how full each store's shelves are. Round markers are SwiftCart stores, square markers Minuto stores."
              : "Map of Bengaluru dark stores. Column height is how full each store's shelves are."
          }
        >
          {data && (
            <NightMap
              stores={stores}
              warehouses={
                platform === "all" ? data.warehouses : data.warehouses.filter((w) => !w.platform || w.platform === platform)
              }
              trucks={data.trucks.filter((t) => storeIds.has(t.store_id))}
              onSelectStore={(s) => setParams({ panel: "store", store: String(s.id) })}
              onClickEmpty={closePanel}
              onMap={setMap}
              flyIn={flyIn}
              multi={multi}
            />
          )}
          <ul className="sr-only">
            {stores
              .filter((s) => s.status !== "fine")
              .map((s) => (
                <li key={s.id}>
                  {multi ? s.name : s.area}: {s.status.replace("_", " ")}
                </li>
              ))}
          </ul>

          {data && (
            <>
              {/* Every overlay sits 16px in from the map's edges. */}
              <p className="absolute left-4 top-4 z-10 max-w-[calc(100%-32px)] rounded-[8px] border border-hairline bg-white px-3 py-1.5 text-[13px]">
                <span className="sr-only">Simulated time </span>
                {time(data.run.sim_now)} · {shortDate(data.run.sim_now)} · {outCount} out of stock · {data.counts.at_risk} at risk
                {state !== "Running" && ` · ${state.toLowerCase()}`}
                {!connected && " · reconnecting"}
              </p>
              {/* A shuffled run keeps its problem hidden until a person asks (or the run ends). */}
              {live?.scenario === "shuffle" && live.run_id === runId && (
                <div className="absolute left-4 top-[56px] z-10 flex max-w-[min(440px,calc(100%-32px))] items-start gap-2 rounded-[8px] border border-hairline bg-white px-3 py-1.5 text-[13px]">
                  <Shuffle aria-hidden className="mt-[3px] size-3.5 shrink-0" />
                  {live.answer ? (
                    <p role="status">{live.answer}</p>
                  ) : (
                    <p>
                      Shuffled: the problem is hidden.{" "}
                      <button type="button" onClick={reveal} className="font-semibold underline underline-offset-2 hover:no-underline">
                        Reveal the answer
                      </button>
                    </p>
                  )}
                </div>
              )}
              {multi ? (
                <div className="group absolute right-4 top-[60px] z-10 rounded-[8px] border border-hairline bg-white px-3 py-2 sm:top-4">
                  <PlatformFilter
                    value={platform}
                    onChange={setPlatform}
                    platforms={platforms}
                    legend="Stores and cases from"
                    hideLegend
                  />
                  <p id="platform-tip" role="tooltip" className={platformTip}>
                    This run has stores on SwiftCart and Minuto. Pick one to see only its stores and cases; All shows both.
                  </p>
                </div>
              ) : (
                data && (
                  // One-platform runs: say so, and offer the scenario that adds the second platform.
                  <div className="group absolute right-4 top-[60px] z-10 flex items-center gap-3 rounded-[8px] border border-hairline bg-white py-1.5 pl-3 pr-1.5 text-[13px] sm:top-4">
                    <PlatformTag platform={platforms[0] ?? "swiftcart"} name={`${PLATFORM_NAME[platforms[0] ?? "swiftcart"]} only`} />
                    <button
                      type="button"
                      onClick={() => start("two_platforms")}
                      disabled={starting}
                      aria-describedby="platform-tip"
                      className="h-8 rounded-full bg-sky px-3 font-medium text-ink hover:bg-[#93CDF1] disabled:opacity-60"
                    >
                      Run with Minuto too
                    </button>
                    <p id="platform-tip" role="tooltip" className={platformTip}>
                      {scenarioLabel(data.run.scenario)} runs on {PLATFORM_NAME[platforms[0] ?? "swiftcart"]} only, so this run has no Minuto
                      stores. The button starts a new run of Two platforms, with SwiftCart and Minuto side by side.
                    </p>
                  </div>
                )
              )}
              <div className={cn("absolute bottom-4 left-4 z-10", toolbar)} role="group" aria-label="Open a drawer">
                {(["agents", "log", "sales", "ask"] as const).map((p) => {
                  const Icon = PANEL_ICON[p];
                  const on = panel === p;
                  return (
                    <button
                      key={p}
                      type="button"
                      aria-expanded={on}
                      aria-controls="live-drawer"
                      onClick={() => togglePanel(p)}
                      className={cn(
                        "group inline-flex h-10 items-center gap-2 rounded-[8px] px-2.5 text-[14px] font-medium transition-[background-color,color,transform] duration-150 motion-safe:active:scale-[0.96] sm:pl-1.5 sm:pr-3",
                        on ? "bg-ink text-[#F4F4F1]" : "text-ink hover:bg-[#F1F1EE]",
                      )}
                    >
                      <span
                        aria-hidden
                        className={cn(
                          "hidden size-7 place-items-center rounded-[6px] transition-colors sm:grid",
                          on ? "bg-white/15" : p === "ask" ? "bg-sky" : "bg-paper group-hover:bg-white",
                        )}
                      >
                        <Icon className="size-4" strokeWidth={2} />
                      </span>
                      {PANEL_BUTTON[p]}
                    </button>
                  );
                })}
              </div>
              <div className="absolute bottom-4 right-4 z-10">
                <MapControls map={map} fullscreenTarget={() => root.current} />
              </div>
            </>
          )}
        </div>

        {data && drawerOpen && (
          <aside
            ref={side}
            id="live-drawer"
            aria-labelledby="drawer-title"
            className="relative flex h-[52%] max-h-[calc(100%-140px)] min-h-[140px] shrink-0 flex-col border-t border-hairline bg-white md:h-auto md:max-h-none md:min-h-0 md:w-[380px] md:min-w-[300px] md:max-w-[calc(100%-320px)] md:border-l md:border-t-0"
            style={wide ? (drawerW ? { width: drawerW } : undefined) : drawerH ? { height: drawerH } : undefined}
          >
            <DrawerHandle wide={wide} drawer={side} onSize={(px) => (wide ? setDrawerW(px) : setDrawerH(px))} />
            <div className="flex shrink-0 items-center justify-between gap-3 border-b border-hairline py-3 pl-4 pr-3">
              <h2 id="drawer-title" className="min-w-0 truncate font-serif text-[24px] leading-none tracking-tight">
                {drawerTitle}
              </h2>
              <button
                type="button"
                onClick={closePanel}
                className="grid size-9 shrink-0 place-items-center rounded-[8px] hover:bg-[#F1F1EE]"
                aria-label={`Close ${drawerTitle}`}
              >
                <X className="size-4" />
              </button>
            </div>
            {panel === "ask" && runId != null && <AskBox key={runId} runId={runId} className="min-h-0 flex-1 p-4" />}
            {panel !== "ask" && (
              <div className="min-h-0 flex-1 overflow-y-auto p-4" tabIndex={0}>
                {panel === "agents" && (
                  <AgentList
                    lines={data.agent_lines ?? []}
                    counts={counts}
                    cases={allCases}
                    onShowLog={(a) => setParams({ panel: "log", agent: a })}
                    watching={data.stores.length}
                    running={isLive && !live.paused}
                    paused={isLive && live.paused}
                    latestTs={data.run.sim_now}
                    waitingApproval={allCases.filter((c) => c.status === "awaiting_approval").length}
                  />
                )}
                {panel === "log" && <LogList entries={log} only={logAgent} onOnly={(a) => setParams({ agent: a })} />}
                {panel === "sales" && <SalesPane rows={pulse ?? []} />}
                {panel === "store" && selected && (
                  <StorePane
                    store={selected}
                    cases={casesFor(selected)}
                    truck={data.trucks.find((t) => t.store_id === selected.id)}
                    multi={multi}
                    onOpenCase={(id) => setParams({ case: String(id) })}
                  />
                )}
              </div>
            )}
          </aside>
        )}
      </div>

      {error && (
        <p role="alert" className="card fixed bottom-4 left-1/2 z-50 -translate-x-1/2 rounded-full px-4 py-2 text-[14px]">
          {error}
          <button type="button" className="ml-3 underline" onClick={() => setError(null)}>
            Dismiss
          </button>
        </p>
      )}

      {starting && (
        <div className="fixed inset-0 z-50 grid place-items-center bg-paper/85 backdrop-blur-sm">
          <PlaneLoader label="Starting a fresh run and simulating the hours before the trouble…" />
        </div>
      )}

      {view !== "map" && data && runId && (
        <>
          <button
            type="button"
            aria-label="Close the panel"
            tabIndex={-1}
            className="fixed inset-0 z-20 cursor-default bg-ink/25"
            onClick={() => setParams({ view: null })}
          />
          <section
            key={view}
            aria-labelledby="sheet-title"
            className="card sheet pour fixed inset-x-2 bottom-2 top-2 z-30 overflow-y-auto rounded-[24px] p-4 sm:p-6 xl:inset-x-auto xl:bottom-auto xl:left-1/2 xl:top-[72px] xl:max-h-[calc(100dvh-96px)] xl:w-[min(1180px,calc(100vw-48px))] xl:-translate-x-1/2"
          >
            <div className="mb-4 flex flex-wrap items-center justify-between gap-x-4 gap-y-3">
              <h2 id="sheet-title" className="font-serif text-[34px] leading-none tracking-tight">
                {VIEW_TITLE[view]}
              </h2>
              {view === "cases" && multi && (
                <div className="order-last w-full sm:order-none sm:ml-auto sm:w-auto">
                  <PlatformFilter value={platform} onChange={setPlatform} platforms={platforms} legend="Cases from" hideLegend />
                </div>
              )}
              <button
                type="button"
                onClick={() => setParams({ view: null })}
                className="grid size-9 place-items-center rounded-full bg-[#F1F1EE] hover:bg-[#E4E4E1]"
                aria-label={`Close ${VIEW_TITLE[view]}`}
              >
                <X className="size-4" />
              </button>
            </div>
            {view === "cases" && (
              <>
                <p className="-mt-2 mb-4 text-[14px] text-muted-foreground">
                  Cards move along as the agents work a case. Drag a card from Needs approval to Fix in progress to approve it, or
                  open it and press Approve.
                </p>
                <CaseBoard
                  cases={cases}
                  onOpen={(id) => setParams({ case: String(id) })}
                  onApprove={approve}
                  showPlatform={multi}
                />
              </>
            )}
            {view === "insights" && <InsightsView runId={runId} overview={data} pulse={pulse ?? []} />}
            {view === "ads" && <AdsView runId={runId} />}
          </section>
        </>
      )}

      {caseId && <CaseDrawer key={caseId} ref={drawer} id={caseId} onClose={closeCase} onApprove={approve} multi={multi} />}
    </div>
  );
}
