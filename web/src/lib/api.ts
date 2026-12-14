// Types and helpers for the Klinto API (proxied at /api by next.config.ts).

export type Status = "fine" | "at_risk" | "out" | "failing";

/** A quick commerce app the brand sells on. Runs list theirs; SwiftCart alone unless a scenario adds Minuto. */
export type PlatformCode = "swiftcart" | "minuto";

export const PLATFORM_NAME: Record<PlatformCode, string> = { swiftcart: "SwiftCart", minuto: "Minuto" };

export type LiveState = {
  run_id: number | null;
  scenario: string | null;
  paused: boolean;
  speed: number;
  finished: boolean;
  version: number;
  error: string | null;
  /** A shuffled run's answer, once a person reveals it or the run ends. */
  answer: string | null;
};

export type Run = {
  id: number;
  scenario: string;
  seed?: number;
  starts_at: string;
  hours: number;
  sim_now: string;
  created_at?: string;
  cases?: number;
  platforms?: PlatformCode[];
};

/** True when the run has more than one platform: only then does the console show platform chrome. */
export const multiPlatform = (run: Pick<Run, "platforms"> | null | undefined) => (run?.platforms?.length ?? 1) > 1;

export type Scenario = {
  name: string;
  description: string;
  days: number | null;
  jump_to_hour: number | null;
  platforms: PlatformCode[];
};

export type Store = {
  id: number;
  code: string;
  name: string;
  area: string;
  lat: number;
  lng: number;
  platform: PlatformCode;
  status: Status;
  out_skus: string[];
  failing_skus: string[];
  risk_skus: string[];
  stock_units: number;
  target_units: number;
};

export type Warehouse = {
  code: string;
  name: string;
  city: string;
  owner: "platform" | "brand";
  lat: number;
  lng: number;
  /** The platform whose hub this is; null for the brand's own DCs. */
  platform: PlatformCode | null;
};
export type Truck = {
  store_id: number;
  units: number;
  skus: number;
  dispatched_at: string;
  arrives_at: string;
  hub_code: string;
};
export type Activity = {
  id: number;
  sim_ts: string;
  actor: string;
  action: string;
  case_id: number | null;
  details: Record<string, unknown>;
  area: string | null;
  sku_code: string | null;
  sku_name: string | null;
};
/** One row of /api/runs/{id}/agents: how often an agent did one thing. */
export type AgentCount = { actor: string; action: string; tool: string | null; active: boolean | null; n: number };
export type PulseRow = {
  ts: string;
  sold: number | null;
  cancelled: number | null;
  stores_out: number | null;
  forecast: number | null;
};

export type CaseStatus =
  | "open"
  | "investigating"
  | "awaiting_approval"
  | "resolving"
  | "recovered"
  | "closed";

export type CaseRow = {
  id: number;
  status: CaseStatus;
  opened_at: string;
  updated_at: string;
  recovered_at: string | null;
  sku_code: string;
  sku_name: string;
  category: string;
  stores_affected: number;
  stores_out_now: number;
  next_predicted_out: string | null;
  lost_units_est: number;
  lost_revenue_est: number;
  cause: CauseBrief | null;
  awaiting_approval: number;
  platform: PlatformCode;
  platform_name: string;
};

export type Responsible = "brand" | "platform" | "shared" | "none";

export type CauseBrief = {
  cause: string;
  variant: string | null;
  label: string;
  confidence: number;
  responsible: Responsible;
  /** Which platform the finding holds responsible, when it blames one. */
  responsible_platform: PlatformCode | null;
  also: string[];
};

export type Evidence = { cause: string; source_table: string; source_row_id: number; claim: string };

export type CauseDetail = CauseBrief & {
  finding_id: number;
  at: string;
  method: "rules" | "llm";
  model: string | null;
  summary: string;
  causes: {
    cause: string;
    variant: string | null;
    label: string;
    confidence: number;
    explanation: string;
    evidence: Evidence[];
  }[];
  signals: Record<string, { present: boolean; detail: string; value: number | null }>;
};

export type ActionStatus = "proposed" | "approved" | "rejected" | "executed" | "failed" | "superseded";

export type Action = {
  id: number;
  sim_ts: string;
  agent: string;
  kind: string;
  tier: "auto" | "needs_approval";
  status: ActionStatus;
  title: string;
  params: Record<string, unknown> & { subject?: string; body?: string; lines?: { source: string; qty: number }[] };
  approved_by: string | null;
  approved_at: string | null;
  executed_at: string | null;
  result: Record<string, unknown> | null;
  evidence_count: number;
};

