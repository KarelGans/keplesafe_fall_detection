import { useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { ArrowDown, ArrowUp, ArrowUpDown, Download, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { PageHeader } from "@/components/PageHeader";
import { StatTile } from "@/components/StatTile";
import { EmptyState, LoadingState } from "@/components/states";
import { OutcomeLabel, ResolutionText, SourceLabel } from "@/components/badges";
import { ChartCard } from "@/components/charts/ChartCard";
import {
  HourChart,
  OutcomePerDayChart,
  RoomRankChart,
  hourTable,
  outcomeLegend,
  outcomeTable,
  roomTable,
} from "@/components/charts/charts";
import { api } from "@/api/client";
import { useAnalytics, useElders, useIncidentList } from "@/api/hooks";
import { OUTCOME_LABEL, OUTCOME_ORDER, ROOM_LABEL, ROOM_ORDER } from "@/lib/colors";
import { formatDate, formatDateTime, formatDuration, formatPercent } from "@/lib/format";
import { addDaysKey, todayKey } from "@/lib/time";
import type { AnalyticsFilters, IncidentRow, IncidentSortKey, Outcome, RoomKind, Source } from "@/lib/types";
import { cn } from "@/lib/utils";

const PRESETS = [
  { key: "today", label: "Today", days: 1 },
  { key: "7d", label: "Last 7 days", days: 7 },
  { key: "30d", label: "Last 30 days", days: 30 },
  { key: "60d", label: "Last 60 days", days: 60 },
] as const;

const PAGE_SIZE = 25;

function pickOne<T extends string>(value: string | null, allowed: readonly T[], fallback: T): T {
  return value && (allowed as readonly string[]).includes(value) ? (value as T) : fallback;
}

/** Filters live in the URL, so a view can be bookmarked (US-4.1). */
function useFilters() {
  const [params, setParams] = useSearchParams();
  const today = todayKey();
  const filters: AnalyticsFilters = useMemo(
    () => ({
      from: params.get("from") ?? addDaysKey(today, -29),
      to: params.get("to") ?? today,
      elder: params.get("elder") ?? "all",
      room: pickOne<RoomKind | "all">(params.get("room"), ["all", ...ROOM_ORDER], "all"),
      outcome: pickOne<Outcome | "all">(params.get("outcome"), ["all", ...OUTCOME_ORDER], "all"),
      source: pickOne<Source | "all">(params.get("source"), ["all", "live", "simulated"], "all"),
    }),
    [params, today],
  );
  const update = (patch: Partial<AnalyticsFilters>) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(patch)) if (v !== undefined) next.set(k, v);
    setParams(next, { replace: true });
  };
  const reset = () => setParams(new URLSearchParams(), { replace: true });
  return { filters, update, reset };
}

export function AnalyticsPage() {
  const { filters, update, reset } = useFilters();
  const analytics = useAnalytics(filters);
  const simulated = filters.source !== "live";

  return (
    <>
      <PageHeader title="Analytics" description="All incidents. The filters apply to every number, chart and table below them." />
      <FilterBar filters={filters} update={update} reset={reset} />
      {!analytics.data ? (
        <LoadingState />
      ) : (
        <div className={cn("space-y-4 transition-opacity", analytics.isPlaceholderData && "opacity-50")}>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
            <StatTile label="Total incidents" value={String(analytics.data.kpis.total)} note={`${formatDate(filters.from)} – ${formatDate(filters.to)}`} />
            <StatTile label="Confirmed falls" value={String(analytics.data.kpis.confirmed_falls)} note="Said they fell, or resolved as a real fall" />
            <StatTile
              label="False alarms"
              value={String(analytics.data.kpis.false_alarms)}
              note={`${formatPercent(analytics.data.kpis.false_alarm_rate)} of incidents`}
            />
            <StatTile label="Median time from fall to question" value={formatDuration(analytics.data.kpis.median_fall_to_question_s)} note="Target ≤ 3 s" />
            <StatTile label="Median time from escalation to call" value={formatDuration(analytics.data.kpis.median_escalation_to_call_s)} note="Until a call connects" />
          </div>
          <ChartCard
            title="Incidents per day, by outcome"
            simulated={simulated}
            legend={outcomeLegend()}
            table={outcomeTable(analytics.data.per_day)}
          >
            <OutcomePerDayChart data={analytics.data.per_day} />
          </ChartCard>
          <div className="grid gap-4 lg:grid-cols-2">
            <ChartCard title="Incidents by hour of day" description="When falls and false alarms happen" simulated={simulated} table={hourTable(analytics.data.by_hour)}>
              <HourChart data={analytics.data.by_hour} />
            </ChartCard>
            <ChartCard title="Incidents by room" description="Which rooms raise the most alarms" simulated={simulated} table={roomTable(analytics.data.by_room)}>
              {analytics.data.by_room.length ? (
                <RoomRankChart data={analytics.data.by_room} />
              ) : (
                <p className="py-8 text-center text-sm text-muted-foreground">No incidents match these filters.</p>
              )}
            </ChartCard>
          </div>
          <IncidentTable filters={filters} />
        </div>
      )}
    </>
  );
}

