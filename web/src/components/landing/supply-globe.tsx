"use client";

// A slowly turning globe in the page's colours: paper land, light-blue sea, on the dark dotted board.
// When it scrolls into view it flies down to Bengaluru and draws the simulator's real supply chain:
// the Tara Foods DCs in Chennai and Bengaluru, the SwiftCart mother hub, and the 20 dark stores.
// Then it pulls back out and turns again. Reduced motion: a still view of the supply chain.

import { type Map as MaplibreMap, setWorkerUrl, type StyleSpecification } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { useEffect, useRef } from "react";
import { prefersReducedMotion } from "@/hooks/use-reduced-motion";

setWorkerUrl("/maplibre-gl-worker.mjs");

const TILES = "https://tiles.openfreemap.org/planet";

// From sim/config.py: warehouses and the 20 store locations.
const HUB: [number, number] = [77.715, 12.995];
const BLR_DC: [number, number] = [77.518, 13.029];
const MAA_DC: [number, number] = [80.2707, 13.0827];
const STORES: [number, number][] = [
  [77.6245, 12.9352], [77.6412, 12.9719], [77.6474, 12.9116], [77.75, 12.9698], [77.5826, 12.9299],
  [77.5857, 12.9063], [77.6101, 12.9166], [77.7011, 12.9569], [77.6762, 12.926], [77.6602, 12.8452],
  [77.571, 13.0035], [77.556, 12.9915], [77.597, 13.0358], [77.5963, 13.1007], [77.5468, 12.9255],
  [77.5738, 12.9406], [77.687, 12.901], [77.615, 12.998], [77.6262, 12.9767], [77.64, 13.028],
]; // prettier-ignore

/** A curved line between two points, raised to one side, as a list of coordinates. */
function bend(a: [number, number], b: [number, number], lift = 0.18, steps = 40): [number, number][] {
  const [dx, dy] = [b[0] - a[0], b[1] - a[1]];
  const [nx, ny] = [-dy, dx];
  return Array.from({ length: steps + 1 }, (_, i) => {
    const t = i / steps;
    const k = 4 * t * (1 - t) * lift;
    return [a[0] + dx * t + nx * k, a[1] + dy * t + ny * k];
  });
}

const ROUTES: GeoJSON.FeatureCollection = {
  type: "FeatureCollection",
  features: [
    { type: "Feature", properties: { kind: "brand" }, geometry: { type: "LineString", coordinates: bend(MAA_DC, HUB) } },
    { type: "Feature", properties: { kind: "brand" }, geometry: { type: "LineString", coordinates: bend(BLR_DC, HUB, 0.35) } },
    ...STORES.map(
      (s): GeoJSON.Feature => ({ type: "Feature", properties: { kind: "store" }, geometry: { type: "LineString", coordinates: bend(HUB, s, 0.25, 16) } }),
    ),
  ],
};
const POINTS: GeoJSON.FeatureCollection = {
  type: "FeatureCollection",
  features: [
    ...STORES.map((c): GeoJSON.Feature => ({ type: "Feature", properties: { kind: "store" }, geometry: { type: "Point", coordinates: c } })),
    { type: "Feature", properties: { kind: "dc" }, geometry: { type: "Point", coordinates: MAA_DC } },
    { type: "Feature", properties: { kind: "dc" }, geometry: { type: "Point", coordinates: BLR_DC } },
    { type: "Feature", properties: { kind: "hub" }, geometry: { type: "Point", coordinates: HUB } },
  ],
};

const STYLE: StyleSpecification = {
  version: 8,
  projection: { type: "globe" },
  sources: { omt: { type: "vector", url: TILES } },
  sky: { "atmosphere-blend": ["interpolate", ["linear"], ["zoom"], 0, 0.9, 5, 0.3, 7, 0] },
  layers: [
    { id: "land", type: "background", paint: { "background-color": "#EEEEEC" } },
    { id: "water", type: "fill", source: "omt", "source-layer": "water", paint: { "fill-color": "#A9D8F5" } },
    {
      id: "borders",
      type: "line",
      source: "omt",
      "source-layer": "boundary",
      filter: ["==", ["get", "admin_level"], 2],
      paint: { "line-color": "#161616", "line-opacity": 0.18, "line-width": 0.6 },
    },
  ],
};

