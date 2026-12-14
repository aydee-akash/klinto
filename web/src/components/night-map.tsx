"use client";

// The city on paper: white roads, light-blue water, nothing else. Supply routes arc from the
// platform's mother hub to every dark store and turn orange while trucks are on the road, and each
// store carries a column whose height is how full its shelves are (light blue when fine).
// With two platforms, each store hangs off its own platform's hub, and the platforms differ by
// shape (round SwiftCart, square Minuto): colour stays reserved for stock status.

import { ColumnLayer, IconLayer, PathLayer, ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import { MapboxOverlay, type MapboxOverlayProps } from "@deck.gl/mapbox";
import { type Map as MaplibreMap, setWorkerUrl, type StyleSpecification } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { startTransition, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Map, { useControl } from "react-map-gl/maplibre";
import { PlatformTag } from "@/components/platform";
import { STATUS } from "@/components/status";
import { useReducedMotion } from "@/hooks/use-reduced-motion";
import { PLATFORM_NAME, type PlatformCode, type Store, type Truck, type Warehouse } from "@/lib/api";

// Bundlers can't see MapLibre's worker file, so it is copied to public/ by the predev/prebuild scripts.
setWorkerUrl("/maplibre-gl-worker.mjs");

// Free OpenFreeMap vector tiles (no key). Restyled below into the paper look.
const BASE_STYLE = process.env.NEXT_PUBLIC_MAP_STYLE ?? "https://tiles.openfreemap.org/styles/positron";
const PAPER = "#EEEEEC";

type AnyLayer = StyleSpecification["layers"][number] & { "source-layer"?: string; paint?: Record<string, unknown> };

/** Keep water and roads; drop everything else (labels included); paper, white roads, light-blue water. */
function paperStyle(base: StyleSpecification): StyleSpecification {
  const layers = (base.layers as AnyLayer[]).flatMap((l): AnyLayer[] => {
    const src = l["source-layer"];
    if (l.type === "background") return [{ ...l, paint: { "background-color": PAPER } } as AnyLayer];
    if (src === "water" && l.type === "fill") return [{ ...l, paint: { "fill-color": "#CFE7F8" } } as AnyLayer];
    if (src === "waterway" && l.type === "line") return [{ ...l, paint: { ...l.paint, "line-color": "#B7DCF5" } } as AnyLayer];
    if (src === "transportation" && l.type === "line") {
      const major = /motorway|trunk|primary/.test(l.id);
      return [
        {
          ...l,
          paint: {
            ...l.paint,
            "line-color": major ? "#FFFFFF" : "#FBFBFA",
            "line-opacity": major ? 1 : 0.9,
          },
        } as AnyLayer,
      ];
    }
    // No place names: the city's name sat on top of the stores, and the corner card already says Bengaluru.
    return [];
  });
  return { ...base, layers } as StyleSpecification;
}

let stylePromise: Promise<StyleSpecification> | null = null;
function loadStyle() {
  stylePromise ??= fetch(BASE_STYLE)
    .then((r) => r.json())
    .then(paperStyle);
  return stylePromise;
}

function DeckOverlay(props: MapboxOverlayProps) {
  const overlay = useControl<MapboxOverlay>(() => new MapboxOverlay(props));
  overlay.setProps(props);
  return null;
}

// ---------------------------------------------------------------- geometry

type P3 = [number, number, number];
type Route = { store: Store; path: P3[]; live: boolean; truck?: Truck };

/** A raised arc from the hub to a store, as a 3D path so particles can ride it. */
function arc(from: [number, number], to: [number, number], steps = 32): P3[] {
  const lat = ((from[1] + to[1]) / 2) * (Math.PI / 180);
  const dx = (to[0] - from[0]) * 111_320 * Math.cos(lat);
  const dy = (to[1] - from[1]) * 110_540;
  const height = Math.hypot(dx, dy) * 0.22;
  return Array.from({ length: steps + 1 }, (_, i) => {
    const t = i / steps;
    return [from[0] + (to[0] - from[0]) * t, from[1] + (to[1] - from[1]) * t, 4 * height * t * (1 - t)];
  });
}

function pointOn(path: P3[], t: number): P3 {
  const f = (((t % 1) + 1) % 1) * (path.length - 1);
  const i = Math.min(path.length - 2, Math.floor(f));
  const k = f - i;
  const [a, b] = [path[i], path[i + 1]];
  return [a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k];
}

/** Seconds since mount, ticking at about 30 frames a second while `on`. */
function useClock(on: boolean): number {
  const [t, setT] = useState(0);
  useEffect(() => {
    if (!on) return;
    let raf = 0;
    let last = 0;
    const t0 = performance.now();
    const tick = (now: number) => {
      if (now - last > 33) {
        last = now;
        // A transition, so a click's URL change is never starved by these ticks (at normal
        // priority they restarted every other update 30 times a second, and filters hung).
        startTransition(() => setT(Math.max(0, (now - t0) / 1000))); // a frame's timestamp can precede t0
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [on]);
  return t;
}

const rgb = (s: Store) => STATUS[s.status].hex;
const isProblem = (s: Store) => s.status !== "fine";
export const fillRatio = (s: Store) => (s.target_units ? Math.min(1.4, s.stock_units / s.target_units) : 0);
const narrowScreen = () => typeof window !== "undefined" && window.innerWidth < 640;
const columnHeight = (s: Store) => 120 + fillRatio(s) * 2000;
const isSquare = (s: Store) => s.platform === "minuto";
const hubPlatform = (w: Warehouse): PlatformCode => w.platform ?? "swiftcart";

// Square marks for Minuto, drawn as tinted icons (deck's scatterplot only draws circles).
const svg = (body: string) =>
  `data:image/svg+xml;charset=utf-8,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64">${body}</svg>`)}`;
const SQUARE = { id: "square", url: svg('<rect width="64" height="64" rx="9" fill="#fff"/>'), width: 64, height: 64, mask: true, anchorY: 32 };
const SQUARE_RING = {
  id: "square-ring",
  url: svg('<rect x="3" y="3" width="58" height="58" rx="9" fill="none" stroke="#fff" stroke-width="6"/>'),
  width: 64,
  height: 64,
  mask: true,
  anchorY: 32,
};
type RGBA = [number, number, number, number];

// Worst first: when two names would overlap, the store in more trouble keeps its label.
const SEVERITY: Record<Store["status"], number> = { failing: 0, out: 1, at_risk: 2, fine: 3 };

/**
 * Which problem stores get a name at the map's current view: hub names first, then stores worst
 * first, skipping any whose label box would overlap one already placed (boxes are estimated from
 * the text length at 12px, measured in screen pixels through the map's own projection).
 */
function labelIds(map: MaplibreMap, hubs: Warehouse[], problems: Store[], text: (s: Store) => string): Set<number> {
  const placed: { x: number; y: number; w: number }[] = [];
  const H = 20;
  const fits = (x: number, y: number, w: number) => placed.every((b) => Math.abs(b.x - x) * 2 >= b.w + w || Math.abs(b.y - y) >= H);
  for (const h of hubs) {
    const p = map.project([h.lng, h.lat]);
    placed.push({ x: p.x, y: p.y - 24, w: 90 });
  }
  const ids = new Set<number>();
  const order = [...problems].sort((a, b) => SEVERITY[a.status] - SEVERITY[b.status] || a.stock_units - b.stock_units);
  for (const s of order) {
    const p = map.project([s.lng, s.lat]);
    const w = text(s).length * 7 + 10;
    const y = p.y - 10;
    if (fits(p.x, y, w)) {
      placed.push({ x: p.x, y, w });
      ids.add(s.id);
    }
  }
  return ids;
}

// ---------------------------------------------------------------- component

export type Hover = { store: Store; x: number; y: number; width: number } | null;

export default function NightMap({
  stores,
  warehouses,
  trucks,
  onSelectStore,
  onClickEmpty,
  onMap,
  flyIn,
  multi = false,
}: {
  stores: Store[];
  warehouses: Warehouse[];
  trucks: Truck[];
  onSelectStore: (s: Store) => void;
  /** A click on the map that hit no store (closes the side drawer). */
  onClickEmpty?: () => void;
  onMap?: (m: MaplibreMap) => void;
  flyIn: boolean;
  /** The run has more than one platform: name platforms on hubs, labels and the hover card. */
  multi?: boolean;
}) {
  const reduced = useReducedMotion();
  const [style, setStyle] = useState<StyleSpecification | null>(null);
  const [hover, setHover] = useState<Hover>(null);
  const mapRef = useRef<MaplibreMap | null>(null);
  const [labelled, setLabelled] = useState<Set<number> | null>(null);

  useEffect(() => {
    loadStyle().then(setStyle, () => setStyle(null));
  }, []);

  // One hub per platform; each store's routes and trucks run from its own platform's hub.
  const hubs = useMemo(() => warehouses.filter((w) => w.owner === "platform"), [warehouses]);
  const routes: Route[] = useMemo(() => {
    if (hubs.length === 0) return [];
    const byStore = new globalThis.Map(trucks.map((t) => [t.store_id, t]));
    return stores.flatMap((s) => {
      const hub = hubs.find((h) => hubPlatform(h) === s.platform) ?? (hubs.length === 1 ? hubs[0] : undefined);
      if (!hub) return [];
      return [{ store: s, path: arc([hub.lng, hub.lat], [s.lng, s.lat]), live: byStore.has(s.id), truck: byStore.get(s.id) }];
    });
  }, [stores, trucks, hubs]);
  const live = routes.filter((r) => r.live);
  const problems = stores.filter(isProblem);
  const round = stores.filter((s) => !isSquare(s));
  const square = stores.filter(isSquare);
  const roundProblems = problems.filter((s) => !isSquare(s));
  const squareProblems = problems.filter(isSquare);
  const roundHubs = hubs.filter((h) => hubPlatform(h) !== "minuto");
  const squareHubs = hubs.filter((h) => hubPlatform(h) === "minuto");
  // Store labels carry the platform only while both platforms are on the map.
  const mixed = multi && new Set(stores.map((s) => s.platform)).size > 1;
  const storeText = useCallback((s: Store) => (mixed ? s.name : s.area), [mixed]);

  // Re-pick the labels when the camera settles or the set of stores in trouble changes.
  const problemKey = problems.map((s) => `${s.id}:${s.status}`).join(",");
  const relabel = useCallback(() => {
    const m = mapRef.current;
    if (m) setLabelled(labelIds(m, hubs, stores.filter(isProblem), storeText));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hubs, problemKey, storeText]);
  useEffect(relabel, [relabel]);
  const named = labelled ? problems.filter((s) => labelled.has(s.id)) : [];

  const t = useClock(!reduced && (live.length > 0 || problems.length > 0));
  const pulse = (t % 1.6) / 1.6; // 0..1, one pulse every 1.6 s

  const particles = live.flatMap((r) =>
    [0, 1 / 3, 2 / 3].map((k) => ({ p: pointOn(r.path, reduced ? 0.5 + k / 4 : (t / 2.2 + k) % 1) })),
  );

  const layers = [
    new PathLayer<Route>({
      id: "routes",
      data: routes,
      getPath: (r) => r.path,
      getColor: [22, 22, 22, 28],
      getWidth: 1,
      widthUnits: "pixels",
    }),
    new PathLayer<Route>({
      id: "routes-glow",
      data: live,
      getPath: (r) => r.path,
      getColor: [255, 107, 44, 55],
      getWidth: 8,
      widthUnits: "pixels",
    }),
    new PathLayer<Route>({
      id: "routes-live",
      data: live,
      getPath: (r) => r.path,
      getColor: [255, 107, 44, 230],
      getWidth: 1.6,
      widthUnits: "pixels",
    }),
    new ScatterplotLayer<{ p: P3 }>({
      id: "particles-glow",
      data: particles,
      getPosition: (d) => d.p,
      getRadius: 9,
      radiusUnits: "pixels",
      getFillColor: [255, 107, 44, 70],
      billboard: true,
      updateTriggers: { getPosition: t },
    }),
    new ScatterplotLayer<{ p: P3 }>({
      id: "particles",
      data: particles,
      getPosition: (d) => d.p,
      getRadius: 3,
      radiusUnits: "pixels",
      getFillColor: [22, 22, 22, 255],
      billboard: true,
      updateTriggers: { getPosition: t },
    }),
    new ColumnLayer<Store>({
      id: "shelves",
      data: round,
      getPosition: (s) => [s.lng, s.lat],
      getElevation: columnHeight,
      radius: 210,
      diskResolution: 20,
      extruded: true,
      // Fine stores are light blue; trouble takes its status colour.
      getFillColor: (s) => (isProblem(s) ? [...rgb(s), 225] : [150, 205, 242, 235]),
      material: { ambient: 0.7, diffuse: 0.45, shininess: 24 },
      transitions: reduced ? undefined : { getElevation: 900, getFillColor: 600 },
      updateTriggers: { getElevation: round.map((s) => s.stock_units), getFillColor: round.map((s) => s.status) },
    }),
    ...(square.length
      ? [
          new ColumnLayer<Store>({
            id: "shelves-sq",
            data: square,
            getPosition: (s) => [s.lng, s.lat],
            getElevation: columnHeight,
            // Four sides turned square to the compass; a wider radius gives the same footprint as a round column.
            radius: 260,
            diskResolution: 4,
            angle: 45,
            extruded: true,
            getFillColor: (s) => (isProblem(s) ? [...rgb(s), 225] : [150, 205, 242, 235]),
            material: { ambient: 0.7, diffuse: 0.45, shininess: 24 },
            transitions: reduced ? undefined : { getElevation: 900, getFillColor: 600 },
            updateTriggers: { getElevation: square.map((s) => s.stock_units), getFillColor: square.map((s) => s.status) },
          }),
        ]
      : []),
    new ScatterplotLayer<Store>({
      id: "pulse",
      data: roundProblems,
      getPosition: (s) => [s.lng, s.lat],
      getRadius: 10 + pulse * 22,
      radiusUnits: "pixels",
      stroked: true,
      filled: false,
      getLineColor: (s) => [...rgb(s), Math.round((1 - pulse) * 200)],
      getLineWidth: 2,
      lineWidthUnits: "pixels",
      updateTriggers: { getRadius: pulse, getLineColor: pulse },
    }),
    new ScatterplotLayer<Store>({
      id: "glow",
      data: round,
      getPosition: (s) => [s.lng, s.lat],
      getRadius: (s) => (isProblem(s) ? 16 : 11),
      radiusUnits: "pixels",
      getFillColor: (s) => [...rgb(s), isProblem(s) ? 70 : 40],
      updateTriggers: { getRadius: round.map((s) => s.status), getFillColor: round.map((s) => s.status) },
    }),
    new ScatterplotLayer<Store>({
      id: "stores",
      data: round,
      getPosition: (s) => [s.lng, s.lat],
      getRadius: (s) => (isProblem(s) ? 6 : 4.5),
      radiusUnits: "pixels",
      filled: true,
      stroked: true,
      // Failing is drawn hollow; at risk (low contrast on paper) always carries an ink outline.
      getFillColor: (s) => (s.status === "failing" ? [255, 255, 255, 255] : [...rgb(s), 255]),
      getLineColor: (s) =>
        s.status === "failing" ? [...rgb(s), 255] : s.status === "at_risk" ? [22, 22, 22, 255] : [255, 255, 255, 255],
      getLineWidth: (s) => (s.status === "failing" ? 2.5 : 1.5),
      lineWidthUnits: "pixels",
      pickable: true,
      radiusMinPixels: 4,
      updateTriggers: {
        getRadius: round.map((s) => s.status),
        getFillColor: round.map((s) => s.status),
        getLineColor: round.map((s) => s.status),
        getLineWidth: round.map((s) => s.status),
      },
    }),
    ...squareLayers(square, squareProblems, pulse),
    new ScatterplotLayer<Warehouse>({
      id: "hub",
      data: roundHubs.flatMap((h) => [h, h]),
      getPosition: (w) => [w.lng, w.lat],
      getRadius: (_, { index }) => (index % 2 === 0 ? 22 : 6),
      radiusUnits: "pixels",
      getFillColor: (_, { index }) => (index % 2 === 0 ? [255, 107, 44, 60] : [22, 22, 22, 255]),
    }),
    ...(squareHubs.length
      ? [
          new IconLayer<{ hub: Warehouse; size: number; color: RGBA }>({
            id: "hub-sq",
            data: squareHubs.flatMap((h) => [
              { hub: h, size: 40, color: [255, 107, 44, 60] as RGBA },
              { hub: h, size: 11, color: [22, 22, 22, 255] as RGBA },
            ]),
            getPosition: (d) => [d.hub.lng, d.hub.lat],
            getIcon: () => SQUARE,
            getSize: (d) => d.size,
            sizeUnits: "pixels",
            getColor: (d) => d.color,
          }),
        ]
      : []),
    new TextLayer<Store | Warehouse>({
      id: "labels",
      // Names only where there is room for them; phones rely on the hover card and the lists.
      data: narrowScreen() ? [] : [...hubs, ...named],
      // Sit each name on top of its store's column, drawn over everything else.
      getPosition: (d) => [d.lng, d.lat, "area" in d ? columnHeight(d) + 60 : 0],
      // With two platforms, a store's own name carries its platform ("Minuto Koramangala").
      getText: (d) => ("area" in d ? storeText(d) : multi ? `${PLATFORM_NAME[hubPlatform(d)]} hub` : "Mother hub"),
      getSize: 12,
      getColor: (d) => ("area" in d ? [22, 22, 22, 255] : [92, 92, 88, 255]),
      getPixelOffset: (d) => ("area" in d ? [0, -10] : [0, -24]),
      parameters: { depthCompare: "always", depthWriteEnabled: false },
      fontFamily: "Instrument Sans, system-ui, sans-serif",
      fontWeight: 600,
      fontSettings: { sdf: true },
      outlineWidth: 4,
      outlineColor: [238, 238, 236, 240],
      characterSet: "auto",
      updateTriggers: { getText: [multi, mixed, ...named.map((s) => s.id)], getPosition: named.map((s) => s.stock_units) },
    }),
  ];

  if (!style) return <div className="h-full w-full bg-paper" aria-hidden />;

  const narrow = typeof window !== "undefined" && window.innerWidth < 640;
  const target = { longitude: 77.648, latitude: 12.962, zoom: narrow ? 9.75 : 10.85, pitch: 50, bearing: -16 };

  return (
    <div className="relative h-full w-full">
      <Map
        initialViewState={
          flyIn && !reduced ? { longitude: 77.64, latitude: 12.97, zoom: target.zoom - 1.3, pitch: 0, bearing: 0 } : target
        }
        // Start as soon as the map exists, not on its "load" event: that waits for the first tiles, and on a
        // slow tile server it left the camera at the flat starting view with the zoom buttons dead.
        ref={(r) => {
          const m = r?.getMap();
          if (!m || mapRef.current === m) return;
          mapRef.current = m;
          relabel();
          onMap?.(m);
          if (flyIn && !reduced) m.flyTo({ center: [target.longitude, target.latitude], zoom: target.zoom, pitch: 50, bearing: -16, duration: 2800, curve: 1.2 });
        }}
        onMoveEnd={relabel}
        mapStyle={style}
        maxPitch={70}
        style={{ width: "100%", height: "100%" }}
        attributionControl={false} // the credit is printed under the numbers card instead
        cooperativeGestures={narrow}
      >
        <DeckOverlay
          layers={layers}
          onHover={(info) => {
            const s = isStoreLayer(info.layer?.id) ? (info.object as Store | undefined) : undefined;
            setHover(s ? { store: s, x: info.x, y: info.y, width: info.viewport?.width ?? 1200 } : null);
          }}
          onClick={(info) => {
            if (isStoreLayer(info.layer?.id) && info.object) onSelectStore(info.object as Store);
            else onClickEmpty?.();
          }}
          getCursor={({ isHovering, isDragging }) => (isDragging ? "grabbing" : isHovering ? "pointer" : "grab")}
        />
      </Map>
      {hover && <StoreCard hover={hover} truck={trucks.find((tr) => tr.store_id === hover.store.id)} platform={multi} />}
    </div>
  );
}

const isStoreLayer = (id?: string) => id === "stores" || id === "stores-sq";

/** Minuto's square stores: soft halo, status ping, and the marker itself (an ink-or-white rim under the fill). */
function squareLayers(square: Store[], problems: Store[], pulse: number) {
  if (square.length === 0) return [];
  const size = (s: Store) => (isProblem(s) ? 6 : 4.5) * 2; // same footprint as the round markers
  const rim = (s: Store) => (s.status === "failing" ? 2.5 : 1.5);
  const keys = square.map((s) => s.status);
  return [
    new IconLayer<Store>({
      id: "pulse-sq",
      data: problems,
      getPosition: (s) => [s.lng, s.lat],
      getIcon: () => SQUARE_RING,
      getSize: 18 + pulse * 38, // a square reads larger than a circle of the same width
      sizeUnits: "pixels",
      getColor: (s) => [...rgb(s), Math.round((1 - pulse) * 200)],
      updateTriggers: { getSize: pulse, getColor: pulse },
    }),
    new IconLayer<Store>({
      id: "glow-sq",
      data: square,
      getPosition: (s) => [s.lng, s.lat],
      getIcon: () => SQUARE,
      getSize: (s) => (isProblem(s) ? 28 : 19),
      sizeUnits: "pixels",
      getColor: (s) => [...rgb(s), isProblem(s) ? 70 : 40],
      updateTriggers: { getSize: keys, getColor: keys },
    }),
    new IconLayer<Store>({
      id: "stores-sq-rim",
      data: square,
      getPosition: (s) => [s.lng, s.lat],
      getIcon: () => SQUARE,
      getSize: (s) => size(s) + rim(s) * 2,
      sizeUnits: "pixels",
      // Same rules as the round markers: failing is hollow, at risk carries an ink outline.
      getColor: (s) =>
        s.status === "failing" ? [...rgb(s), 255] : s.status === "at_risk" ? [22, 22, 22, 255] : [255, 255, 255, 255],
      updateTriggers: { getSize: keys, getColor: keys },
    }),
    new IconLayer<Store>({
      id: "stores-sq",
      data: square,
      getPosition: (s) => [s.lng, s.lat],
      getIcon: () => SQUARE,
      getSize: size,
      sizeUnits: "pixels",
      getColor: (s) => (s.status === "failing" ? [255, 255, 255, 255] : [...rgb(s), 255]),
      pickable: true,
      updateTriggers: { getSize: keys, getColor: keys },
    }),
  ];
}

// ---------------------------------------------------------------- hover card

function StoreCard({ hover, truck, platform }: { hover: NonNullable<Hover>; truck?: Truck; platform: boolean }) {
  const { store: s, x, y } = hover;
  const w = 248;
  const maxX = hover.width - w - 12;
  const left = Math.min(maxX, x + 16);
  const top = Math.max(12, y - 40);
  const { Icon, text, label } = STATUS[s.status];
  const pct = Math.round(fillRatio(s) * 100);
  const lines: [string, string[]][] = [
    ["Out", s.out_skus],
    ["Orders failing", s.failing_skus],
    ["At risk", s.risk_skus],
  ];
  return (
    <div
      className="card pointer-events-none absolute z-20 rounded-2xl p-3.5 text-[13px] fade-up"
      style={{ left, top, width: w }}
      role="tooltip"
    >
      <div className="flex items-baseline justify-between gap-2">
        <span className="font-serif text-[20px] leading-none">{s.area}</span>
        <span className="text-[11px] text-muted-foreground">{s.code}</span>
      </div>
      {platform && (
        <p className="mt-1 text-muted-foreground">
          <PlatformTag platform={s.platform} />
        </p>
      )}
      <div className={`mt-1 flex items-center gap-1.5`}>
        <Icon aria-hidden className={`size-3.5 ${text}`} />
        <span>{label}</span>
      </div>
      <div className="mt-3 flex items-end justify-between">
        <span className="font-serif text-[32px] font-light leading-none">
          {pct}
          <span className="text-[13px] text-muted-foreground">% of shelf target</span>
        </span>
      </div>
      <div className="mt-1 text-muted-foreground">
        {s.stock_units.toLocaleString("en-IN")} of {s.target_units.toLocaleString("en-IN")} units
      </div>
      {lines.some(([, l]) => l.length) && (
        <dl className="mt-2.5 space-y-1 border-t border-hairline pt-2.5">
          {lines
            .filter(([, l]) => l.length)
            .map(([k, l]) => (
              <div key={k}>
                <dt className="inline text-muted-foreground">{k}: </dt>
                <dd className="inline">{l.join(", ")}</dd>
              </div>
            ))}
        </dl>
      )}
      {truck && (
        <p className="mt-2 border-t border-hairline pt-2 text-muted-foreground">
          Truck on the way: {truck.units.toLocaleString("en-IN")} units of {truck.skus} products
        </p>
      )}
    </div>
  );
}
