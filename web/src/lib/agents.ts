// The agents in Klinto, with the pixel icon and identity colour (on the dark board) used for each.

import type { PixelKind } from "@/components/pixel-icon";
import { ALERT_LABEL, type Activity, type AlertKind, time } from "@/lib/api";

export type AgentId = "monitor" | "investigator" | "resolver" | "communicator" | "ads";

export const AGENTS: { id: AgentId; name: string; icon: PixelKind; color: string; busy: string; idle: string }[] = [
  { id: "monitor", name: "Monitor", icon: "watch", color: "#A9D8F5", busy: "Watching 20 stores", idle: "Watching 20 stores" },
  { id: "investigator", name: "Investigator", icon: "think", color: "#FF6B2C", busy: "Reading evidence", idle: "Waiting for a case" },
  { id: "resolver", name: "Resolver", icon: "plan", color: "#FFB08A", busy: "Planning the fix", idle: "Waiting for a cause" },
  { id: "communicator", name: "Communicator", icon: "write", color: "#F4F4F1", busy: "Writing to the platform", idle: "No emails to send" },
  { id: "ads", name: "Ads controller", icon: "ads", color: "#6FB8EC", busy: "Pausing ads", idle: "Ads running as planned" },
];

export const ASK_COLOR = "#FF6B2C";

const PERSON = { id: "person", name: "You", icon: "ask" as PixelKind, color: ASK_COLOR, busy: "", idle: "" };

/** The agent behind an audit entry; anyone else (an approver) is a person. */
export function agent(id: string) {
  return AGENTS.find((a) => a.id === id) ?? { ...PERSON, name: id };
}

const KIND: Record<string, string> = {
  urgent_shipment: "an urgent shipment",
  email_platform: "an email to the platform",
  email_logistics: "an email to the logistics partner",
  raise_ticket: "a platform ticket",
  chase_po: "a PO reminder",
  flag_batch: "a batch flag",
  update_forecast: "a forecast note",
};

const TOOL: Record<string, string> = {
  set_ads: "Changed ads",
  urgent_shipment: "Sent an urgent shipment",
  confirm_pos: "Reminded our order desk about POs",
  fix_quality: "Flagged the batch to our DC",
  send_email: "Sent an email",
  raise_ticket: "Raised a platform ticket",
};

/** One plain sentence for an audit-log entry, as the agent's activity line. */
export function describe(a: Activity): string {
  const sku = a.sku_name ?? "a product";
  switch (a.action) {
    case "alert_raised": {
      const kind = a.details.kind as AlertKind;
      const by = a.details.predicted_out_at ? ` by ${time(String(a.details.predicted_out_at))}` : "";
      if (kind === "predicted") return `${a.area}: ${sku} will run out${by}`;
      return `${a.area}: ${sku}, ${ALERT_LABEL[kind]?.toLowerCase() ?? "alert"}`;
    }
    case "case_opened":
      return `Opened a case for ${sku}`;
    case "case_reopened":
      return `Reopened the case for ${sku}`;
    case "case_recovered":
      return `${sku} is back in stock`;
    case "forecast_refit":
      return "Refitted the demand forecast";
    case "investigation_started":
      return `Reading the evidence on ${sku}`;
    case "cause_found":
      return `${sku}: ${String(a.details.label ?? String(a.details.cause ?? "cause").replaceAll("_", " "))}`;
    case "action_proposed":
      return `Proposed ${KIND[String(a.details.kind)] ?? "an action"} for ${sku}`;
    case "action_executed":
      return `Done: ${KIND[String(a.details.kind)] ?? "an action"} for ${sku}`;
    case "action_superseded":
      return `Dropped a proposal for ${sku}: no longer needed`;
    case "action_approved":
      return `Approved the fix for ${sku}`;
    case "action_rejected":
      return `Rejected the fix for ${sku}`;
    case "tool_call": {
      const tool = String(a.details.tool);
      if (tool === "set_ads") return `${a.details.active ? "Resumed" : "Paused"} ads for ${sku}`;
      return `${TOOL[tool] ?? "Called a tool"} for ${sku}`;
    }
    default:
      return a.action.replaceAll("_", " ");
  }
}

const SCENARIO_LABEL: Record<string, string> = {
  two_platforms: "Two platforms: SwiftCart and Minuto",
  shuffle: "Shuffled: hidden problem",
};

export function scenarioLabel(name: string) {
  return SCENARIO_LABEL[name] ?? name.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
}
