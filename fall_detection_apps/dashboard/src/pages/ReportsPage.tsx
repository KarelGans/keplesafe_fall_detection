import { useEffect, useRef, useState } from "react";
import { useReactToPrint } from "react-to-print";
import { Download, FileText, FlaskConical, ShieldCheck, Sparkles } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { PageHeader } from "@/components/PageHeader";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { OutcomeLabel } from "@/components/badges";
import { ChartLegend } from "@/components/charts/ChartCard";
import { DailyActiveChart, MovementChart, dailyActiveLegend } from "@/components/charts/charts";
import { useCreateReport, useElders } from "@/api/hooks";
import { ROOM_HEX, ROOM_LABEL, ROOM_ORDER } from "@/lib/colors";
import { formatDate, formatDateTime, formatDuration, formatMinutes, formatShortDate, plural } from "@/lib/format";
import { addDaysKey, todayKey } from "@/lib/time";
import type { Report, ReportElderSection, ReportPeriod } from "@/lib/types";
import { cn } from "@/lib/utils";
import { familyOnlyLabel } from "@/lib/settings";

const PERIOD_TITLE: Record<ReportPeriod, string> = { day: "Daily report", week: "Weekly report", month: "Monthly report" };

// A4 portrait, 12 mm margins. Each report page starts on a new sheet.
const PAGE_STYLE = `
  @page { size: A4 portrait; margin: 12mm; }
  @media print {
    html, body { background: #ffffff !important; }
    .report-page { box-shadow: none !important; border: 0 !important; margin: 0 !important; padding: 0 !important; width: auto !important; break-after: page; }
    .report-page:last-child { break-after: auto; }
    .avoid-break { break-inside: avoid; }
  }
`;

export function ReportsPage() {
  const elders = useElders();
  const [elderId, setElderId] = useState("all");
  const [period, setPeriod] = useState<ReportPeriod>("week");
  const [date, setDate] = useState(todayKey());
  const create = useCreateReport();
  const sheet = useRef<HTMLDivElement>(null);
  const report = create.data;

  const generate = () => create.mutate({ elder_id: elderId === "all" ? null : elderId, period, date });
  // Show a report straight away with the default choices.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(generate, []);

  const print = useReactToPrint({
    contentRef: sheet,
    documentTitle: () => (report ? reportFileName(report) : "keplesafe-report"),
    pageStyle: PAGE_STYLE,
  });

  return (
    <>
      <PageHeader
        title="Reports"
        description="Summarize one elder or all elders for a day, a week or a month, then download it as a PDF."
        actions={
          <Button onClick={() => print()} disabled={!report || create.isPending}>
            <Download className="size-4" aria-hidden />
            Download PDF
          </Button>
        }
      />
      <div className="mb-6 flex flex-wrap items-end gap-3" role="group" aria-label="Report options">
        <div className="grid gap-1">
          <Label htmlFor="r-elder" className="text-xs text-muted-foreground">
            Elder
          </Label>
          <Select value={elderId} onValueChange={setElderId}>
            <SelectTrigger id="r-elder" size="sm" className="w-52">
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
        </div>
        <div className="grid gap-1">
          <span className="text-xs text-muted-foreground">Period</span>
          <Tabs value={period} onValueChange={(v) => setPeriod(v as ReportPeriod)}>
            <TabsList>
              <TabsTrigger value="day">Day</TabsTrigger>
              <TabsTrigger value="week">Week</TabsTrigger>
              <TabsTrigger value="month">Month</TabsTrigger>
            </TabsList>
          </Tabs>
        </div>
        <div className="grid gap-1">
          <Label htmlFor="r-date" className="text-xs text-muted-foreground">
            {period === "day" ? "Day" : "Ending on"}
          </Label>
          <Input
            id="r-date"
            type="date"
            className="h-8 w-44"
            value={date}
            max={todayKey()}
            min={addDaysKey(todayKey(), -59)}
            onChange={(e) => e.target.value && setDate(e.target.value)}
          />
        </div>
        <Button variant="outline" size="sm" onClick={generate} disabled={create.isPending}>
          <FileText className="size-3.5" aria-hidden />
          {create.isPending ? "Generating…" : "Generate"}
        </Button>
      </div>

      {create.isError ? <ErrorState message="The report could not be generated." onRetry={generate} /> : null}
      {!report && create.isPending ? <LoadingState label="Generating the report…" /> : null}
      {!report && !create.isPending && !create.isError ? (
        <EmptyState title="No report yet.">Choose who and which period, then select Generate.</EmptyState>
      ) : null}
      {report ? (
        <div className={cn("overflow-x-auto pb-6 transition-opacity", create.isPending && "opacity-50")}>
          <div ref={sheet} className="mx-auto flex w-fit flex-col gap-6">
            {report.fleet ? <FleetPage report={report} /> : null}
            {report.sections.map((s) => (
              <ElderReportPage key={s.elder.id} report={report} section={s} />
            ))}
          </div>
        </div>
      ) : null}
    </>
  );
}

