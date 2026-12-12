import { cn } from "@/lib/utils";

interface Delta {
  value: number;
  previous: number;
  /** Which direction is good news: "down" for false alarms, "up" for activity. */
  goodWhen: "up" | "down" | "neutral";
  periodLabel: string;
  format?: (n: number) => string;
}

interface StatTileProps {
  label: string;
  value: string;
  delta?: Delta;
  note?: string;
  className?: string;
}

// Dataviz stat-tile contract: label (sentence case) · value (semibold,
// proportional figures) · optional delta vs a named period.
export function StatTile({ label, value, delta, note, className }: StatTileProps) {
  return (
    <div className={cn("rounded-lg border bg-card px-4 py-3", className)}>
      <div className="text-xs font-medium text-muted-foreground">{label}</div>
      <div className="mt-1 text-2xl font-semibold tracking-tight text-foreground">{value}</div>
      {delta ? <DeltaLine delta={delta} /> : null}
      {note ? <div className="mt-1 text-xs text-muted-foreground">{note}</div> : null}
    </div>
  );
}

function DeltaLine({ delta }: { delta: Delta }) {
  const diff = delta.value - delta.previous;
  const fmt = delta.format ?? ((n: number) => String(Math.round(n * 10) / 10));
  if (diff === 0) return <div className="mt-1 text-xs text-muted-foreground">No change vs {delta.periodLabel}</div>;
  const up = diff > 0;
  const good = delta.goodWhen === "neutral" ? null : (up && delta.goodWhen === "up") || (!up && delta.goodWhen === "down");
  return (
    <div
      className={cn(
        "mt-1 text-xs font-medium",
        good === null ? "text-muted-foreground" : good ? "text-delta-good" : "text-delta-bad",
      )}
    >
      <span aria-hidden>{up ? "▲" : "▼"}</span> {fmt(Math.abs(diff))} vs {delta.periodLabel}
      <span className="sr-only">{up ? " (up)" : " (down)"}</span>
    </div>
  );
}
