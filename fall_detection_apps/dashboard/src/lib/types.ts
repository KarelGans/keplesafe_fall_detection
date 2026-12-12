// Shapes follow docs/API.md §4 exactly (snake_case field names). src/api/client.ts
// fetches them from the server's local port.

export type Status = "nobody_reached" | "emergency" | "asking" | "sensor_offline" | "inactive" | "ok";
export type IncidentState = "asking" | "get_up" | "move_check" | "escalated" | "closed" | "resolved";
export type Outcome = "escalated" | "family_only" | "closed_ok" | "open";
export type Resolution = "real_fall" | "not_a_fall" | "unknown";
export type Source = "live" | "simulated";
export type RoomKind = "bedroom" | "bathroom" | "kitchen" | "living_room";
export type VisitBadgeKind = "overdue" | "due_2_days" | "this_week" | "scheduled";
export type Urgency = "low" | "medium" | "high";
export type SuggestionStatus = "pending" | "accepted" | "changed" | "dismissed" | "not_needed";
export type SuggestionSource = "analyst_agent" | "rules";
export type TimelineKind = "detection" | "question" | "say" | "answer" | "decision" | "call" | "agent" | "state" | "resolve";
export type CallStatus = "queued" | "ringing" | "in-progress" | "completed" | "busy" | "no-answer" | "failed" | "canceled";
export type AnswerClass = "ok" | "fell_ok" | "help" | "yes" | "no" | "unclear";
export type StatsPeriod = "today" | "7d" | "30d";
export type ReportPeriod = "day" | "week" | "month";

export interface LastMovement {
  room_name: RoomKind;
  at: string;
}

export interface NextVisit {
  date: string; // YYYY-MM-DD
  badge: VisitBadgeKind;
}

export interface ElderTile {
  id: string;
  name: string;
  age: number | null;
  simulated: boolean;
  status: Status;
  status_since: string | null;
  open_incident_id: string | null;
  last_movement: LastMovement | null;
  /** Minutes with movement for each hour of today (24 values). null = hour not reached yet. */
  movement_today: (number | null)[];
  detections_today: number;
  next_visit: NextVisit;
  visit_suggestion_pending: boolean;
}

export interface Contact {
  name: string;
  relation: string | null;
  phone: string;
  role: "family" | "hospital";
}

export interface RoomInfo {
  id: string;
  room_name: RoomKind;
  device_id: string | null;
  online: boolean;
  last_movement_at: string | null;
}

export interface PhoneInfo {
  device_id: string;
  online: boolean;
}

export interface Evidence {
  signal: string;
  value: number;
  baseline: number;
  window_days: number;
}

export interface SuggestionReason {
  finding: string;
  evidence: Evidence;
}

export interface VisitSuggestion {
  id: string;
  source: SuggestionSource;
  status: SuggestionStatus;
  model: string | null;
  created_at: string;
  visit_needed: boolean;
  visit_by: string | null;
  urgency: Urgency | null;
  reasons: SuggestionReason[];
  confidence: number | null;
  reviewer: string | null;
  reviewed_at: string | null;
  review_note: string | null;
  final_date: string | null;
}

export interface ElderNextVisit extends NextVisit {
  based_on: "routine" | "accepted_suggestion" | "changed_by_staff";
  last_visit: string | null;
}

export interface ElderDetail {
  id: string;
  name: string;
  age: number | null;
  simulated: boolean;
  address: string | null;
  notes: string | null;
  status: Status;
  open_incident_id: string | null;
  contacts: Contact[];
  rooms: RoomInfo[];
  phone: PhoneInfo | null;
  next_visit: ElderNextVisit;
  visit_suggestion: VisitSuggestion | null;
}

export interface RoomRef {
  id: string;
  room_name: RoomKind;
}

export interface MovementDay {
  date: string;
  rooms: RoomRef[];
  hours: { hour: number; minutes: Record<string, number | null> }[];
}

export interface Comparison {
  value: number;
  previous: number;
}

export interface ElderStats {
  period: StatsPeriod;
  detections: Comparison;
  confirmed_falls: Comparison;
  false_alarms: Comparison;
  hospital_calls: Comparison;
  family_only_calls: Comparison;
  median_answer_s: { value: number | null; previous: number | null };
  active_min_per_day: { value: number; baseline_14d: number };
}

export interface NightRow {
  date: string;
  deep_night_min: Record<string, number>;
  night_active_min: number;
  bathroom_visits: number;
}

