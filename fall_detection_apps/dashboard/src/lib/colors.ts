import type { IncidentState, Outcome, RoomKind, Status } from "./types";

// Chart colors follow the dataviz skill (references/palette.md).
// Categorical slots 1-4 in the validated order; rooms and outcomes keep these
// colors everywhere and never get recolored by a filter.

export const ROOM_ORDER: RoomKind[] = ["bedroom", "bathroom", "kitchen", "living_room"];

export const ROOM_HEX: Record<RoomKind, string> = {
  bedroom: "#257de0",
  bathroom: "#f47230",
  kitchen: "#00b894",
  living_room: "#f2a600",
};

export const ROOM_LABEL: Record<RoomKind, string> = {
  bedroom: "Bedroom",
  bathroom: "Bathroom",
  kitchen: "Kitchen",
  living_room: "Living room",
};

export const OUTCOME_ORDER: Outcome[] = ["escalated", "family_only", "closed_ok", "open"];

export const OUTCOME_HEX: Record<Outcome, string> = {
  escalated: "#257de0",
  family_only: "#f47230",
  closed_ok: "#00b894",
  open: "#f2a600",
};

export const OUTCOME_LABEL: Record<Outcome, string> = {
  escalated: "Hospital called",
  family_only: "Family only",
  closed_ok: "Not a fall",
  open: "Open",
};

/** Brand green for single-series marks; gray for context (dataviz "emphasis"). */
export const ACCENT_MARK = "#059669";
export const MUTED_MARK = "#b9beba";

export const CHART = {
  surface: "#ffffff",
  grid: "#e7e7e7",
  axis: "#c2c2c2",
  ink: "#191919",
  ink2: "#666666",
} as const;

// Status colors are reserved for states and always shown with an icon and a label.
export const STATUS_HEX = {
  good: "#0aac23",
  warning: "#fbb315",
  serious: "#f18a59",
  critical: "#dc3c3d",
} as const;

export const STATUS_ORDER: Status[] = ["nobody_reached", "emergency", "asking", "sensor_offline", "inactive", "ok"];

export const STATE_LABEL: Record<IncidentState, string> = {
  asking: "Asking",
  get_up: "Asking: can they get up?",
  move_check: "Checking for movement",
  escalated: "Escalated",
  closed: "Closed",
  resolved: "Resolved",
};
