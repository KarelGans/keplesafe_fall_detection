import { useState } from "react";
import { useParams } from "react-router";
import {
  Activity,
  AudioLines,
  Bot,
  CircleCheck,
  CircleDot,
  GitBranch,
  Hospital,
  MessageCircleQuestionMark,
  Mic,
  Phone,
  PhoneOff,
  Timer,
  UserRound,
  type LucideIcon,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { PageHeader } from "@/components/PageHeader";
import { ErrorState, LoadingState } from "@/components/states";
import { CallStatusBadge, OutcomeLabel, ResolutionText, SourceLabel, StateBadge } from "@/components/badges";
import { useEscalateIncident, useIncident, useNow, useResolveIncident } from "@/api/hooks";
import { ROOM_LABEL, STATUS_HEX } from "@/lib/colors";
import { formatCountdown, formatDateTime, formatTimeSec } from "@/lib/format";
import type { CallRow, IncidentDetail, RecordingRow, Resolution, TimelineKind } from "@/lib/types";
import { cn } from "@/lib/utils";
import { helpWords } from "@/lib/settings";

export function IncidentPage() {
  const { id = "" } = useParams();
  const q = useIncident(id);
  if (q.isPending) return <LoadingState label="Loading incident…" />;
  if (!q.data) return <ErrorState message="This incident could not be loaded." onRetry={() => void q.refetch()} />;
  const i = q.data;
  const nobodyReached = i.flags.includes("nobody_reached") && i.state === "escalated";

  return (
    <>
      <PageHeader
        back={{ to: `/elders/${i.elder_id}`, label: i.elder_name }}
        title={
          <span className="flex flex-wrap items-center gap-3">
            {i.elder_name}: {ROOM_LABEL[i.room_name]}
            <StateBadge state={i.state} nobodyReached={i.flags.includes("nobody_reached")} className="text-sm" />
            <SourceLabel simulated={i.source === "simulated"} />
          </span>
        }
        description={
          <>
            Incident {i.id} · started {formatDateTime(i.opened_at)} · outcome <OutcomeLabel outcome={i.outcome} state={i.state} />
            {i.flags.includes("nobody_reached") ? " · no call connected" : ""}
            {i.flags.includes("fell_not_hurt") ? " · they fell but say they are not hurt: check on them" : ""}
            {i.flags.includes("ok_without_movement") ? " · said OK, but the radar saw no movement: check on them" : ""}
          </>
        }
      />
      <Countdown incident={i} />
      {nobodyReached ? <NobodyReachedPanel calls={i.calls} /> : null}
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <TimelineCard incident={i} />
        </div>
        <div className="space-y-4">
          <RecordingsCard incident={i} />
          {canEscalate(i) ? <EscalateCard incident={i} /> : null}
          <CallsCard calls={i.calls} />
          <ResolveCard incident={i} />
          <DetectionCard incident={i} />
          {i.agent ? <AgentCard agent={i.agent} /> : null}
        </div>
      </div>
    </>
  );
}

function Countdown({ incident: i }: { incident: IncidentDetail }) {
  const now = useNow(500);
  if (!i.deadline_at) return null;
  const remaining = new Date(i.deadline_at).getTime() - now;
  const text =
    i.state === "move_check"
      ? "Movement check ends in"
      : i.state === "get_up"
        ? "Calls go out unless they answer in"
        : "Calls go out unless they answer in";
  return (
    <div className="mb-4 flex items-center gap-3 rounded-lg border bg-card px-4 py-3" role="timer" aria-live="off">
      <Timer className="size-5 text-status-serious" aria-hidden />
      <span className="text-sm">{remaining > 0 ? text : "Next step is due now"}</span>
      {remaining > 0 ? <span className="tabular text-2xl font-semibold">{formatCountdown(remaining)}</span> : null}
      <span className="ml-auto text-xs text-muted-foreground">The server runs the timers, so this happens even if the phone goes silent.</span>
    </div>
  );
}

function NobodyReachedPanel({ calls }: { calls: CallRow[] }) {
  return (
    <section className="mb-4 rounded-lg border-2 border-status-critical bg-[#fdecec] p-4" role="alert" aria-label="Nobody reached">
      <div className="flex items-center gap-2 text-base font-semibold">
        <PhoneOff className="size-5 text-status-critical" aria-hidden />
        Nobody was reached. Call them yourself now.
      </div>
      <ul className="mt-3 flex flex-wrap gap-x-10 gap-y-3">
        {calls.map((c) => (
          <li key={c.phone}>
            <div className="text-xs text-muted-foreground">{c.name}</div>
            <a href={`tel:${c.phone.replace(/\s/g, "")}`} className="tabular text-2xl font-semibold text-foreground hover:underline">
              {c.phone}
            </a>
          </li>
        ))}
      </ul>
    </section>
  );
}

const KIND_META: Record<TimelineKind, { label: string; Icon: LucideIcon }> = {
  detection: { label: "Radar", Icon: Activity },
  question: { label: "Phone asked", Icon: MessageCircleQuestionMark },
  say: { label: "Phone said", Icon: MessageCircleQuestionMark },
  answer: { label: "Elder said", Icon: Mic },
  decision: { label: "Decision", Icon: GitBranch },
  call: { label: "Call", Icon: Phone },
  agent: { label: "Conversation agent", Icon: Bot },
  state: { label: "Update", Icon: CircleDot },
  resolve: { label: "Resolved", Icon: CircleCheck },
};

function TimelineCard({ incident: i }: { incident: IncidentDetail }) {
  return (
    <Card className="gap-4">
      <CardHeader>
        <CardTitle>Timeline</CardTitle>
      </CardHeader>
      <CardContent>
        <ol className="relative space-y-4 before:absolute before:top-2 before:bottom-2 before:left-[15px] before:w-px before:bg-border">
          {i.timeline.map((t, idx) => {
            const meta = KIND_META[t.kind];
            const escalation = t.kind === "decision" && t.text.startsWith("Escalated");
            return (
              <li key={idx} className="relative flex gap-3">
                <span
                  className={cn(
                    "relative z-10 flex size-8 shrink-0 items-center justify-center rounded-full border bg-white",
                    escalation && "border-status-critical",
                  )}
                  aria-hidden
                >
                  <meta.Icon className="size-4" style={{ color: escalation ? STATUS_HEX.critical : "#666666" }} />
                </span>
                <div className="min-w-0 flex-1 pt-0.5">
                  <div className="flex flex-wrap items-baseline gap-x-2 text-xs text-muted-foreground">
                    <span className="tabular">{formatTimeSec(t.at)}</span>
                    <span className="font-medium text-foreground">{meta.label}</span>
                  </div>
                  <div className={cn("text-sm", t.kind === "answer" && "font-medium", escalation && "font-semibold")}>
                    {t.kind === "question" || t.kind === "say" ? `"${t.text}"` : t.text}
                  </div>
                  {t.kind === "answer" && typeof t.data?.recording_id === "number" ? (
                    <TimelineRecording recording={(i.recordings ?? []).find((r) => r.id === t.data?.recording_id)} />
                  ) : null}
                  {t.kind === "answer" && t.data && typeof t.data.class === "string" ? (
                    <div className="mt-1 flex flex-wrap gap-1.5 text-[11px] text-muted-foreground">
                      <span className="rounded border px-1.5 py-px">Classified as {t.data.class.replace("_", " ")}</span>
                      {typeof t.data.confidence === "number" ? (
                        <span className="rounded border px-1.5 py-px tabular">Confidence {Math.round(t.data.confidence * 100)}%</span>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              </li>
            );
          })}
        </ol>
      </CardContent>
    </Card>
  );
}

function TimelineRecording({ recording }: { recording: RecordingRow | undefined }) {
  if (!recording) return <div className="mt-1 text-xs text-muted-foreground">Recording deleted (resolved as not a fall).</div>;
  return <audio controls preload="none" src={recording.url} className="mt-1 h-8 w-full max-w-sm" aria-label="Play the recorded answer" />;
}

/** What the agent heard in each recording: the "agent" step that follows its "answer" step. */
function heardIn(i: IncidentDetail, recordingId: number): string | null {
  const at = i.timeline.findIndex((t) => t.kind === "answer" && t.data?.recording_id === recordingId);
  if (at < 0) return null;
  const next = i.timeline.slice(at + 1).find((t) => t.kind === "agent" || t.kind === "answer");
  const heard = next?.kind === "agent" ? next.data?.heard : null;
  return typeof heard === "string" && heard ? heard : null;
}

function RecordingsCard({ incident: i }: { incident: IncidentDetail }) {
  const recordings = i.recordings ?? [];
  const deleted = i.timeline.some((t) => t.kind === "resolve" && typeof t.data?.recordings_deleted === "number");
  if (recordings.length === 0 && !deleted) return null;
  return (
    <Card className="gap-4">
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <AudioLines className="size-4 text-muted-foreground" aria-hidden />
          Recordings
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        {recordings.length === 0 ? (
          <p className="text-sm text-muted-foreground">Deleted when it was resolved as not a fall.</p>
        ) : (
          <>
            <p className="text-xs text-muted-foreground">
              Every answer the phone recorded, in order. Listen before you decide. They stay on this laptop, and are deleted if
              the incident is resolved as not a fall.
            </p>
            <ol className="space-y-3">
              {recordings.map((r, n) => {
                const heard = heardIn(i, r.id);
                return (
                  <li key={r.id} className="space-y-1">
                    <div className="flex flex-wrap items-baseline justify-between gap-x-2 text-xs text-muted-foreground">
                      <span>
                        <span className="font-medium text-foreground">Answer {n + 1}</span> · <span className="tabular">{formatTimeSec(r.at)}</span>
                      </span>
                      <span className="tabular">
                        {r.seconds.toFixed(1)} s{r.speech === false ? " · no voice heard" : ""}
                      </span>
                    </div>
                    <audio controls preload="none" src={r.url} className="h-9 w-full" aria-label={`Play answer ${n + 1}`} />
                    {heard ? <p className="text-xs text-muted-foreground">The agent heard: "{heard}"</p> : null}
                  </li>
                );
              })}
            </ol>
          </>
        )}
      </CardContent>
    </Card>
  );
}

/** Staff can call for help while the phone is still asking, or open again what the system closed by itself. */
function canEscalate(i: IncidentDetail) {
  return i.source === "live" && ["asking", "get_up", "move_check", "closed"].includes(i.state);
}

function EscalateCard({ incident: i }: { incident: IncidentDetail }) {
  const escalate = useEscalateIncident(i.id);
  const [by, setBy] = useState("");
  const [note, setNote] = useState("");
  const [confirming, setConfirming] = useState(false);
  const reopen = i.state === "closed";
  return (
    <Card className="gap-4 border-status-critical/40">
      <CardHeader>
        <CardTitle>Call for help now</CardTitle>
      </CardHeader>
      <CardContent className="grid gap-3">
        <p className="text-sm text-muted-foreground">
          {reopen
            ? `The system closed this by itself. If what you hear worries you, open it again: ${helpWords()} ${helpWords().includes(" and ") ? "are" : "is"} called.`
            : `If what you hear worries you, call ${helpWords()} now, without waiting for the phone's questions.`}
        </p>
        <div className="grid gap-1.5">
          <Label htmlFor="escalate-note">Why (optional)</Label>
          <Textarea id="escalate-note" value={note} onChange={(ev) => setNote(ev.target.value)} placeholder="e.g. She sounds confused" />
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="escalate-name">Your name</Label>
          <Input id="escalate-name" value={by} onChange={(ev) => setBy(ev.target.value)} placeholder="e.g. Amy Chen" />
        </div>
        <Button variant="destructive" onClick={() => setConfirming(true)} disabled={!by.trim()}>
          {reopen ? "Open again and call for help" : `Call ${helpWords()}`}
        </Button>
        {escalate.error ? <p className="text-sm text-status-critical">{escalate.error.message}</p> : null}
      </CardContent>
      <Dialog open={confirming} onOpenChange={setConfirming}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Call {helpWords()} now?</DialogTitle>
            <DialogDescription>
              {i.elder_name}, {ROOM_LABEL[i.room_name].toLowerCase()}: the phone tells them help is coming, and{" "}
              {helpWords().includes(" and ") ? "both numbers are" : "the hospital line is"} called{reopen ? ". The incident opens again" : ""}.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setConfirming(false)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              disabled={escalate.isPending}
              onClick={() =>
                escalate.mutate({ escalated_by: by.trim(), note: note.trim() }, { onSettled: () => setConfirming(false) })
              }
            >
              Yes, call now
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Card>
  );
}

function CallsCard({ calls }: { calls: CallRow[] }) {
  return (
    <Card className="gap-4">
      <CardHeader>
        <CardTitle>Calls</CardTitle>
      </CardHeader>
      <CardContent>
        {calls.length === 0 ? (
          <p className="text-sm text-muted-foreground">No calls. Calls start only when the incident escalates.</p>
        ) : (
          <ul className="divide-y">
            {calls.map((c) => (
              <li key={`${c.role}-${c.phone}`} className="flex items-start gap-3 py-2.5">
                {c.role === "hospital" ? (
                  <Hospital className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden />
                ) : (
                  <UserRound className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden />
                )}
                <div className="min-w-0 flex-1">
                  <div className="text-sm font-medium">{c.name}</div>
                  <a href={`tel:${c.phone.replace(/\s/g, "")}`} className="tabular text-xs text-brand-ink hover:underline">
                    {c.phone}
                  </a>
                  <div className="text-xs text-muted-foreground">
                    {c.purpose === "family_only" ? "Family-only call" : "Escalation call"} · attempt {c.attempts} of 3
                  </div>
                </div>
                <CallStatusBadge status={c.status} />
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

function DetectionCard({ incident: i }: { incident: IncidentDetail }) {
  const rows: [string, string][] = [
    ["Fall at", i.fall_at ? formatDateTime(i.fall_at) : "—"],
    ["Incident opened", formatDateTime(i.opened_at)],
    ["Room", ROOM_LABEL[i.room_name]],
    ...(i.closed_at ? [["Closed", formatDateTime(i.closed_at)] as [string, string]] : []),
  ];
  return (
    <Card className="gap-4">
      <CardHeader>
        <CardTitle>Detection</CardTitle>
      </CardHeader>
      <CardContent>
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
          {rows.map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="text-muted-foreground">{k}</dt>
              <dd className="tabular">{v}</dd>
            </div>
          ))}
        </dl>
      </CardContent>
    </Card>
  );
}

function AgentCard({ agent }: { agent: NonNullable<IncidentDetail["agent"]> }) {
  return (
    <Card className="gap-4">
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Bot className="size-4 text-muted-foreground" aria-hidden />
          What the conversation agent learned
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-2 text-sm">
        <p>
          Pain: {agent.pain} · Can get up: {agent.can_get_up}
          {agent.severity ? ` · Severity: ${agent.severity}` : ""}
        </p>
        {agent.notes && agent.notes.length > 0 ? (
          <div>
            <p className="font-medium">Noted while staying with them</p>
            <ul className="list-disc space-y-0.5 pl-5 text-muted-foreground">
              {agent.notes.map((note, i) => (
                <li key={i}>{note}</li>
              ))}
            </ul>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}

const RESOLUTION_OPTIONS: { value: Resolution; label: string }[] = [
  { value: "real_fall", label: "Real fall" },
  { value: "not_a_fall", label: "Not a fall" },
  { value: "unknown", label: "Unknown" },
];

function ResolveCard({ incident: i }: { incident: IncidentDetail }) {
  const resolve = useResolveIncident(i.id);
  const [resolution, setResolution] = useState<Resolution | "">("");
  const [note, setNote] = useState("");
  const [reviewer, setReviewer] = useState("");
  const [confirming, setConfirming] = useState(false);

  if (i.state === "resolved") {
    return (
      <Card className="gap-4">
        <CardHeader>
          <CardTitle>Resolution</CardTitle>
        </CardHeader>
        <CardContent className="space-y-1 text-sm">
          <div>
            <ResolutionText resolution={i.resolution} />
            {i.resolved_by ? <span className="text-muted-foreground"> · by {i.resolved_by}</span> : null}
          </div>
          {i.resolution_note ? <p className="text-muted-foreground">"{i.resolution_note}"</p> : null}
        </CardContent>
      </Card>
    );
  }
  const closed = i.state === "closed";
  if (closed && i.source !== "live" && !i.resolution) {
    return (
      <Card className="gap-4">
        <CardHeader>
          <CardTitle>Resolution</CardTitle>
        </CardHeader>
        <CardContent className="text-sm text-muted-foreground">Closed automatically.</CardContent>
      </Card>
    );
  }

  const valid = resolution !== "" && reviewer.trim().length > 0;
  const title = closed ? "Label what happened" : i.state === "escalated" ? "Resolve this incident" : "Resolve it without calling";
  const recordings = (i.recordings ?? []).length;
  return (
    <Card className={cn("gap-4", i.state === "escalated" && "border-status-critical/40")}>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
      </CardHeader>
      <CardContent className="grid gap-3">
        {closed ? (
          <p className="text-sm text-muted-foreground">
            The system closed this by itself.{" "}
            {i.resolution ? (
              <>
                Labeled <ResolutionText resolution={i.resolution} />
                {i.resolved_by ? ` by ${i.resolved_by}` : ""}.
              </>
            ) : (
              "Label it after you have listened."
            )}
          </p>
        ) : null}
        <div className="grid gap-1.5">
          <Label htmlFor="resolve-outcome">What happened</Label>
          <Select value={resolution} onValueChange={(v) => setResolution(v as Resolution)}>
            <SelectTrigger id="resolve-outcome" className="w-full">
              <SelectValue placeholder="Choose an outcome" />
            </SelectTrigger>
            <SelectContent>
              {RESOLUTION_OPTIONS.map((o) => (
                <SelectItem key={o.value} value={o.value}>
                  {o.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="resolve-note">Note (optional)</Label>
          <Textarea id="resolve-note" value={note} onChange={(ev) => setNote(ev.target.value)} placeholder="e.g. Found her on the floor, no injury." />
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="resolve-name">Your name</Label>
          <Input id="resolve-name" value={reviewer} onChange={(ev) => setReviewer(ev.target.value)} placeholder="e.g. Amy Chen" />
        </div>
        <Button onClick={() => setConfirming(true)} disabled={!valid}>
          {closed ? "Save the label" : "Resolve"}
        </Button>
        <p className="text-xs text-muted-foreground">
          The outcome becomes a label that helps improve the fall detector.
          {recordings > 0 ? " Not a fall deletes the recordings; a real fall or unknown keeps them." : ""}
        </p>
      </CardContent>
      <Dialog open={confirming} onOpenChange={setConfirming}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{closed ? "Save this label?" : "Resolve this incident?"}</DialogTitle>
            <DialogDescription>
              {i.elder_name}, {ROOM_LABEL[i.room_name].toLowerCase()}: marked as {RESOLUTION_OPTIONS.find((o) => o.value === resolution)?.label.toLowerCase()}.{" "}
              {closed ? "It stays closed." : "This closes the alert on every screen, and the phone stops asking."}
              {resolution === "not_a_fall" && recordings > 0 ? ` Its ${recordings} recording${recordings === 1 ? "" : "s"} will be deleted.` : ""}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setConfirming(false)}>
              Cancel
            </Button>
            <Button
              disabled={resolve.isPending}
              onClick={() =>
                resolution &&
                resolve.mutate({ resolution, note: note.trim(), resolved_by: reviewer.trim() }, { onSuccess: () => setConfirming(false) })
              }
            >
              {closed ? "Yes, save" : "Yes, resolve"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Card>
  );
}