export interface Nights {
  days: number;
  rooms: RoomRef[];
  nights: NightRow[];
  average: { deep_night_min: Record<string, number>; night_active_min: number; bathroom_visits: number };
}

export interface IncidentRow {
  id: string;
  opened_at: string;
  elder_id: string;
  elder_name: string;
  room_name: RoomKind;
  source: Source;
  state: IncidentState;
  outcome: Outcome;
  resolution: Resolution | null;
  answer: string | null;
  calls: string;
}

/** An incident still in progress, for the alert banner. */
export interface OpenIncident extends IncidentRow {
  nobody_reached: boolean;
}

export interface RecordingRow {
  id: number;
  at: string;
  prompt_id: string | null;
  seconds: number;
  /** A voice was heard; false: nobody spoke while the phone waited. */
  speech: boolean | null;
  /** The WAV file, on the local port. */
  url: string;
}

export interface TimelineItem {
  at: string;
  kind: TimelineKind;
  text: string;
  data?: Record<string, unknown>;
}

export interface CallRow {
  role: "family" | "hospital";
  name: string;
  relation: string | null;
  phone: string;
  purpose: "escalation" | "family_only";
  attempts: number;
  status: CallStatus;
}

export interface IncidentDetail {
  id: string;
  elder_id: string;
  elder_name: string;
  room_name: RoomKind;
  source: Source;
  state: IncidentState;
  outcome: Outcome;
  resolution: Resolution | null;
  resolution_note: string | null;
  resolved_by: string | null;
  flags: string[];
  fall_at: string | null;
  opened_at: string;
  closed_at: string | null;
  deadline_at: string | null;
  timeline: TimelineItem[];
  calls: CallRow[];
  agent: {
    pain: "yes" | "no" | "unknown";
    can_get_up: "yes" | "no" | "unknown";
    severity?: "none" | "low" | "high" | null;
    /** What it noted while keeping the elder company after help was called. */
    notes?: string[];
  } | null;
  /** Every answer the phone recorded (deleted when resolved as not a fall). */
  recordings?: RecordingRow[];
}

export interface AnalyticsFilters {
  from: string;
  to: string;
  elder: string; // elder id or "all"
  room: RoomKind | "all";
  outcome: Outcome | "all";
  source: Source | "all";
}

export interface Analytics {
  kpis: {
    total: number;
    confirmed_falls: number;
    false_alarms: number;
    false_alarm_rate: number | null;
    median_fall_to_question_s: number | null;
    median_escalation_to_call_s: number | null;
  };
  per_day: { date: string; escalated: number; family_only: number; closed_ok: number; open: number }[];
  by_hour: { hour: number; count: number }[];
  by_room: { room_name: RoomKind; count: number }[];
}

export type IncidentSortKey = "opened_at" | "elder_name" | "room_name" | "outcome";

export interface IncidentPage {
  total: number;
  rows: IncidentRow[];
}

export interface ReportNumbers {
  detections: number;
  confirmed_falls: number;
  false_alarms: number;
  hospital_calls: number;
  family_only_calls: number;
  median_answer_s: number | null;
  active_min_per_day: number;
  baseline_14d: number;
}

export interface ReportElderSection {
  elder: { id: string; name: string; age: number | null; simulated: boolean };
  numbers: ReportNumbers;
  /** Daily active minutes, for week and month reports. */
  daily_active: { date: string; minutes: number }[];
  /** Hourly movement by room, for day reports. */
  movement: MovementDay | null;
  incidents: IncidentRow[];
  false_alarms: IncidentRow[];
  next_visit: ElderNextVisit;
  visit_suggestion: VisitSuggestion | null;
  summary: { text: string; written_by: "analyst_agent" | "template"; model: string | null };
}

export interface Report {
  id: string;
  generated_at: string;
  elder_id: string | null;
  period: ReportPeriod;
  from: string;
  to: string;
  simulated: boolean;
  fleet: {
    elders: number;
    detections: number;
    confirmed_falls: number;
    false_alarms: number;
    hospital_calls: number;
    visits_suggested: number;
  } | null;
  sections: ReportElderSection[];
}

export type LiveEvent =
  | { type: "incident"; change: "started" | "updated" | "escalated" | "nobody_reached" | "resolved"; id: string; elder_id: string }
  | { type: "elder"; id: string }
  | { type: "device"; device_id: string }
  | { type: "visit_suggestion"; elder_id: string; id: string };
