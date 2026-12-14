/*
  From Uiverse.io by AKAspidey01 - https://uiverse.io/AKAspidey01/orange-donkey-78
  MIT License, Copyright (c) AKAspidey01 (Sai Ganesh)

  Adapted: a white pill; the icon block (orange, or quiet grey) grows to fill it on hover and on
  keyboard focus.
*/
"use client";

import type { LucideIcon } from "lucide-react";
import { cn } from "@/lib/utils";

type Props = React.ComponentProps<"button"> & {
  icon: LucideIcon;
  tone?: "orange" | "quiet";
  width?: number;
};

export function SlideButton({ icon: Icon, tone = "orange", width = 192, className, children, ...rest }: Props) {
  return (
    <button
      type="button"
      {...rest}
      style={{ width, ...rest.style }}
      className={cn(
        "group relative h-12 shrink-0 cursor-pointer overflow-hidden rounded-full border border-hairline bg-white text-center text-[16px] font-semibold text-ink shadow-[0_10px_24px_-16px_rgb(0_0_0/0.5)]",
        "disabled:cursor-not-allowed disabled:opacity-50",
        className,
      )}
    >
      <span
        aria-hidden
        className={cn(
          "absolute left-1 top-1 z-10 flex h-10 w-[calc(25%-4px)] items-center justify-center rounded-full duration-500",
          "group-hover:w-[calc(100%-8px)] group-focus-visible:w-[calc(100%-8px)] group-disabled:w-[calc(25%-4px)]",
          tone === "orange" ? "bg-orange" : "bg-[#E4E4E1]",
        )}
      >
        <Icon className="size-5 text-ink" strokeWidth={2.25} />
      </span>
      <span className="block translate-x-5 pr-2">{children}</span>
    </button>
  );
}