// Zooms are tuned for a 660 px wide board and shifted for other widths, so the whole globe fits.
const WIDE = { center: [78.5, 16] as [number, number], pitch: 0, bearing: 0 };
const CLOSE = { center: [78.85, 13.05] as [number, number], zoom: 6.7, pitch: 35, bearing: -8 };
const CITY = { center: [77.64, 12.965] as [number, number], zoom: 10.2, pitch: 45, bearing: -16 };

const LABELS: [string, [number, number], string][] = [
  ["Chennai DC", MAA_DC, "translate(-50%, -150%)"],
  ["Bengaluru", [77.63, 12.84], "translate(-50%, 60%)"],
];

export function SupplyGlobe() {
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    let map: MaplibreMap | null = null;
    let raf = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let cancelled = false;
    const reduced = prefersReducedMotion();
    // The tour plays only while the board is on screen: it waits for the reader to scroll to it,
    // and starts over (one second of turning, then the zoom) each time they come back.
    let inView = false;
    let onView: ((on: boolean) => void) | null = null;

    const start = async () => {
      const { Map, Marker } = await import("maplibre-gl");
      if (cancelled) return;
      const fit = Math.log2(Math.max(240, el.clientWidth) / 660);
      // Wide view: the globe fills about four fifths of the board (a globe at zoom z is ~163 * 2^z px across).
      const side = Math.min(el.clientWidth, el.clientHeight || el.clientWidth);
      const wide = { ...WIDE, zoom: Math.log2((0.8 * side) / 163) };
      const close = { ...CLOSE, zoom: CLOSE.zoom + fit };
      const city = { ...CITY, zoom: CITY.zoom + fit };
      map = new Map({
        container: el,
        style: STYLE,
        ...(reduced ? close : wide),
        minZoom: -2,
        interactive: false,
        attributionControl: false, // the credit is printed under the board instead
      });
      const m = map;
      // Place names as small dark pills, shown only when close.
      const labels = LABELS.map(([text, at, shift]) => {
        const tag = document.createElement("span");
        tag.textContent = text;
        tag.className = "rounded-full bg-ink px-2 py-0.5 text-[12px] text-[#F4F4F1] transition-opacity duration-500";
        tag.style.transform = shift;
        tag.style.opacity = reduced ? "1" : "0";
        const holder = document.createElement("div");
        holder.appendChild(tag);
        new Marker({ element: holder }).setLngLat(at).addTo(m);
        return tag;
      });
      const labelsOn = (on: boolean) => labels.forEach((t) => (t.style.opacity = on ? "1" : "0"));
      // From far away, one location pin marks Bengaluru instead of a cluster of dots.
      const pin = document.createElement("div");
      pin.className = "geo-pin";
      pin.innerHTML = `
        <span class="geo-pin-ring"></span><span class="geo-pin-ring geo-pin-ring-late"></span>
        <svg viewBox="0 0 34 44" width="34" height="44" aria-hidden="true">
          <path d="M17 43 C17 43 2 25.5 2 16 A15 15 0 0 1 32 16 C32 25.5 17 43 17 43 Z" fill="#FF6B2C" stroke="#fff" stroke-width="1.5"/>
          <circle cx="17" cy="16" r="6" fill="#fff"/>
        </svg>`;
      pin.style.opacity = reduced ? "0" : "1";
      new Marker({ element: pin, anchor: "bottom" }).setLngLat(HUB).addTo(m);
      m.on("load", () => {
        m.addSource("routes", { type: "geojson", data: ROUTES });
        m.addSource("points", { type: "geojson", data: POINTS });
        m.addLayer({
          id: "routes",
          type: "line",
          source: "routes",
          layout: { "line-cap": "round" },
          paint: {
            "line-color": ["match", ["get", "kind"], "brand", "#FF6B2C", "#2F86D6"],
            "line-width": ["interpolate", ["linear"], ["zoom"], 7, ["match", ["get", "kind"], "brand", 2.5, 0.6], 10, ["match", ["get", "kind"], "brand", 3, 1.8]],
            "line-opacity": 0,
            "line-opacity-transition": { duration: 900 },
          },
        });
        m.addLayer({
          id: "halo",
          type: "circle",
          source: "points",
          filter: ["!=", ["get", "kind"], "store"],
          paint: { "circle-color": "#FF6B2C", "circle-opacity": reduced ? 0.25 : 0, "circle-radius": 10 },
        });
        m.addLayer({
          id: "points",
          type: "circle",
          source: "points",
          paint: {
            "circle-color": ["match", ["get", "kind"], "store", "#2F86D6", "hub", "#161616", "#FF6B2C"],
            "circle-radius": ["interpolate", ["linear"], ["zoom"], 7, ["match", ["get", "kind"], "store", 2, 5], 10, ["match", ["get", "kind"], "store", 5, 6]],
            "circle-stroke-color": "#FFFFFF",
            "circle-stroke-width": 1.5,
            "circle-opacity": reduced ? 1 : 0,
            "circle-stroke-opacity": reduced ? 1 : 0,
            "circle-opacity-transition": { duration: 600 },
            "circle-stroke-opacity-transition": { duration: 600 },
          },
        });

        const routesOn = (on: boolean) => {
          m.setPaintProperty("routes", "line-opacity", on ? 1 : 0);
          m.setPaintProperty("points", "circle-opacity", on ? 1 : 0);
          m.setPaintProperty("points", "circle-stroke-opacity", on ? 1 : 0);
          if (!on) m.setPaintProperty("halo", "circle-opacity", 0);
          pin.style.opacity = on ? "0" : "1";
          labelsOn(on);
        };
        if (reduced) {
          routesOn(true);
          return;
        }

        // Turn slowly while wide; pulse the warehouse halos while close.
        let mode: "spin" | "close" | "flying" = "spin";
        let gen = 0; // bumped when the tour restarts, so a stale moveend does nothing
        let last = performance.now();
        const tick = (now: number) => {
          const dt = Math.min(64, now - last);
          last = now;
          if (mode === "spin" && inView) {
            const c = m.getCenter();
            m.setCenter([c.lng + dt * 0.006, c.lat]);
          } else if (mode === "close") {
            const k = (now % 1600) / 1600;
            m.setPaintProperty("halo", "circle-radius", 6 + k * 18);
            m.setPaintProperty("halo", "circle-opacity", 0.35 * (1 - k));
          }
          raf = requestAnimationFrame(tick);
        };
        raf = requestAnimationFrame(tick);

        const flyIn = () => {
          const g = gen;
          mode = "flying";
          m.flyTo({ ...close, duration: 4200, curve: 1.6, essential: true });
          m.once("moveend", () => {
            if (cancelled || g !== gen) return;
            mode = "close";
            routesOn(true);
            timer = setTimeout(flyCity, 3500);
          });
        };
        // Down into Bengaluru: the hub and the routes out to all 20 stores.
        const flyCity = () => {
          const g = gen;
          m.flyTo({ ...city, duration: 2800, curve: 1.3, essential: true });
          m.once("moveend", () => {
            if (cancelled || g !== gen) return;
            timer = setTimeout(flyOut, 6000);
          });
        };
        const flyOut = () => {
          const g = gen;
          mode = "flying";
          routesOn(false);
          m.flyTo({ ...wide, center: [m.getCenter().lng - 40, WIDE.center[1]], duration: 3600, curve: 1.6, essential: true });
          m.once("moveend", () => {
            if (cancelled || g !== gen) return;
            mode = "spin";
            timer = setTimeout(flyIn, 1000);
          });
        };
        // In view: one second of turning, then straight down to the work. Out of view: back to the
        // wide globe, ready to start again.
        onView = (on) => {
          gen += 1;
          clearTimeout(timer);
          if (on) {
            timer = setTimeout(flyIn, 1000);
            return;
          }
          m.stop();
          mode = "spin";
          routesOn(false);
          m.jumpTo({ ...wide, center: [m.getCenter().lng, WIDE.center[1]] });
        };
        if (inView) onView(true);
      });
    };

    // Only load the map (and its tiles) once the globe is close to the screen.
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          io.disconnect();
          void start();
        }
      },
      { rootMargin: "200px" },
    );
    io.observe(el);
    const seen = new IntersectionObserver(
      (entries) => {
        const on = entries.some((e) => e.isIntersecting);
        if (on === inView) return;
        inView = on;
        onView?.(on);
      },
      { threshold: 0.5 },
    );
    seen.observe(el);

    return () => {
      cancelled = true;
      io.disconnect();
      seen.disconnect();
      cancelAnimationFrame(raf);
      clearTimeout(timer);
      map?.remove();
    };
  }, []);

  return <div ref={box} className="h-full w-full" />;
}
