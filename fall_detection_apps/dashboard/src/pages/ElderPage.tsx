import { useState, type ReactNode } from "react";
import { familyOnlyLabel, settings } from "@/lib/settings";
import { Link, useNavigate, useParams } from "react-router";
import {
  CalendarCheck,
  CalendarClock,
  Hospital,
  Info,
  MapPin,
  Phone,
  RefreshCw,
  Sparkles,
  UserRound,
  type LucideIcon,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card, CardAction, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { PageHeader } from "@/components/PageHeader";
import { StatTile } from "@/components/StatTile";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { OutcomeLabel, ResolutionText, SourceLabel, StatusBadge, VisitBadge } from "@/components/badges";
import { ChartCard } from "@/components/charts/ChartCard";
import { MovementChart, NightCharts, movementLegend, movementTable, nightsLegend, nightsTable } from "@/components/charts/charts";
import {
  useCheckVisitSuggestion,
  useElder,
  useElderIncidents,
  useMovement,
  useNights,
  useNow,
  useRecordVisit,
  useReviewSuggestion,
  useStats,
} from "@/api/hooks";
import { ROOM_HEX, ROOM_LABEL } from "@/lib/colors";
import {
  formatDate,
  formatDateTime,
  formatDuration,
  formatMinutes,
  formatWeekday,
  initials,
  relativeTime,
} from "@/lib/format";
import { addDaysKey, todayKey } from "@/lib/time";
import type { ElderDetail, Evidence, StatsPeriod, Urgency, VisitSuggestion } from "@/lib/types";
import { cn } from "@/lib/utils";

export function ElderPage() {
  const { id = "" } = useParams();
  const elder = useElder(id);
  if (elder.isPending) return <LoadingState label="Loading elder…" />;
  if (!elder.data) return <ErrorState message="This elder could not be loaded." onRetry={() => void elder.refetch()} />;
  const e = elder.data;

  return (
    <>
      <PageHeader
        back={{ to: "/", label: "Monitoring" }}
        title={
          <span className="flex flex-wrap items-center gap-3">
            <span className="flex size-11 items-center justify-center rounded-full bg-brand-soft text-base font-semibold text-brand-ink" aria-hidden>
              {initials(e.name)}
            </span>
            {e.name}
            <span className="text-base font-normal text-muted-foreground">{e.age} years</span>
            <StatusBadge status={e.status} />
            <SourceLabel simulated={e.simulated} />
          </span>
        }
        actions={
          e.open_incident_id ? (
            <Button asChild variant={e.status === "asking" ? "default" : "destructive"}>
              <Link to={`/incidents/${e.open_incident_id}`}>View open incident</Link>
            </Button>
          ) : null
        }
      />

      <div className="grid gap-4 lg:grid-cols-3">
        <InfoCard elder={e} />
        <RoomsCard elder={e} />
        <VisitCard elder={e} />
      </div>
      <MovementSection elder={e} />
      <StatsSection elder={e} />
      <NightsSection elder={e} />
      <RecentIncidents elderId={e.id} />
    </>
  );
}

// ---------------------------------------------------------------- information

function InfoRow({ icon: Icon, label, children }: { icon: LucideIcon; label: string; children: ReactNode }) {
  return (
    <div className="flex gap-3">
      <Icon className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden />
      <div className="min-w-0">
        <div className="text-xs text-muted-foreground">{label}</div>
        <div className="text-sm">{children}</div>
      </div>
    </div>
  );
}

function InfoCard({ elder: e }: { elder: ElderDetail }) {
  return (
    <Card className="gap-4">
      <CardHeader>
        <CardTitle>Information</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <InfoRow icon={MapPin} label="Address">
          {e.address}
        </InfoRow>
        {e.contacts.filter((c) => settings.family_calls || c.role !== "family").map((c) => (
          <InfoRow key={c.phone} icon={c.role === "hospital" ? Hospital : UserRound} label={c.role === "hospital" ? "Hospital line" : (c.relation ?? "Family")}>
            {c.role === "family" ? <span className="mr-2">{c.name}</span> : null}
            <a href={`tel:${c.phone.replace(/\s/g, "")}`} className="tabular font-medium text-brand-ink hover:underline">
              {c.phone}
            </a>
          </InfoRow>
        ))}
        <InfoRow icon={Info} label="Notes">
          {e.notes}
        </InfoRow>
      </CardContent>
    </Card>
  );
}

function RoomsCard({ elder: e }: { elder: ElderDetail }) {
  const now = useNow(30_000);
  return (
    <Card className="gap-4">
      <CardHeader>
        <CardTitle>Rooms with sensors</CardTitle>
      </CardHeader>
      <CardContent>
        <ul className="divide-y">
          {e.rooms.map((r) => (
            <li key={r.id} className="flex items-center gap-3 py-2.5">
              <span className="size-2.5 shrink-0 rounded-[3px]" style={{ backgroundColor: ROOM_HEX[r.room_name] }} aria-hidden />
              <div className="min-w-0 flex-1">
                <div className="text-sm font-medium">{ROOM_LABEL[r.room_name]}</div>
                <div className="text-xs text-muted-foreground">{r.device_id}</div>
              </div>
              <div className="text-right">
                {r.online ? (
                  <span className="inline-flex items-center gap-1.5 text-xs font-medium">
                    <span className="size-2 rounded-full bg-status-good" aria-hidden />
                    Online
                  </span>
                ) : (
                  <StatusBadge status="sensor_offline" />
                )}
                <div className="mt-0.5 text-xs text-muted-foreground">
                  {r.last_movement_at ? `Movement ${relativeTime(r.last_movement_at, now)}` : "No movement yet"}
                </div>
              </div>
            </li>
          ))}
        </ul>
        {e.phone ? (
          <div className="mt-2 flex items-center gap-2 border-t pt-3 text-sm">
            <Phone className="size-4 text-muted-foreground" aria-hidden />
            <span className="font-medium">Phone</span>
            <span className="text-xs text-muted-foreground">{e.phone.device_id}</span>
            <span className="ml-auto inline-flex items-center gap-1 text-xs">
              {e.phone.online ? (
                <>
                  <span className="size-2 rounded-full bg-status-good" aria-hidden />
                  Online
                </>
              ) : (
                <StatusBadge status="sensor_offline" label="Phone offline" />
              )}
            </span>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}

// --------------------------------------------------------------------- visits

const BASED_ON: Record<ElderDetail["next_visit"]["based_on"], string> = {
  routine: "Routine visit, every 30 days",
  accepted_suggestion: "Set by an accepted agent suggestion",
  changed_by_staff: "Date set by staff",
};

const SIGNAL_LABEL: Record<string, string> = {
  low_activity_days: "Days with little movement",
  deep_night_bedroom_nights: "Nights with bedroom movement",
  night_bathroom_high_nights: "Nights with many bathroom trips",
  false_alarms_7d: "False alarms",
  escalations_since_visit: "Escalations since the last visit",
  inactivity_alerts_since_visit: "Inactivity alerts",
  device_offline_hours: "Hours offline",
};

function EvidenceChip({ evidence: ev }: { evidence: Evidence }) {
  return (
    <span className="mt-1 inline-flex flex-wrap items-center gap-1 rounded border bg-white/80 px-1.5 py-0.5 text-[11px] text-muted-foreground">
      <span className="font-medium text-foreground">{SIGNAL_LABEL[ev.signal] ?? ev.signal}:</span>
      <span className="tabular">{ev.value}</span>
      {ev.baseline ? <span className="tabular">(usual {ev.baseline})</span> : null}
      <span>· last {ev.window_days} days</span>
    </span>
  );
}

const URGENCY_LABEL: Record<Urgency, string> = { high: "High urgency", medium: "Medium urgency", low: "Low urgency" };

function VisitCard({ elder: e }: { elder: ElderDetail }) {
  const nv = e.next_visit;
  const check = useCheckVisitSuggestion(e.id);
  return (
    <Card className="gap-4">
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <CalendarClock className="size-4 text-muted-foreground" aria-hidden />
          Visits
        </CardTitle>
        <CardAction>
          <Button variant="ghost" size="sm" onClick={() => check.mutate()} disabled={check.isPending}>
            <RefreshCw className={cn("size-3.5", check.isPending && "animate-spin")} aria-hidden />
            {check.isPending ? "Agent is checking…" : "Check again"}
          </Button>
        </CardAction>
      </CardHeader>
      <CardContent className="space-y-4">
        <div>
          <div className="text-xs text-muted-foreground">Next visit</div>
          <div className="mt-0.5 flex flex-wrap items-center gap-2">
            <span className="text-lg font-semibold">{formatDate(nv.date)}</span>
            <VisitBadge date={nv.date} badge={nv.badge} relative />
          </div>
          <div className="mt-0.5 text-xs text-muted-foreground">
            {BASED_ON[nv.based_on]}
            {nv.last_visit ? ` · Last visit ${formatDate(nv.last_visit)}` : ""}
          </div>
        </div>
        <SuggestionBlock suggestion={e.visit_suggestion} />
        <RecordVisitDialog elderId={e.id} />
      </CardContent>
    </Card>
  );
}

function SuggestionBlock({ suggestion: s }: { suggestion: VisitSuggestion | null }) {
  const [action, setAction] = useState<"accept" | "change" | "dismiss" | null>(null);
  if (!s) return <p className="text-sm text-muted-foreground">The analyst agent has not checked this elder yet.</p>;
  const who = s.source === "analyst_agent" ? "The analyst agent" : "The fallback rules";

  if (!s.visit_needed) {
    return (
      <div className="rounded-md border border-dashed px-3 py-2">
        <div className="flex items-center gap-1.5 text-sm font-medium">
          <Sparkles className="size-4 text-brand" aria-hidden />
          No visit needed right now
        </div>
        <div className="mt-0.5 text-xs text-muted-foreground">
          {who} checked on {formatDateTime(s.created_at)} and found nothing unusual.
        </div>
      </div>
    );
  }

  const pending = s.status === "pending";
  return (
    <div className={cn("rounded-md border p-3", pending ? "border-brand/30 bg-brand-soft" : "bg-muted/50")}>
      <div className="flex flex-wrap items-center gap-2">
        <Sparkles className="size-4 shrink-0 text-brand" aria-hidden />
        <span className="text-sm font-semibold">
          {who} {s.source === "analyst_agent" ? "suggests" : "suggest"} a visit by {s.visit_by ? formatDate(s.visit_by) : "—"}
        </span>
        <Badge variant="outline" className="bg-white">
          {s.urgency ? URGENCY_LABEL[s.urgency] : "—"}
        </Badge>
      </div>
      <div className="mt-0.5 text-xs text-muted-foreground">
        {s.source === "analyst_agent" ? `Analyst agent (${s.model})` : "The fixed rules (VIS-6): the agent is off, or could not answer"} · {formatDateTime(s.created_at)}
      </div>
      <ul className="mt-2 space-y-2">
        {s.reasons.map((r) => (
          <li key={r.evidence.signal} className="text-sm">
            <div>{r.finding}</div>
            <EvidenceChip evidence={r.evidence} />
          </li>
        ))}
      </ul>
      {pending ? (
        <div className="mt-3 flex flex-wrap gap-2">
          <Button size="sm" onClick={() => setAction("accept")}>
            Accept
          </Button>
          <Button size="sm" variant="outline" className="bg-white" onClick={() => setAction("change")}>
            Change date
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setAction("dismiss")}>
            Dismiss
          </Button>
        </div>
      ) : (
        <p className="mt-3 text-xs text-muted-foreground">{reviewText(s)}</p>
      )}
      {action ? <ReviewDialog key={action} suggestion={s} action={action} onClose={() => setAction(null)} /> : null}
    </div>
  );
}

function reviewText(s: VisitSuggestion): string {
  const by = s.reviewer ? ` by ${s.reviewer}` : "";
  const when = s.reviewed_at ? ` on ${formatDate(s.reviewed_at)}` : "";
  if (s.status === "accepted") return `Accepted${by}${when}. Visit on ${s.final_date ? formatDate(s.final_date) : "—"}.${s.review_note ? ` "${s.review_note}"` : ""}`;
  if (s.status === "changed") return `Date changed to ${s.final_date ? formatDate(s.final_date) : "—"}${by}${when}.${s.review_note ? ` "${s.review_note}"` : ""}`;
  return `Dismissed${by}${when}.${s.review_note ? ` "${s.review_note}"` : ""}`;
}

const REVIEW_COPY = {
  accept: { title: "Accept the visit suggestion", confirm: "Accept", description: "The next visit will be set to the suggested date." },
  change: { title: "Change the visit date", confirm: "Save date", description: "Pick the date you will visit instead." },
  dismiss: { title: "Dismiss the suggestion", confirm: "Dismiss", description: "Say why no visit is needed. The routine date stays." },
} as const;

function ReviewDialog({ suggestion, action, onClose }: { suggestion: VisitSuggestion; action: "accept" | "change" | "dismiss"; onClose: () => void }) {
  const review = useReviewSuggestion();
  const [reviewer, setReviewer] = useState("");
  const [note, setNote] = useState("");
  const [date, setDate] = useState(suggestion.visit_by ?? todayKey());
  const copy = REVIEW_COPY[action];
  const valid = reviewer.trim().length > 0 && (action !== "dismiss" || note.trim().length > 0) && (action !== "change" || date.length === 10);
  const submit = () =>
    review.mutate(
      { id: suggestion.id, action, date: action === "change" ? date : null, note: note.trim(), reviewer: reviewer.trim() },
      { onSuccess: onClose },
    );
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{copy.title}</DialogTitle>
          <DialogDescription>{copy.description}</DialogDescription>
        </DialogHeader>
        <div className="grid gap-3">
          {action === "change" ? (
            <div className="grid gap-1.5">
              <Label htmlFor="review-date">Visit date</Label>
              <Input id="review-date" type="date" value={date} min={todayKey()} onChange={(ev) => setDate(ev.target.value)} />
            </div>
          ) : null}
          <div className="grid gap-1.5">
            <Label htmlFor="review-name">Your name</Label>
            <Input id="review-name" value={reviewer} placeholder="e.g. Amy Chen" onChange={(ev) => setReviewer(ev.target.value)} />
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor="review-note">{action === "dismiss" ? "Why no visit is needed" : "Note (optional)"}</Label>
            <Textarea id="review-note" value={note} onChange={(ev) => setNote(ev.target.value)} />
          </div>
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={submit} disabled={!valid || review.isPending}>
            {copy.confirm}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function RecordVisitDialog({ elderId }: { elderId: string }) {
  const [open, setOpen] = useState(false);
  const record = useRecordVisit(elderId);
  const [date, setDate] = useState(todayKey());
  const [visitor, setVisitor] = useState("");
  const [type, setType] = useState<"care" | "device">("care");
  const [notes, setNotes] = useState("");
  const valid = visitor.trim().length > 0 && date.length === 10;
  const submit = () =>
    record.mutate(
      { date, visitor: visitor.trim(), type, notes: notes.trim() },
      {
        onSuccess: () => {
          setOpen(false);
          setVisitor("");
          setNotes("");
        },
      },
    );
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm">
          <CalendarCheck className="size-3.5" aria-hidden />
          Record visit
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Record a visit</DialogTitle>
          <DialogDescription>The next visit date resets, and signals from before the visit stop counting.</DialogDescription>
        </DialogHeader>
        <div className="grid gap-3">
          <div className="grid grid-cols-2 gap-3">
            <div className="grid gap-1.5">
              <Label htmlFor="visit-date">Date</Label>
              <Input id="visit-date" type="date" value={date} max={todayKey()} onChange={(ev) => setDate(ev.target.value)} />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="visit-type">Type</Label>
              <Select value={type} onValueChange={(v) => setType(v as "care" | "device")}>
                <SelectTrigger id="visit-type" className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="care">Care visit</SelectItem>
                  <SelectItem value="device">Device visit</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor="visit-visitor">Visitor</Label>
            <Input id="visit-visitor" value={visitor} placeholder="e.g. Amy Chen" onChange={(ev) => setVisitor(ev.target.value)} />
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor="visit-notes">Notes</Label>
            <Textarea id="visit-notes" value={notes} onChange={(ev) => setNotes(ev.target.value)} />
          </div>
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={() => setOpen(false)}>
            Cancel
          </Button>
          <Button onClick={submit} disabled={!valid || record.isPending}>
            Save visit
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// ------------------------------------------------------------------ movement

function MovementSection({ elder: e }: { elder: ElderDetail }) {
  const today = todayKey();
  const [date, setDate] = useState(today);
  const [room, setRoom] = useState("all");
  const q = useMovement(e.id, date, room);
  return (
    <section className="mt-8" aria-labelledby="movement-heading">
      <h2 id="movement-heading" className="text-lg font-semibold">
        Movement
      </h2>
      <div className="mt-2 mb-3 flex flex-wrap items-end gap-3">
        <div className="grid gap-1">
          <Label htmlFor="movement-date" className="text-xs text-muted-foreground">
            Day
          </Label>
          <Input
            id="movement-date"
            type="date"
            className="h-8 w-44"
            value={date}
            min={addDaysKey(today, -59)}
            max={today}
            onChange={(ev) => ev.target.value && setDate(ev.target.value)}
          />
        </div>
        <div className="grid gap-1">
          <Label htmlFor="movement-room" className="text-xs text-muted-foreground">
            Room
          </Label>
          <Select value={room} onValueChange={setRoom}>
            <SelectTrigger id="movement-room" size="sm" className="w-44">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All rooms</SelectItem>
              {e.rooms.map((r) => (
                <SelectItem key={r.id} value={r.id}>
                  {ROOM_LABEL[r.room_name]}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>
      {q.data ? (
        <ChartCard
          title="Movement by hour"
          description={`Minutes with movement in each hour, ${formatWeekday(date)}${date === today ? " (so far)" : ""}`}
          simulated={e.simulated}
          legend={movementLegend(q.data)}
          table={movementTable(q.data)}
          refreshing={q.isPlaceholderData}
        >
          <MovementChart data={q.data} />
        </ChartCard>
      ) : (
        <LoadingState />
      )}
    </section>
  );
}

// ---------------------------------------------------------------- statistics

const PERIOD_PREVIOUS: Record<StatsPeriod, string> = { today: "yesterday", "7d": "the 7 days before", "30d": "the 30 days before" };

function StatsSection({ elder: e }: { elder: ElderDetail }) {
  const [period, setPeriod] = useState<StatsPeriod>("7d");
  const q = useStats(e.id, period);
  const s = q.data;
  const prev = PERIOD_PREVIOUS[period];
  return (
    <section className="mt-8" aria-labelledby="stats-heading">
      <h2 id="stats-heading" className="text-lg font-semibold">
        Statistics
      </h2>
      <Tabs value={period} onValueChange={(v) => setPeriod(v as StatsPeriod)} className="mt-2 mb-3">
        <TabsList>
          <TabsTrigger value="today">Today</TabsTrigger>
          <TabsTrigger value="7d">7 days</TabsTrigger>
          <TabsTrigger value="30d">30 days</TabsTrigger>
        </TabsList>
      </Tabs>
      {s ? (
        <div className={cn("grid grid-cols-2 gap-3 md:grid-cols-4 2xl:grid-cols-7", q.isPlaceholderData && "opacity-50")}>
          <StatTile label="Detections" value={String(s.detections.value)} delta={{ ...s.detections, goodWhen: "down", periodLabel: prev }} />
          <StatTile label="Confirmed falls" value={String(s.confirmed_falls.value)} delta={{ ...s.confirmed_falls, goodWhen: "down", periodLabel: prev }} />
          <StatTile label="False alarms" value={String(s.false_alarms.value)} delta={{ ...s.false_alarms, goodWhen: "down", periodLabel: prev }} />
          <StatTile label="Hospital calls" value={String(s.hospital_calls.value)} delta={{ ...s.hospital_calls, goodWhen: "down", periodLabel: prev }} />
          <StatTile label={familyOnlyLabel()} value={String(s.family_only_calls.value)} delta={{ ...s.family_only_calls, goodWhen: "down", periodLabel: prev }} />
          <StatTile
            label="Median answer time"
            value={formatDuration(s.median_answer_s.value)}
            delta={
              s.median_answer_s.value !== null && s.median_answer_s.previous !== null
                ? { value: s.median_answer_s.value, previous: s.median_answer_s.previous, goodWhen: "down", periodLabel: prev, format: (n) => formatDuration(n) }
                : undefined
            }
          />
          <StatTile
            label="Active time per day"
            value={formatMinutes(s.active_min_per_day.value)}
            note={`14-day average: ${formatMinutes(s.active_min_per_day.baseline_14d)}`}
          />
        </div>
      ) : (
        <LoadingState />
      )}
      {e.simulated ? <p className="mt-2 text-xs text-muted-foreground">Simulated data.</p> : null}
    </section>
  );
}

// -------------------------------------------------------------------- nights

function NightsSection({ elder: e }: { elder: ElderDetail }) {
  const q = useNights(e.id);
  return (
    <section className="mt-8" aria-labelledby="nights-heading">
      <h2 id="nights-heading" className="text-lg font-semibold">
        Nights
      </h2>
      <p className="mt-1 mb-3 text-sm text-muted-foreground">
        The last 14 nights against the 14 nights before them. The analyst agent reads the same numbers, so you can check its
        suggestions here.
      </p>
      {q.data ? (
        <ChartCard
          title="Night activity"
          description="Bedroom movement in the deep night, and bathroom visits at night"
          simulated={e.simulated}
          legend={nightsLegend(q.data)}
          table={nightsTable(q.data)}
        >
          <NightCharts data={q.data} />
        </ChartCard>
      ) : (
        <LoadingState />
      )}
    </section>
  );
}

// ----------------------------------------------------------------- incidents

function RecentIncidents({ elderId }: { elderId: string }) {
  const q = useElderIncidents(elderId);
  const navigate = useNavigate();
  return (
    <section className="mt-8 mb-4" aria-labelledby="recent-heading">
      <h2 id="recent-heading" className="mb-3 text-lg font-semibold">
        Recent incidents
      </h2>
      {!q.data ? (
        <LoadingState />
      ) : q.data.length === 0 ? (
        <EmptyState title="No incidents yet." />
      ) : (
        <div className="rounded-lg border bg-card">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Time</TableHead>
                <TableHead>Room</TableHead>
                <TableHead>Outcome</TableHead>
                <TableHead>Resolution</TableHead>
                <TableHead>Elder said</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {q.data.map((i) => (
                <TableRow key={i.id} className="cursor-pointer" onClick={() => navigate(`/incidents/${i.id}`)}>
                  <TableCell className="tabular">
                    <Link to={`/incidents/${i.id}`} className="font-medium text-brand-ink hover:underline" onClick={(ev) => ev.stopPropagation()}>
                      {formatDateTime(i.opened_at)}
                    </Link>
                  </TableCell>
                  <TableCell>{ROOM_LABEL[i.room_name]}</TableCell>
                  <TableCell>
                    <OutcomeLabel outcome={i.outcome} state={i.state} />
                  </TableCell>
                  <TableCell>
                    <ResolutionText resolution={i.resolution} />
                  </TableCell>
                  <TableCell className="max-w-64 truncate text-muted-foreground">{i.answer ? `"${i.answer}"` : "No answer"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </section>
  );
}
