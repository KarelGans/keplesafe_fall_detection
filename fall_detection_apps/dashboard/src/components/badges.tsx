import {
  CalendarCheck,
  CalendarClock,
  CircleCheck,
  Clock,
  FlaskConical,
  MessageCircleQuestionMark,
  PhoneCall,
  PhoneMissed,
  PhoneOff,
  Radio,
  Siren,
  Sparkles,
  WifiOff,
  type LucideIcon,
} from "lucide-react";
import type { CallStatus, IncidentState, Outcome, Resolution, Status, VisitBadgeKind } from "@/lib/types";
import { OUTCOME_HEX, OUTCOME_LABEL, STATE_LABEL, STATUS_HEX } from "@/lib/colors";
import { formatShortDate, relativeDay } from "@/lib/format";
import { cn } from "@/lib/utils";

interface Meta {
  label: string;
  color: string;
  tint: string;
  Icon: LucideIcon;
}

// Status colors are reserved for states and always come with an icon and a label.
export const STATUS_META: Record<Status, Meta> = {
  nobody_reached: { label: "Nobody reached", color: STATUS_HEX.critical, tint: "#fdecec", Icon: PhoneOff },
  emergency: { label: "Emergency", color: STATUS_HEX.critical, tint: "#fdecec", Icon: Siren },
  asking: { label: "Asking", color: STATUS_HEX.serious, tint: "#fef0e8", Icon: MessageCircleQuestionMark },
  sensor_offline: { label: "Sensor offline", color: STATUS_HEX.warning, tint: "#fff4d9", Icon: WifiOff },
  inactive: { label: "Inactive", color: STATUS_HEX.warning, tint: "#fff4d9", Icon: Clock },
  ok: { label: "OK", color: STATUS_HEX.good, tint: "#e8f6eb", Icon: CircleCheck },
};

function Pill({ meta, label, className }: { meta: Meta; label?: string; className?: string }) {
  const { Icon } = meta;
  return (
    <span
      className={cn("inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-semibold whitespace-nowrap text-foreground", className)}
      style={{ backgroundColor: meta.tint }}
    >
      <Icon className="size-3.5 shrink-0" style={{ color: meta.color }} aria-hidden />
      {label ?? meta.label}
    </span>
  );
}

export function StatusBadge({ status, label, className }: { status: Status; label?: string; className?: string }) {
  return <Pill meta={STATUS_META[status]} label={label} className={className} />;
}

export function StateBadge({ state, nobodyReached, className }: { state: IncidentState; nobodyReached?: boolean; className?: string }) {
  if (state === "escalated") {
    return nobodyReached ? <StatusBadge status="nobody_reached" className={className} /> : <Pill meta={STATUS_META.emergency} label="Escalated" className={className} />;
  }
  if (state === "closed") return <Pill meta={STATUS_META.ok} label="Closed" className={className} />;
  if (state === "resolved") {
    return <Pill meta={{ label: "Resolved", color: "#666666", tint: "#eef1ee", Icon: CircleCheck }} className={className} />;
  }
  return <Pill meta={STATUS_META.asking} label={STATE_LABEL[state]} className={className} />;
}

const NEUTRAL = { color: "#666666", tint: "#eef1ee" };

export function CallStatusBadge({ status }: { status: CallStatus }) {
  const meta: Meta =
    status === "completed"
      ? { ...STATUS_META.ok, label: "Connected" }
      : status === "no-answer" || status === "busy"
        ? { ...STATUS_META.sensor_offline, Icon: PhoneMissed, label: status === "busy" ? "Busy" : "No answer" }
        : status === "failed" || status === "canceled"
          ? { ...STATUS_META.nobody_reached, label: status === "failed" ? "Failed" : "Canceled" }
          : { ...NEUTRAL, Icon: PhoneCall, label: status === "queued" ? "Queued" : "Ringing" };
  return <Pill meta={meta} />;
}

/** What the system did. Staff can resolve an incident before it escalates: its outcome stays
 * "open", but it is over, so it reads "Closed by staff". */
export function OutcomeLabel({ outcome, state }: { outcome: Outcome; state?: IncidentState }) {
  const byStaff = outcome === "open" && state === "resolved";
  return (
    <span className="inline-flex items-center gap-2 whitespace-nowrap">
      <span className="size-2.5 shrink-0 rounded-[3px]" style={{ backgroundColor: byStaff ? "#9aa5a0" : OUTCOME_HEX[outcome] }} aria-hidden />
      {byStaff ? "Closed by staff" : OUTCOME_LABEL[outcome]}
    </span>
  );
}

const RESOLUTION_TEXT: Record<Resolution, string> = { real_fall: "Real fall", not_a_fall: "Not a fall", unknown: "Unknown" };

export function ResolutionText({ resolution }: { resolution: Resolution | null }) {
  if (!resolution) return <span className="text-muted-foreground">—</span>;
  return <span>{RESOLUTION_TEXT[resolution]}</span>;
}

export function SourceLabel({ simulated, className }: { simulated: boolean; className?: string }) {
  return simulated ? (
    <span className={cn("inline-flex items-center gap-1 rounded border border-dashed border-input px-1.5 py-px text-[11px] font-medium text-muted-foreground", className)}>
      <FlaskConical className="size-3" aria-hidden />
      Simulated
    </span>
  ) : (
    <span className={cn("inline-flex items-center gap-1 rounded border border-brand/40 bg-brand-soft px-1.5 py-px text-[11px] font-semibold text-brand-ink", className)}>
      <Radio className="size-3" aria-hidden />
      Live
    </span>
  );
}

const VISIT_META: Record<VisitBadgeKind, { label: (d: string) => string; color: string; tint: string }> = {
  overdue: { label: (d) => `Overdue since ${formatShortDate(d)}`, color: STATUS_HEX.serious, tint: "#fef0e8" },
  due_2_days: { label: (d) => `Visit ${relativeDay(d)}`, color: STATUS_HEX.warning, tint: "#fff4d9" },
  this_week: { label: (d) => `Visit ${relativeDay(d)}`, color: "#666666", tint: "#eef1ee" },
  scheduled: { label: (d) => `Visit ${formatShortDate(d)}`, color: "#666666", tint: "#eef1ee" },
};

export function VisitBadge({
  date,
  badge,
  pendingSuggestion,
  relative,
}: {
  date: string;
  badge: VisitBadgeKind;
  pendingSuggestion?: boolean;
  /** Say "in 14 days" instead of the date, when the date is already shown next to it. */
  relative?: boolean;
}) {
  if (pendingSuggestion) {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full bg-brand-soft px-2.5 py-0.5 text-xs font-semibold whitespace-nowrap text-brand-ink">
        <Sparkles className="size-3.5 text-brand" aria-hidden />
        Visit suggested: review
      </span>
    );
  }
  const meta = VISIT_META[badge];
  const Icon = badge === "scheduled" ? CalendarCheck : CalendarClock;
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium whitespace-nowrap text-foreground"
      style={{ backgroundColor: meta.tint }}
    >
      <Icon className="size-3.5 shrink-0" style={{ color: meta.color }} aria-hidden />
      {relative ? (badge === "overdue" ? `Overdue, ${relativeDay(date)}` : relativeDay(date)) : meta.label(date)}
    </span>
  );
}
