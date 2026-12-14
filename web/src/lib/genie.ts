// A genie-minimize: the panel's shape is cut into horizontal strips that squeeze into a target,
// the strips nearest the target leaving first. The panel's own content fades where it stands
// while the shape takes off, so no text is ever stretched or dragged across the page (cloning the
// content into the strips smeared it over whatever sat underneath). Web Animations API; a plain
// fade when the person prefers reduced motion.

import { prefersReducedMotion } from "@/hooks/use-reduced-motion";

const STRIPS = 56; // thin strips, so the bent outline reads as one smooth funnel
const DURATION = 540;
const STAGGER = 170;

export function genie(el: HTMLElement, target: Element | null): Promise<void> {
  const from = el.getBoundingClientRect();
  const to = target?.getBoundingClientRect();
  const fade = () =>
    el.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 180, fill: "forwards" }).finished.then(() => {});
  if (!to || to.width === 0 || prefersReducedMotion() || from.width === 0) return fade();

  const look = getComputedStyle(el);
  const radius = parseFloat(look.borderTopLeftRadius) || 0;
  const fill = look.backgroundColor && look.backgroundColor !== "rgba(0, 0, 0, 0)" ? look.backgroundColor : "#ffffff";

  const layer = document.createElement("div");
  layer.setAttribute("aria-hidden", "true");
  // One hairline drawn around the union of the strips, so there are no seams between them.
  Object.assign(layer.style, {
    position: "fixed",
    inset: "0",
    pointerEvents: "none",
    zIndex: "80",
    filter: "drop-shadow(0 0 0.6px rgb(22 22 22 / 0.45)) drop-shadow(0 6px 14px rgb(22 22 22 / 0.08))",
  });
  document.body.appendChild(layer);

  const band = from.height / STRIPS;
  const targetBand = to.height / STRIPS;
  const sx = to.width / from.width;
  const sy = to.height / from.height;
  const targetBelow = to.top + to.height / 2 > from.top + from.height / 2;
  const cFrom = from.left + from.width / 2;
  const cTo = to.left + to.width / 2;
  const midScale = (1 + sx) / 2;

  const animations: Animation[] = [];
  for (let i = 0; i < STRIPS; i++) {
    const strip = document.createElement("div");
    const first = i === 0;
    const last = i === STRIPS - 1;
    Object.assign(strip.style, {
      position: "fixed",
      left: `${from.left}px`,
      top: `${from.top + i * band}px`,
      width: `${from.width}px`,
      // Strips at different points of their flight drift apart; each one reaches down under the
      // next (painted over it), which closes the gaps. The last keeps the panel's bottom edge.
      height: `${last ? band : band * 4}px`,
      background: fill,
      borderRadius: first ? `${radius}px ${radius}px 0 0` : last ? `0 0 ${radius}px ${radius}px` : "0",
      boxSizing: "border-box",
      transformOrigin: "0 0",
      willChange: "transform, opacity",
    });
    layer.appendChild(strip);

    // Every strip lands on its own band of the target; the stagger between strips bends the shape.
    const dy = to.top + i * targetBand - (from.top + i * band);
    const end = `translate(${to.left - from.left}px, ${dy}px) scale(${sx}, ${sy})`;
    const midX = cFrom + 0.45 * (cTo - cFrom) - from.left - (from.width * midScale) / 2;
    // Height and position travel by the same fraction, so neighbouring strips keep tiling with no gaps;
    // the vertical move lags the horizontal squeeze, which is what gives the funnel its shape.
    const v = 0.2;
    const mid = `translate(${midX}px, ${v * dy}px) scale(${midScale}, ${1 + v * (sy - 1)})`;
    const order = targetBelow ? STRIPS - 1 - i : i;
    animations.push(
      strip.animate(
        [
          { transform: "translate(0px, 0px) scale(1, 1)", opacity: 0 },
          { transform: "translate(0px, 0px) scale(1, 1)", opacity: 1, offset: 0.12 },
          { transform: mid, opacity: 1, offset: 0.5 },
          { transform: end, opacity: 0 },
        ],
        { duration: DURATION, delay: (order / STRIPS) * STAGGER, easing: "cubic-bezier(0.55, 0, 0.3, 1)", fill: "both" },
      ),
    );
  }

  // The real panel's content fades out on the spot while the blank shape fades in over it.
  el.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 140, easing: "ease-out", fill: "forwards" });
  return Promise.all(animations.map((a) => a.finished.catch(() => {}))).then(() => {
    layer.remove();
  });
}