function reportFileName(r: Report): string {
  const who = r.elder_id ? r.sections[0]?.elder.name.replace(/\s+/g, "-").toLowerCase() : "all-elders";
  return `keplesafe-${r.period}-report-${who}-${r.to}`;
}

function periodText(r: Report): string {
  return r.period === "day" ? formatDate(r.from) : `${formatDate(r.from)} – ${formatDate(r.to)}`;
}

function Sheet({ children }: { children: React.ReactNode }) {
  return <article className="report-page w-[210mm] bg-white p-[12mm] text-[13px] leading-relaxed text-foreground shadow-sm ring-1 ring-border">{children}</article>;
}

function SheetHeader({ report, title, simulated }: { report: Report; title: string; simulated: boolean }) {
  return (
    <header className="mb-5 flex items-start gap-4 border-b pb-4">
      <div className="flex items-center gap-2">
        <ShieldCheck className="size-6 text-brand" aria-hidden />
        <span className="text-lg font-semibold tracking-tight">Keplesafe</span>
      </div>
      <div className="ml-auto text-right">
        <div className="text-base font-semibold">{title}</div>
        <div className="text-xs text-muted-foreground">{periodText(report)}</div>
        {simulated ? (
          <div className="mt-1 inline-flex items-center gap-1 rounded border border-dashed border-input px-1.5 py-px text-[11px] text-muted-foreground">
            <FlaskConical className="size-3" aria-hidden />
            Simulated data
          </div>
        ) : null}
      </div>
    </header>
  );
}

function SheetFooter({ report }: { report: Report }) {
  return (
    <footer className="mt-6 border-t pt-3 text-[11px] text-muted-foreground">
      Generated {formatDateTime(report.generated_at)} · Keplesafe monitoring · {report.id}
    </footer>
  );
}

function Num({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="avoid-break rounded-md border px-3 py-2">
      <div className="text-[11px] text-muted-foreground">{label}</div>
      <div className="text-lg font-semibold">{value}</div>
      {note ? <div className="text-[11px] text-muted-foreground">{note}</div> : null}
    </div>
  );
}

