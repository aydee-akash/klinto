"use client";

// The slider between the map and the drawer: drag it to give the drawer more or less room (the map
// takes the rest and zooms to match). On desktop it is the drawer's left edge, on phones its top
// edge. A window splitter for assistive tech: focusable, arrow keys move it, Home and End go to the
// limits, Enter or a double-click puts it back to the default size.

import { useEffect, useState } from "react";
import { cn } from "@/lib/utils";

const STEP = 24;
const KEEP_MAP = { wide: 320, tall: 140 }; // the map never gets smaller than this
const MIN = { wide: 300, tall: 140 };

export function DrawerHandle({
  wide,
  drawer,
  onSize,
}: {
  /** Drawer beside the map (resize its width) rather than below it (resize its height). */
  wide: boolean;
  drawer: React.RefObject<HTMLElement | null>;
  /** New size in px, or null for the default. */
  onSize: (px: number | null) => void;
}) {
  const [now, setNow] = useState(0);
  const [range, setRange] = useState({ min: 0, max: 0 });
  const [dragging, setDragging] = useState(false);
  const axis = wide ? "wide" : "tall";

  // Keep the current size and the limits for the separator's value (the window can change too).
  useEffect(() => {
    const el = drawer.current;
    const row = el?.parentElement;
    if (!el || !row) return;
    const measure = () => {
      const total = wide ? row.clientWidth : row.clientHeight;
      setNow(Math.round(wide ? el.offsetWidth : el.offsetHeight));
      setRange({ min: MIN[axis], max: Math.max(MIN[axis], total - KEEP_MAP[axis]) });
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    ro.observe(row);
    return () => ro.disconnect();
  }, [drawer, wide, axis]);

  const clamp = (px: number) => Math.round(Math.min(range.max, Math.max(range.min, px)));

  function onPointerDown(e: React.PointerEvent<HTMLDivElement>) {
    const el = drawer.current;
    if (!el || e.button !== 0) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    setDragging(true);
    const box = el.getBoundingClientRect();
    const move = (ev: PointerEvent) => onSize(clamp(wide ? box.right - ev.clientX : box.bottom - ev.clientY));
    const up = () => {
      setDragging(false);
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      document.body.style.removeProperty("cursor");
      document.body.style.removeProperty("user-select");
    };
    document.body.style.cursor = wide ? "col-resize" : "row-resize";
    document.body.style.userSelect = "none";
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  }

  function onKeyDown(e: React.KeyboardEvent) {
    // The handle sits on the drawer's leading edge: left (or up) makes the drawer bigger.
    const grow = wide ? "ArrowLeft" : "ArrowUp";
    const shrink = wide ? "ArrowRight" : "ArrowDown";
    let next: number | null | undefined;
    if (e.key === grow) next = clamp(now + STEP);
    else if (e.key === shrink) next = clamp(now - STEP);
    else if (e.key === "Home") next = range.min;
    else if (e.key === "End") next = range.max;
    else if (e.key === "Enter") next = null;
    if (next === undefined) return;
    e.preventDefault();
    onSize(next);
  }

  return (
    <div
      role="separator"
      tabIndex={0}
      aria-orientation={wide ? "vertical" : "horizontal"}
      aria-label="Resize the drawer"
      aria-controls="live-drawer"
      aria-valuemin={range.min}
      aria-valuemax={range.max}
      aria-valuenow={now}
      aria-valuetext={`${now} pixels ${wide ? "wide" : "tall"}`}
      title="Drag to resize. Double-click to reset."
      onPointerDown={onPointerDown}
      onKeyDown={onKeyDown}
      onDoubleClick={() => onSize(null)}
      className={cn(
        "group absolute z-10 grid touch-none place-items-center outline-none",
        wide ? "-left-2 inset-y-0 w-4 cursor-col-resize" : "-top-2 inset-x-0 h-4 cursor-row-resize",
      )}
    >
      {/* The visible grip: a short ink bar that darkens on hover, focus and while dragging. */}
      <span
        aria-hidden
        className={cn(
          "rounded-full bg-ink/20 transition-colors group-hover:bg-ink/50 group-focus-visible:bg-ink group-focus-visible:outline-2 group-focus-visible:outline-offset-2 group-focus-visible:outline-ink",
          wide ? "h-10 w-1" : "h-1 w-10",
          dragging && "bg-ink",
        )}
      />
    </div>
  );
}
