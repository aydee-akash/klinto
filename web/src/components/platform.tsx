"use client";

// Platforms are told apart by shape, never colour (colour is kept for stock status): SwiftCart
// stores are round, Minuto stores square, on the map and in every tag, legend and filter.

import { useId } from "react";
import { PLATFORM_NAME, type PlatformCode } from "@/lib/api";
import { cn } from "@/lib/utils";

export type PlatformFilterValue = "all" | PlatformCode;

/** The shape that stands for a platform: a dot for SwiftCart, a square for Minuto. In ink. */
export function PlatformShape({ platform, className }: { platform: PlatformCode; className?: string }) {
  return (
    <svg viewBox="0 0 10 10" aria-hidden className={cn("size-2.5 shrink-0", className)}>
      {platform === "minuto" ? (
        <rect x="1" y="1" width="8" height="8" rx="1.2" fill="currentColor" />
      ) : (
        <circle cx="5" cy="5" r="4.2" fill="currentColor" />
      )}
    </svg>
  );
}

/** Shape plus name, for tags and legends. */
export function PlatformTag({ platform, name, className }: { platform: PlatformCode; name?: string; className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-1.5 whitespace-nowrap", className)}>
      <PlatformShape platform={platform} />
      {name ?? PLATFORM_NAME[platform]}
    </span>
  );
}

/**
 * All, SwiftCart or Minuto, as native radios styled like the speed switch (so arrow keys move
 * between them). Only rendered on runs with more than one platform.
 */
export function PlatformFilter({
  value,
  onChange,
  platforms,
  legend,
  hideLegend = false,
  className,
}: {
  value: PlatformFilterValue;
  onChange: (v: PlatformFilterValue) => void;
  platforms: PlatformCode[];
  legend: string;
  hideLegend?: boolean;
  className?: string;
}) {
  const name = useId();
  const options: { value: PlatformFilterValue; label: string }[] = [
    { value: "all", label: "All" },
    ...platforms.map((p) => ({ value: p, label: PLATFORM_NAME[p] })),
  ];
  return (
    <fieldset className={className}>
      <legend className={hideLegend ? "sr-only" : "mb-1.5 text-[12px] text-muted-foreground"}>{legend}</legend>
      <div className="flex w-fit rounded-full bg-[#F1F1EE] p-0.5">
        {options.map((o) => (
          <label
            key={o.value}
            className={cn(
              "inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-full px-3 text-[13px] has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-ring",
              value === o.value ? "bg-ink text-[#F4F4F1]" : "text-ink/75 hover:text-ink",
            )}
          >
            <input
              type="radio"
              name={name}
              value={o.value}
              checked={value === o.value}
              onChange={() => onChange(o.value)}
              className="sr-only"
            />
            {o.value !== "all" && <PlatformShape platform={o.value} />}
            {o.label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}