function FilterBar({
  filters,
  update,
  reset,
}: {
  filters: AnalyticsFilters;
  update: (patch: Partial<AnalyticsFilters>) => void;
  reset: () => void;
}) {
  const elders = useElders();
  const today = todayKey();
  const preset = PRESETS.find((p) => filters.to === today && filters.from === addDaysKey(today, -(p.days - 1)))?.key ?? "custom";
  return (
    <div className="mb-6 flex flex-wrap items-end gap-3" role="group" aria-label="Filters">
      <Field label="Date range" htmlFor="f-range">
        <Select
          value={preset}
          onValueChange={(v) => {
            const p = PRESETS.find((x) => x.key === v);
            if (p) update({ from: addDaysKey(today, -(p.days - 1)), to: today });
          }}
        >
          <SelectTrigger id="f-range" size="sm" className="w-40">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {PRESETS.map((p) => (
              <SelectItem key={p.key} value={p.key}>
                {p.label}
              </SelectItem>
            ))}
            <SelectItem value="custom">Custom</SelectItem>
          </SelectContent>
        </Select>
      </Field>
      <Field label="From" htmlFor="f-from">
        <Input id="f-from" type="date" className="h-8 w-40" value={filters.from} max={filters.to} onChange={(e) => e.target.value && update({ from: e.target.value })} />
      </Field>
      <Field label="To" htmlFor="f-to">
        <Input id="f-to" type="date" className="h-8 w-40" value={filters.to} min={filters.from} max={today} onChange={(e) => e.target.value && update({ to: e.target.value })} />
      </Field>
      <Field label="Elder" htmlFor="f-elder">
        <Select value={filters.elder} onValueChange={(v) => update({ elder: v })}>
          <SelectTrigger id="f-elder" size="sm" className="w-48">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All elders</SelectItem>
            {(elders.data ?? [])
              .slice()
              .sort((a, b) => a.name.localeCompare(b.name))
              .map((e) => (
                <SelectItem key={e.id} value={e.id}>
                  {e.name}
                  {e.simulated ? "" : " (live)"}
                </SelectItem>
              ))}
          </SelectContent>
        </Select>
      </Field>
      <Field label="Room" htmlFor="f-room">
        <Select value={filters.room} onValueChange={(v) => update({ room: v as RoomKind | "all" })}>
          <SelectTrigger id="f-room" size="sm" className="w-36">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All rooms</SelectItem>
            {ROOM_ORDER.map((r) => (
              <SelectItem key={r} value={r}>
                {ROOM_LABEL[r]}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </Field>
      <Field label="Outcome" htmlFor="f-outcome">
        <Select value={filters.outcome} onValueChange={(v) => update({ outcome: v as Outcome | "all" })}>
          <SelectTrigger id="f-outcome" size="sm" className="w-40">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All outcomes</SelectItem>
            {OUTCOME_ORDER.map((o) => (
              <SelectItem key={o} value={o}>
                {OUTCOME_LABEL[o]}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </Field>
      <Field label="Source" htmlFor="f-source">
        <Select value={filters.source} onValueChange={(v) => update({ source: v as Source | "all" })}>
          <SelectTrigger id="f-source" size="sm" className="w-44">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">Live and simulated</SelectItem>
            <SelectItem value="live">Live only</SelectItem>
            <SelectItem value="simulated">Simulated only</SelectItem>
          </SelectContent>
        </Select>
      </Field>
      <Button variant="ghost" size="sm" onClick={reset}>
        <RotateCcw className="size-3.5" aria-hidden />
        Reset
      </Button>
    </div>
  );
}

function Field({ label, htmlFor, children }: { label: string; htmlFor: string; children: React.ReactNode }) {
  return (
    <div className="grid gap-1">
      <Label htmlFor={htmlFor} className="text-xs text-muted-foreground">
        {label}
      </Label>
      {children}
    </div>
  );
}

const COLUMNS: { key: IncidentSortKey | null; label: string }[] = [
  { key: "opened_at", label: "Time" },
  { key: "elder_name", label: "Elder" },
  { key: "room_name", label: "Room" },
  { key: null, label: "Source" },
  { key: "outcome", label: "Outcome" },
  { key: null, label: "Resolution" },
  { key: null, label: "Elder said" },
  { key: null, label: "Calls" },
];

function IncidentTable({ filters }: { filters: AnalyticsFilters }) {
  const [sort, setSort] = useState<IncidentSortKey>("opened_at");
  const [dir, setDir] = useState<"asc" | "desc">("desc");
  const [page, setPage] = useState(0);
  const filterKey = JSON.stringify(filters);
  const [lastKey, setLastKey] = useState(filterKey);
  if (lastKey !== filterKey) {
    setLastKey(filterKey);
    setPage(0);
  }
  const q = useIncidentList(filters, sort, dir, page, PAGE_SIZE);
  const navigate = useNavigate();
  const total = q.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  const toggleSort = (key: IncidentSortKey) => {
    if (key === sort) setDir(dir === "asc" ? "desc" : "asc");
    else {
      setSort(key);
      setDir(key === "opened_at" ? "desc" : "asc");
    }
  };

  return (
    <section className="rounded-lg border bg-card" aria-labelledby="incident-table-heading">
      <div className="flex flex-wrap items-center gap-3 border-b px-4 py-3">
        <h3 id="incident-table-heading" className="text-sm font-semibold">
          Incidents
        </h3>
        <span className="text-xs text-muted-foreground">{total} matching</span>
        <Button variant="outline" size="sm" className="ml-auto" onClick={() => void exportCsv(filters)} disabled={total === 0}>
          <Download className="size-3.5" aria-hidden />
          Export CSV
        </Button>
      </div>
      {!q.data ? (
        <LoadingState />
      ) : total === 0 ? (
        <div className="p-4">
          <EmptyState title="No incidents match these filters." />
        </div>
      ) : (
        <>
          <Table>
            <TableHeader>
              <TableRow>
                {COLUMNS.map((c) => (
                  <TableHead key={c.label} aria-sort={c.key === sort ? (dir === "asc" ? "ascending" : "descending") : undefined}>
                    {c.key ? (
                      <button type="button" className="inline-flex items-center gap-1 hover:text-foreground" onClick={() => toggleSort(c.key as IncidentSortKey)}>
                        {c.label}
                        {c.key === sort ? (
                          dir === "asc" ? (
                            <ArrowUp className="size-3.5" aria-hidden />
                          ) : (
                            <ArrowDown className="size-3.5" aria-hidden />
                          )
                        ) : (
                          <ArrowUpDown className="size-3.5 opacity-40" aria-hidden />
                        )}
                      </button>
                    ) : (
                      c.label
                    )}
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody className={cn(q.isPlaceholderData && "opacity-50")}>
              {q.data.rows.map((r) => (
                <TableRow key={r.id} className="cursor-pointer" onClick={() => navigate(`/incidents/${r.id}`)}>
                  <TableCell className="tabular whitespace-nowrap">
                    <Link to={`/incidents/${r.id}`} className="font-medium text-brand-ink hover:underline" onClick={(e) => e.stopPropagation()}>
                      {formatDateTime(r.opened_at)}
                    </Link>
                  </TableCell>
                  <TableCell className="whitespace-nowrap">{r.elder_name}</TableCell>
                  <TableCell>{ROOM_LABEL[r.room_name]}</TableCell>
                  <TableCell>
                    <SourceLabel simulated={r.source === "simulated"} />
                  </TableCell>
                  <TableCell>
                    <OutcomeLabel outcome={r.outcome} state={r.state} />
                  </TableCell>
                  <TableCell>
                    <ResolutionText resolution={r.resolution} />
                  </TableCell>
                  <TableCell className="max-w-48 truncate text-muted-foreground">{r.answer ? `"${r.answer}"` : "No answer"}</TableCell>
                  <TableCell className="max-w-72 truncate text-xs text-muted-foreground">{r.calls || "—"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <div className="flex items-center gap-2 border-t px-4 py-2 text-xs text-muted-foreground">
            Page {page + 1} of {pages}
            <Button variant="outline" size="sm" className="ml-auto" onClick={() => setPage(page - 1)} disabled={page === 0}>
              Previous
            </Button>
            <Button variant="outline" size="sm" onClick={() => setPage(page + 1)} disabled={page + 1 >= pages}>
              Next
            </Button>
          </div>
        </>
      )}
    </section>
  );
}

async function exportCsv(filters: AnalyticsFilters) {
  const all = await api.listIncidents(filters, "opened_at", "desc", 0, 100_000);
  const header = ["id", "opened_at", "elder", "room", "source", "outcome", "resolution", "answer", "calls"];
  const quote = (v: string) => `"${v.replace(/"/g, '""')}"`;
  const lines = all.rows.map((r: IncidentRow) =>
    [r.id, r.opened_at, r.elder_name, ROOM_LABEL[r.room_name], r.source, OUTCOME_LABEL[r.outcome], r.resolution ?? "", r.answer ?? "", r.calls].map(quote).join(","),
  );
  const blob = new Blob([[header.join(","), ...lines].join("\n")], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `keplesafe-incidents-${filters.from}-to-${filters.to}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}
