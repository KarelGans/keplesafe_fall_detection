import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { Footprints } from "lucide-react";
import { Button } from "@/components/ui/button";
import { PageHeader } from "@/components/PageHeader";
import { StatTile } from "@/components/StatTile";
import { Sparkline } from "@/components/Sparkline";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { SourceLabel, STATUS_META, StatusBadge, VisitBadge } from "@/components/badges";
import { useElders, useNow } from "@/api/hooks";
import { formatTime, initials, relativeTime } from "@/lib/format";
import { ROOM_LABEL } from "@/lib/colors";
import type { ElderTile } from "@/lib/types";
import { cn } from "@/lib/utils";

export function MonitoringPage() {
  const { data, isPending, isError, refetch } = useElders();
  const now = useNow(30_000);
  const highlighted = useStatusChangeHighlight(data);

  if (isPending) return <LoadingState label="Loading elders…" />;
  if (!data) return <ErrorState onRetry={() => void refetch()} />;

  return (
    <>
      <PageHeader title="Monitoring" description={`${data.length} elders, most urgent first. Tiles update by themselves.`} />
      {isError ? (
        <div className="mb-4">
          <ErrorState onRetry={() => void refetch()} />
        </div>
      ) : null}
      {data.length === 0 ? (
        <EmptyState title="No elders yet.">Add them to config/seed.json.</EmptyState>
      ) : (
        <>
          <SummaryRow tiles={data} />
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
            {data.map((tile) => (
              <ElderCard key={tile.id} tile={tile} now={now} highlighted={highlighted.has(tile.id)} />
            ))}
          </div>
        </>
      )}
    </>
  );
}

function SummaryRow({ tiles }: { tiles: ElderTile[] }) {
  const live = tiles.filter((t) => !t.simulated).length;
  const open = tiles.filter((t) => t.open_incident_id).length;
  const offline = tiles.filter((t) => t.status === "sensor_offline").length;
  const toReview = tiles.filter((t) => t.visit_suggestion_pending).length;
  const dueSoon = tiles.filter((t) => t.next_visit.badge !== "scheduled").length;
  return (
    <div className="mb-6 grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
      <StatTile label="Elders monitored" value={String(tiles.length)} note={`${live} live · ${tiles.length - live} simulated`} />
      <StatTile label="Open incidents" value={String(open)} note="Asking, emergency or nobody reached" />
      <StatTile label="Sensors offline" value={String(offline)} />
      <StatTile label="Visit suggestions to review" value={String(toReview)} note="Waiting for staff to accept, change or dismiss" />
      <StatTile label="Visits due this week" value={String(dueSoon)} note="Overdue, due soon or this week" />
    </div>
  );
}

function ElderCard({ tile: t, now, highlighted }: { tile: ElderTile; now: number; highlighted: boolean }) {
  const meta = STATUS_META[t.status];
  const urgent = t.status === "nobody_reached" || t.status === "emergency";
  return (
    <article
      className={cn(
        "relative flex flex-col gap-3 rounded-lg border bg-card p-4 transition-shadow focus-within:ring-2 focus-within:ring-ring hover:shadow-md",
        highlighted && "ks-highlight",
      )}
      style={t.status !== "ok" ? { boxShadow: `inset 3px 0 0 ${meta.color}` } : undefined}
      aria-label={`${t.name}, ${meta.label}`}
    >
      <div className="flex items-start gap-3">
        <span className="flex size-10 shrink-0 items-center justify-center rounded-full bg-brand-soft text-sm font-semibold text-brand-ink" aria-hidden>
          {initials(t.name)}
        </span>
        <div className="min-w-0 flex-1">
          <h2 className="truncate text-base leading-tight font-semibold">
            <Link to={`/elders/${t.id}`} className="after:absolute after:inset-0 after:rounded-lg focus:outline-none">
              {t.name}
            </Link>
          </h2>
          <div className="mt-0.5 text-xs text-muted-foreground">{t.age} years</div>
        </div>
        <SourceLabel simulated={t.simulated} />
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge status={t.status} className={cn(urgent && "text-sm")} />
        {t.status !== "ok" ? <span className="text-xs text-muted-foreground">since {t.status_since ? formatTime(t.status_since) : "today"}</span> : null}
      </div>

      <div className="flex items-center gap-1.5 text-sm">
        <Footprints className="size-4 shrink-0 text-muted-foreground" aria-hidden />
        {t.last_movement ? (
          <>
            <span className="font-medium">{ROOM_LABEL[t.last_movement.room_name]}</span>
            <span className="text-muted-foreground">· {relativeTime(t.last_movement.at, now)}</span>
          </>
        ) : (
          <span className="text-muted-foreground">No movement yet today</span>
        )}
      </div>

      <div>
        <div className="mb-1 flex items-baseline justify-between text-xs text-muted-foreground">
          <span>Movement today</span>
          <span>
            Falls detected today: <span className="font-semibold text-foreground">{t.detections_today}</span>
          </span>
        </div>
        <Sparkline values={t.movement_today} />
      </div>

      <div className="mt-auto flex flex-wrap items-center gap-2 border-t pt-3">
        <VisitBadge date={t.next_visit.date} badge={t.next_visit.badge} pendingSuggestion={t.visit_suggestion_pending} />
        {t.open_incident_id ? (
          <Button asChild size="sm" variant={urgent ? "destructive" : "default"} className="relative z-10 ml-auto">
            <Link to={`/incidents/${t.open_incident_id}`}>View incident</Link>
          </Button>
        ) : null}
      </div>
    </article>
  );
}

/** Highlight a tile for 5 s when its status changes (UI brief E6). */
function useStatusChangeHighlight(tiles: ElderTile[] | undefined): Set<string> {
  const previous = useRef<Map<string, string> | null>(null);
  const [highlighted, setHighlighted] = useState<Set<string>>(new Set());
  useEffect(() => {
    if (!tiles) return;
    const current = new Map(tiles.map((t) => [t.id, t.status]));
    if (previous.current) {
      const changed = tiles.filter((t) => previous.current?.get(t.id) !== t.status).map((t) => t.id);
      if (changed.length) {
        setHighlighted(new Set(changed));
        const timer = setTimeout(() => setHighlighted(new Set()), 5000);
        previous.current = current;
        return () => clearTimeout(timer);
      }
    }
    previous.current = current;
  }, [tiles]);
  return highlighted;
}
