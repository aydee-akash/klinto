"use client";

// A feed, newest on top, after the Velora / 21st.dev animated-list references but without their
// loop. When the list first appears, the top entries fill in one after another (once, never again);
// after that, only entries that arrive spring in while the rest glide down to make room.
// Reduced motion: no movement at all.

import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import { useState } from "react";

const SPRING = { type: "spring", stiffness: 420, damping: 32, mass: 0.8 } as const;
const FILL_STEP = 0.06; // seconds between entries while the list fills
const FILL_MAX = 10; // entries below this are on screen already, no need to make anyone wait

export function AnimatedList<T>({
  items,
  getKey,
  children,
  className,
  itemClassName,
  ...rest
}: {
  items: T[];
  getKey: (item: T) => string | number;
  children: (item: T) => React.ReactNode;
  className?: string;
  itemClassName?: string;
} & Omit<React.HTMLAttributes<HTMLOListElement>, "children">) {
  const reduced = useReducedMotion();
  // What was there on first render fills in; anything later is an arrival.
  const [initial] = useState(() => new Set(items.map(getKey)));
  return (
    <ol className={className} {...rest}>
      <AnimatePresence>
        {items.map((item, i) => {
          const key = getKey(item);
          const filling = initial.has(key);
          const animateIn = !reduced && (!filling || i < FILL_MAX);
          return (
            <motion.li
              key={key}
              className={itemClassName}
              layout={reduced ? false : "position"}
              transition={SPRING}
              initial={animateIn ? { opacity: 0, y: -14, scale: 0.96 } : false}
              animate={{ opacity: 1, y: 0, scale: 1, transition: { ...SPRING, delay: filling ? i * FILL_STEP : 0 } }}
            >
              {children(item)}
            </motion.li>
          );
        })}
      </AnimatePresence>
    </ol>
  );
}