export type Message = {
  id: number;
  action_id: number | null;
  sim_ts: string;
  direction: "out" | "in";
  counterpart: "platform_am" | "logistics" | "support";
  subject: string;
  body: string;
  model: string | null;
  outcome: "agreed" | "needs_more" | "declined" | null;
  source?: string;
  sender?: string | null;
  /** The platform the message went to or came from; null for the brand's logistics partner. */
  platform: PlatformCode | null;
};

export const RESPONSIBLE_LABEL: Record<Responsible, string> = {
  brand: "The brand",
  platform: "The platform",
  shared: "Brand and platform",
  none: "Nobody: demand",
};

export type Overview = {
  run: Run;
  stores: Store[];
  counts: Record<Status, number>;
  cases: CaseRow[];
  active_cases: number;
  lost_revenue_est: number;
  ad_spend_while_out: number;
  activity: Activity[];
  agent_lines: Activity[];
  warehouses: Warehouse[];
  trucks: Truck[];
};

export type AlertKind = "unavailable" | "orders_cancelled" | "predicted";

export type CaseDetail = CaseRow & {
  run_id: number;
  city: string;
  sim_now: string;
  scenario: string;
  mrp: string;
  hub_code: string | null;
  hub_name: string | null;
  alerts: {
    id: number;
    ts: string;
    kind: AlertKind;
    stock_units: number;
    predicted_out_at: string | null;
    source_table: string;
    source_row_id: number;
    store_code: string;
    area: string;
  }[];
  stores: {
    id: number;
    code: string;
    area: string;
    stock_units: number | null;
    available: boolean | null;
    units_cancelled: number | null;
    first_alert_at: string;
    first_alert_kind: AlertKind;
    status: Status;
  }[];
  timeline: {
    ts: string;
    stores_out: number;
    store_stock: number;
    units_sold: number;
    units_cancelled: number;
    hub_stock: number | null;
  }[];
  audit: { id: number; sim_ts: string; actor: string; action: string; details: Record<string, unknown> }[];
  ad_spend_while_out: number;
  cause: CauseDetail | null;
  findings: { id: number; sim_ts: string; method: string; model: string | null; summary: string; confidence: number; label: string }[];
  actions: Action[];
  messages: Message[];
};

export type Ads = {
  run: Run;
  totals: { spend: number; spend_while_out: number; attributed_units: number };
  by_sku: { code: string; name: string; spend: number; spend_while_out: number; store_hours_out: number }[];
  hourly: { ts: string; spend: number; spend_while_out: number }[];
  paused: { campaign_id: number; ts: string; actor: string; store_code: string; area: string; sku_code: string; sku_name?: string }[];
  saved_est: number;
};

export type Insights = {
  run: Run;
  cases_by_sku: { code: string; name: string; cases: number; recovered: number }[];
  fragile_stores: { code: string; area: string; hours_out: number; skus_hit: number }[];
  causes: { cause: string; variant: string | null; label: string; cases: number; confidence: number; recovered: number }[];
  heat: { area: string; hour: number; hours_out: number }[];
  daily: { day: string; hours_out: number; stores_hit: number }[];
  flow: { alerts: number; cases: number; cause_found: number; approved: number; recovered: number };
  contacts?: Contact[];
  contacts_by_platform?: PlatformContact[];
  by_platform?: PlatformSummary[];
};

/** How one counterpart answered the requests Klinto sent in this run (agent/learn.py). */
export type Contact = {
  counterpart: Message["counterpart"];
  label: string;
  requests: number;
  replies: number;
  agreed: number;
  needs_more: number;
  declined: number;
  awaiting_reply: number;
  median_reply_hours: number | null;
  median_hours_approval_to_recovery: number | null;
  recoveries_linked: number;
};

export type PlatformContact = Contact & { platform: PlatformCode; platform_name: string };

/** One platform of a run, summed up (GET /api/runs/{id}/platforms, and insights.by_platform). */
export type PlatformSummary = {
  code: PlatformCode;
  name: string;
  hub_code: string;
  hub_name: string;
  hub_lat: number;
  hub_lng: number;
  am_name: string | null;
  support_name: string | null;
  rules: Record<string, unknown>;
  stores: number;
  cases: number;
  active_cases: number;
  recovered: number;
  platform_responsible_cases: number;
  hours_out: number;
  stores_hit: number;
};

