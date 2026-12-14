"use client";

// Small pixel-art icons that flicker through a few frames, after the "pixel agent status" reference.
// Each frame is a 5x5 grid; "#" is a lit pixel, "+" a dim one.

import { useEffect, useState } from "react";
import { useReducedMotion } from "@/hooks/use-reduced-motion";

export type PixelKind = "watch" | "think" | "plan" | "write" | "ads" | "ask" | "idle";

const FRAMES: Record<PixelKind, string[][]> = {
  watch: [
    ["..#..", ".#+#.", "#+#+#", ".#+#.", "..#.."],
    ["..+..", ".+#+.", "+###+", ".+#+.", "..+.."],
    [".....", "..#..", ".###.", "..#..", "....."],
    ["..+..", ".+#+.", "+###+", ".+#+.", "..+.."],
  ],
  think: [
    [".....", "..#..", ".###.", "..#..", "....."],
    ["..#..", "..#..", "#####", "..#..", "..#.."],
    ["#...#", ".#+#.", "..#..", ".#+#.", "#...#"],
    ["..#..", "..#..", "#####", "..#..", "..#.."],
  ],
  plan: [
    [".....", ".....", ".....", "#....", "###.."],
    [".....", ".....", "#....", "##...", "####."],
    [".....", "#....", "##...", "###..", "#####"],
    [".....", ".....", "#....", "##...", "####."],
  ],
  write: [
    ["###..", ".....", "#....", ".....", "....."],
    ["####.", ".....", "##...", ".....", "#...."],
    ["#####", ".....", "###..", ".....", "##..."],
    ["#####", ".....", "####.", ".....", "###.."],
  ],
  ads: [
    [".....", "#.#..", "#.#..", "#.#..", "....."],
    [".....", "#.#..", "#.#..", "#.#..", "....."],
    [".....", "+.+..", "+.+..", "+.+..", "....."],
  ],
  ask: [
    [".###.", "#...#", "...#.", "..#..", "..#.."],
    [".###.", "#...#", "...#.", "..#..", "....."],
  ],
  idle: [[".....", ".....", "..+..", ".....", "....."]],
};

export function PixelIcon({ kind, color, active = true, size = 16 }: { kind: PixelKind; color: string; active?: boolean; size?: number }) {
  const reduced = useReducedMotion();
  const frames = FRAMES[kind];
  const [i, setI] = useState(0);

  useEffect(() => {
    if (!active || reduced || frames.length < 2) return;
    const id = setInterval(() => setI((n) => (n + 1) % frames.length), 220);
    return () => clearInterval(id);
  }, [active, reduced, frames.length]);

  const frame = frames[active ? i % frames.length : 0];
  const px = size / 5;
  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden className="shrink-0" shapeRendering="crispEdges">
      {frame.flatMap((row, y) =>
        [...row].map((c, x) =>
          c === "." ? null : (
            <rect key={`${x}-${y}`} x={x * px} y={y * px} width={px} height={px} fill={color} opacity={c === "#" ? 1 : 0.4} />
          ),
        ),
      )}
    </svg>
  );
}