function FleetPage({ report }: { report: Report }) {
  const f = report.fleet;
  if (!f) return null;
  return (
    <Sheet>
      <SheetHeader report={report} title={`${PERIOD_TITLE[report.period]}: all elders`} simulated={report.simulated} />
      <div className="mb-5 grid grid-cols-3 gap-2">
        <Num label="Elders" value={String(f.elders)} />
        <Num label="Detections" value={String(f.detections)} />
        <Num label="Confirmed falls" value={String(f.confirmed_falls)} />
        <Num label="False alarms" value={String(f.false_alarms)} />
        <Num label="Hospital calls" value={String(f.hospital_calls)} />
        <Num label="Visit suggestions to review" value={String(f.visits_suggested)} />
      </div>
      <table className="w-full text-left text-[12px]">
        <thead className="border-b text-muted-foreground">
          <tr>
            <th className="py-1.5 font-medium">Elder</th>
            <th className="py-1.5 font-medium">Detections</th>
            <th className="py-1.5 font-medium">False alarms</th>
            <th className="py-1.5 font-medium">Hospital calls</th>
            <th className="py-1.5 font-medium">Active per day</th>
            <th className="py-1.5 font-medium">Next visit</th>
          </tr>
        </thead>
        <tbody className="divide-y">
          {report.sections.map((s) => (
            <tr key={s.elder.id}>
              <td className="py-1.5">
                {s.elder.name}
                {s.elder.simulated ? "" : " (live)"}
              </td>
              <td className="tabular py-1.5">{s.numbers.detections}</td>
              <td className="tabular py-1.5">{s.numbers.false_alarms}</td>
              <td className="tabular py-1.5">{s.numbers.hospital_calls}</td>
              <td className="tabular py-1.5">{formatMinutes(s.numbers.active_min_per_day)}</td>
              <td className="py-1.5">
                {formatShortDate(s.next_visit.date)}
                {s.visit_suggestion?.status === "pending" && s.visit_suggestion.visit_needed ? " · suggestion to review" : ""}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <SheetFooter report={report} />
    </Sheet>
  );
}

function ElderReportPage({ report, section: s }: { report: Report; section: ReportElderSection }) {
  const n = s.numbers;
  const ratio = n.baseline_14d > 0 ? n.active_min_per_day / n.baseline_14d : null;
  const suggestion = s.visit_suggestion;
  const pending = suggestion?.status === "pending" && suggestion.visit_needed;
  return (
    <Sheet>
      <SheetHeader report={report} title={`${PERIOD_TITLE[report.period]}: ${s.elder.name}`} simulated={s.elder.simulated} />
      <div className="mb-1 text-[11px] text-muted-foreground">
        {s.elder.age} years · {s.elder.simulated ? "Simulated elder" : "Live elder"}
      </div>

      <section className="avoid-break mb-5 rounded-md bg-brand-soft/60 p-3">
        <h3 className="mb-1 text-[12px] font-semibold">Summary</h3>
        <p>{s.summary.text}</p>
        <p className="mt-1.5 text-[11px] text-muted-foreground">
          {s.summary.written_by === "analyst_agent"
            ? `Written by the analyst agent (${s.summary.model ?? "model"}).`
            : "Summary from template. The analyst agent is not connected in this UI skeleton."}
        </p>
      </section>

      <section className="avoid-break mb-5 grid grid-cols-3 gap-2">
        <Num label="Detections" value={String(n.detections)} />
        <Num label="Confirmed falls" value={String(n.confirmed_falls)} />
        <Num label="False alarms" value={String(n.false_alarms)} />
        <Num label="Hospital calls" value={String(n.hospital_calls)} />
        <Num label={familyOnlyLabel()} value={String(n.family_only_calls)} />
        <Num
          label="Active time per day"
          value={formatMinutes(n.active_min_per_day)}
          note={ratio === null ? undefined : `${Math.round(ratio * 100)}% of the 14-day average`}
        />
      </section>

      <section className="avoid-break mb-5">
        <h3 className="mb-1 text-[12px] font-semibold">{report.period === "day" ? "Movement by hour" : "Active time per day"}</h3>
        {report.period === "day" && s.movement ? (
          <>
            {s.movement.rooms.length > 1 ? (
              <div className="mb-1">
                <ChartLegend
                  items={[...s.movement.rooms]
                    .sort((a, b) => ROOM_ORDER.indexOf(a.room_name) - ROOM_ORDER.indexOf(b.room_name))
                    .map((r) => ({ label: ROOM_LABEL[r.room_name], color: ROOM_HEX[r.room_name] }))}
                />
              </div>
            ) : null}
            <MovementChart data={s.movement} height={200} />
          </>
        ) : (
          <>
            <div className="mb-1">{dailyActiveLegend()}</div>
            <DailyActiveChart data={s.daily_active} baselineMin={n.baseline_14d} height={190} />
          </>
        )}
      </section>

      <section className="avoid-break mb-5">
        <h3 className="mb-1 text-[12px] font-semibold">Incidents ({s.incidents.length})</h3>
        {s.incidents.length === 0 ? (
          <p className="text-muted-foreground">No incidents in this period.</p>
        ) : (
          <table className="w-full text-left text-[12px]">
            <thead className="border-b text-muted-foreground">
              <tr>
                <th className="py-1 font-medium">Time</th>
                <th className="py-1 font-medium">Room</th>
                <th className="py-1 font-medium">Outcome</th>
                <th className="py-1 font-medium">Elder said</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {s.incidents.map((i) => (
                <tr key={i.id}>
                  <td className="tabular py-1">{formatDateTime(i.opened_at)}</td>
                  <td className="py-1">{ROOM_LABEL[i.room_name]}</td>
                  <td className="py-1">
                    <OutcomeLabel outcome={i.outcome} state={i.state} />
                  </td>
                  <td className="py-1 text-muted-foreground">{i.answer ? `"${i.answer}"` : "No answer"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {s.false_alarms.length ? (
          <p className="mt-2 text-[12px] text-muted-foreground">
            {plural(s.false_alarms.length, "false alarm")}: {s.false_alarms.map((i) => `${formatShortDate(i.opened_at)} (${ROOM_LABEL[i.room_name].toLowerCase()})`).join(", ")}.
          </p>
        ) : null}
      </section>

      <section className="avoid-break">
        <h3 className="mb-1 text-[12px] font-semibold">Next visit</h3>
        <p>
          {formatDate(s.next_visit.date)}
          {s.next_visit.last_visit ? ` · last visit ${formatDate(s.next_visit.last_visit)}` : ""}
        </p>
        {pending && suggestion ? (
          <p className="mt-1 flex items-start gap-1.5 text-[12px]">
            <Sparkles className="mt-0.5 size-3.5 shrink-0 text-brand" aria-hidden />
            <span>
              The {suggestion.source === "analyst_agent" ? "analyst agent" : "fallback rules"} suggest a visit by{" "}
              {suggestion.visit_by ? formatDate(suggestion.visit_by) : "—"}: {suggestion.reasons.map((r) => r.finding).join("; ")}. Waiting
              for staff review.
            </span>
          </p>
        ) : null}
        {n.median_answer_s !== null ? (
          <p className="mt-1 text-[12px] text-muted-foreground">Median answer time to the phone's question: {formatDuration(n.median_answer_s)}.</p>
        ) : null}
      </section>
      <SheetFooter report={report} />
    </Sheet>
  );
}
