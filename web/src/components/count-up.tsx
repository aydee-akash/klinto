"use client";

import { useEffect, useRef, useState } from "react";
import { prefersReducedMotion } from "@/hooks/use-reduced-motion";

/** A number that ticks to its new value instead of jumping. */
export function CountUp({
  value,
  start,
  format = (n) => n.toLocaleString("en-IN"),
}: {
  value: number;
  /** Where to tick up from on first show (say 0); by default it starts at the value. */
  start?: number;
  format?: (n: number) => string;
}) {
  const [shown, setShown] = useState(start ?? value);
  const from = useRef(start ?? value);

  useEffect(() => {
    const begin = from.current;
    if (begin === value || prefersReducedMotion()) {
      from.current = value;
      setShown(value);
      return;
    }
    const t0 = performance.now();
    let raf = 0;
    const step = (t: number) => {
      const k = Math.min(1, (t - t0) / 700);
      const eased = 1 - (1 - k) ** 3;
      const v = begin + (value - begin) * eased;
      from.current = v;
      setShown(v);
      if (k < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [value]);

  return <>{format(Math.round(shown))}</>;
}