export type RunPlatforms = { run: Run; platforms: PlatformSummary[]; contacts: PlatformContact[] };

export type Policy = "klinto" | "alert_only" | "do_nothing";

export type PolicyTotals = {
  lost_units: number;
  lost_revenue: number;
  ad_spend_while_out: number;
  median_hours_to_recover: number | null;
  wrong_actions: number;
  actions_on_noise_cases: number;
};

export type EvalResult = {
  file: string;
  set: string;
  methods: string[];
  model: string | null;
  finished_at: string;
  policies: Policy[];
  approval_delay_hours: number | null;
  alert_only_delay_hours: number | null;
  summary: null | {
    scenarios: number;
    injections: number;
    detected_injections: number;
    cases: number;
    scored_cases: number;
    noise_cases: number;
    cause_accuracy: number | null;
    first_finding_accuracy: number | null;
    all_causes_accuracy: number | null;
    variant_accuracy: number | null;
    responsible_accuracy: number | null;
    wrong_blame: number;
    by_cause: Record<string, { cases: number; primary_accuracy: number | null; found: number | null; variant_accuracy: number | null }>;
  };
  outcomes: Partial<Record<Policy, PolicyTotals>> | null;
  comparison: Record<string, number | { revenue: number; units: number }> | null;
  lost_revenue_by_cause: Record<string, Partial<Record<Policy, number>>> | null;
};

export const POLICY_LABEL: Record<Policy, string> = {
  klinto: "Klinto",
  alert_only: "Alert only",
  do_nothing: "Do nothing",
};

// Validated with the dataviz palette checker (light, on white): all checks pass.
export const POLICY_COLOR: Record<Policy, string> = {
  klinto: "#E8591A",
  alert_only: "#5B4FC4",
  do_nothing: "#2E9E8F",
};

export const CAUSE_LABEL: Record<string, string> = {
  short_shipment: "Brand shipped too little",
  po_problem: "Purchase order problem",
  platform_not_moving: "Platform not moving stock",
  demand_spike: "Demand spike",
  listing_problem: "Listing problem",
  warehouse_rejection: "Rejected at the warehouse",
};

export async function getJSON<T>(path: string): Promise<T> {
  const res = await fetch(path, { cache: "no-store" });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail ?? `${res.status} ${res.statusText}`);
  }
  return res.json();
}

export async function postJSON<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(path, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(typeof data.detail === "string" ? data.detail : `${res.status} ${res.statusText}`);
  }
  return res.json();
}

// ---------------------------------------------------------------- formatting (IST)

const TZ = "Asia/Kolkata";

export function dayTime(iso: string): string {
  const d = new Date(iso);
  const day = d.toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short", timeZone: TZ });
  return `${day}, ${time(iso)}`;
}

export function time(iso: string): string {
  return new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: TZ });
}

export function hoursBetween(a: string, b: string): number {
  return Math.round((new Date(b).getTime() - new Date(a).getTime()) / 3_600_000);
}

export function weekdayTime(iso: string): { day: string; date: string; clock: string } {
  const d = new Date(iso);
  return {
    day: d.toLocaleDateString("en-IN", { weekday: "long", timeZone: TZ }),
    date: d.toLocaleDateString("en-IN", { day: "numeric", month: "long", timeZone: TZ }),
    clock: time(iso),
  };
}

/** "Sat 7 Nov", for the one-line status on the map. */
export function shortDate(iso: string): string {
  const parts = new Intl.DateTimeFormat("en-IN", { weekday: "short", day: "numeric", month: "short", timeZone: TZ }).formatToParts(new Date(iso));
  const get = (t: string) => parts.find((p) => p.type === t)?.value ?? "";
  return `${get("weekday")} ${get("day")} ${get("month")}`;
}

export function rupees(n: number): string {
  return `₹${Math.round(n).toLocaleString("en-IN")}`;
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n.toLocaleString("en-IN")} ${n === 1 ? one : many}`;
}

export const CASE_STATUS_LABEL: Record<CaseStatus, string> = {
  open: "Open",
  investigating: "Investigating",
  awaiting_approval: "Needs approval",
  resolving: "Fix in progress",
  recovered: "Recovered",
  closed: "Closed",
};

export const ALERT_LABEL: Record<AlertKind, string> = {
  unavailable: "Not available on the app",
  orders_cancelled: "Orders being cancelled",
  predicted: "Predicted to run out",
};
