"use client";

import type { Map as MaplibreMap } from "maplibre-gl";
import { Maximize, Minimize, Minus, Pause, Play, Plus, RotateCcw, Shuffle } from "lucide-react";
import { useEffect, useState } from "react";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { PlatformShape } from "@/components/platform";
import { scenarioLabel } from "@/lib/agents";
import { type LiveState, PLATFORM_NAME, type Scenario } from "@/lib/api";
import { cn } from "@/lib/utils";

const SPEEDS = [1, 3, 6];

function IconButton({ label, onClick, children, pressed }: { label: string; onClick: () => void; children: React.ReactNode; pressed?: boolean }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      aria-pressed={pressed}
      onClick={onClick}
      className="grid size-9 place-items-center rounded-full text-ink hover:bg-[#F1F1EE]"
    >
      {children}
    </button>
  );
}

/** In the top bar: play and pause, speed, and which scenario to run. */
export function ControlBar({
  live,
  scenarios,
  chosen,
  onChoose,
  onRestart,
  onShuffle,
  onControl,
  busy,
}: {
  live: LiveState | null;
  scenarios: Scenario[];
  chosen: string;
  onChoose: (s: string) => void;
  onRestart: () => void;
  onShuffle: () => void;
  onControl: (body: { paused?: boolean; speed?: number }) => void;
  busy: boolean;
}) {
  const running = live?.run_id != null && !live.finished;
  // Shuffle has its own button; the list holds the named scenarios.
  const picks = scenarios.filter((s) => s.name !== "shuffle");
  return (
    <div className="flex flex-wrap items-center justify-center gap-1 xl:flex-nowrap" role="toolbar" aria-label="Run controls">
      {running && (
        <>
          <IconButton label={live.paused ? "Resume" : "Pause"} onClick={() => onControl({ paused: !live.paused })}>
            {live.paused ? <Play className="size-4" /> : <Pause className="size-4" />}
          </IconButton>
          <div role="group" aria-label="Speed, simulated hours per second" className="flex rounded-full bg-[#F1F1EE] p-0.5">
            {SPEEDS.map((s) => (
              <button
                key={s}
                type="button"
                aria-pressed={live.speed === s}
                onClick={() => onControl({ speed: s })}
                className={cn(
                  "h-8 min-w-11 rounded-full px-2 text-[13px]",
                  live.speed === s ? "bg-ink text-[#F4F4F1]" : "text-ink/75 hover:text-ink",
                )}
              >
                {s}h/s
              </button>
            ))}
          </div>
          <span aria-hidden className="mx-1 h-6 w-px bg-hairline" />
        </>
      )}

      <Select items={Object.fromEntries(picks.map((s) => [s.name, scenarioLabel(s.name)]))} value={chosen} onValueChange={(v) => v && onChoose(v)}>
        <SelectTrigger aria-label="Scenario" className="h-9 min-w-32 rounded-full sm:min-w-40 border-hairline bg-[#F1F1EE]">
          <SelectValue />
        </SelectTrigger>
        <SelectContent alignItemWithTrigger={false} align="end" className="w-auto min-w-(--anchor-width)">
          {picks.map((s) => (
            <SelectItem key={s.name} value={s.name}>
              {scenarioLabel(s.name)}
              {/* Which platforms the scenario runs on, so Minuto's scenario is easy to find. */}
              <span className="ml-auto inline-flex items-center gap-1 pl-4 text-[12px] text-ink/65">
                {(s.platforms ?? ["swiftcart"]).map((p) => (
                  <PlatformShape key={p} platform={p} className="size-2" />
                ))}
                {(s.platforms ?? ["swiftcart"]).map((p) => PLATFORM_NAME[p]).join(" and ")}
              </span>
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <button
        type="button"
        onClick={onRestart}
        disabled={busy}
        className="inline-flex h-9 items-center gap-1.5 rounded-full bg-orange px-3.5 text-[13px] font-semibold text-ink hover:bg-[#FF8148] disabled:opacity-60"
      >
        <RotateCcw aria-hidden className="size-3.5" />
        {running && live.scenario === chosen ? "Restart" : "Run"}
      </button>
      {/* Shuffle explains itself on hover and keyboard focus (a styled tooltip, not the slow title). */}
      <div className="group relative">
        <button
          type="button"
          onClick={onShuffle}
          disabled={busy}
          aria-describedby="shuffle-tip"
          className="inline-flex h-9 items-center gap-1.5 rounded-full bg-sky px-3.5 text-[13px] font-semibold text-ink hover:bg-[#BFE2F8] disabled:opacity-60"
        >
          <Shuffle aria-hidden className="size-3.5" />
          Shuffle
        </button>
        <p
          id="shuffle-tip"
          role="tooltip"
          className="pointer-events-none absolute right-1/2 top-[calc(100%+8px)] translate-x-1/2 xl:right-0 xl:translate-x-0 z-40 w-64 rounded-[8px] bg-ink px-3 py-2 text-[12px] leading-snug text-[#F4F4F1] opacity-0 shadow-[0_6px_18px_rgb(22_22_22/0.18)] group-focus-within:opacity-100 group-hover:opacity-100 motion-safe:transition-opacity motion-safe:duration-150"
        >
          Runs a random problem on a random product. The agents don&apos;t know the cause, and neither do you until you reveal it.
        </p>
      </div>
    </div>
  );
}

/** Bottom right of the map: zoom and fullscreen, square-ish buttons on one white strip. */
/** The floating white strip that holds the map's buttons: lifted off the map so it reads as controls. */
export const toolbar =
  "flex gap-1 rounded-[12px] border border-hairline bg-white p-1 shadow-[0_1px_2px_rgb(22_22_22/0.06),0_6px_18px_rgb(22_22_22/0.10)]";

export function MapControls({ map, fullscreenTarget }: { map: MaplibreMap | null; fullscreenTarget: () => HTMLElement | null }) {
  const [full, setFull] = useState(false);
  useEffect(() => {
    const on = () => setFull(document.fullscreenElement != null);
    document.addEventListener("fullscreenchange", on);
    return () => document.removeEventListener("fullscreenchange", on);
  }, []);
  const btn =
    "grid size-10 place-items-center rounded-[8px] text-ink transition-[background-color,transform] duration-150 hover:bg-[#F1F1EE] motion-safe:active:scale-[0.94]";
  return (
    <div role="toolbar" aria-label="Map controls" className={cn(toolbar, "flex-col sm:flex-row")}>
      <button type="button" aria-label="Zoom out" title="Zoom out" className={btn} onClick={() => map?.zoomOut()}>
        <Minus className="size-4" />
      </button>
      <button type="button" aria-label="Zoom in" title="Zoom in" className={btn} onClick={() => map?.zoomIn()}>
        <Plus className="size-4" />
      </button>
      <button
        type="button"
        aria-label={full ? "Leave full screen" : "Full screen"}
        title={full ? "Leave full screen" : "Full screen"}
        className={btn}
        onClick={() => {
          if (document.fullscreenElement) void document.exitFullscreen();
          else void fullscreenTarget()?.requestFullscreen();
        }}
      >
        {full ? <Minimize className="size-4" /> : <Maximize className="size-4" />}
      </button>
    </div>
  );
}
