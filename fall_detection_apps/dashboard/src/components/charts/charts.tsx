import {
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  LabelList,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip as RTooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { Analytics, MovementDay, Nights } from "@/lib/types";
import { ACCENT_MARK, CHART, OUTCOME_HEX, OUTCOME_LABEL, OUTCOME_ORDER, ROOM_HEX, ROOM_LABEL, ROOM_ORDER } from "@/lib/colors";
import { formatShortDate, formatWeekday, plural } from "@/lib/format";
import { ChartLegend, ChartTooltip, type ChartTooltipProps, type TableView } from "./ChartCard";

// Mark specs (dataviz): bars <= 24px with 4px rounded data-ends, 2px lines,
// hairline solid grid, 2px surface gap between stacked segments.

/**
 * Context line for "usual" values. Neutral gray, dark enough to separate from the
 * green, blue and orange bars (validate_palette.js: CVD ΔE >= 15, normal ΔE >= 19).
 */
export const AVERAGE_LINE = "#4f554f";

const axisTick = { fill: CHART.ink2, fontSize: 12 };
const cursor = { fill: "rgba(25, 25, 25, 0.045)" };
const pad2 = (h: number) => String(h).padStart(2, "0");
export const hourRange = (h: number) => `${pad2(h)}:00–${pad2((h + 1) % 24)}:00`;

function tooltip(title: (label: unknown) => string, format: (v: number) => string, hideZero = false) {
  return function TooltipContent(props: unknown) {
    return <ChartTooltip {...(props as Omit<ChartTooltipProps, "title" | "format">)} title={title} format={format} hideZero={hideZero} />;
  };
}

function ticks(max: number, step: number): number[] {
  const out: number[] = [];
  for (let v = 0; v <= max; v += step) out.push(v);
  return out;
}

function niceMax(value: number, step: number, floor: number): number {
  return Math.max(floor, Math.ceil(value / step) * step);
}

// ------------------------------------------------------------ movement by hour

function sortedRooms(data: MovementDay) {
  return [...data.rooms].sort((a, b) => ROOM_ORDER.indexOf(a.room_name) - ROOM_ORDER.indexOf(b.room_name));
}

export function MovementChart({ data, height = 240 }: { data: MovementDay; height?: number }) {
  const rooms = sortedRooms(data);
  const rows = data.hours.map((h) => ({ hour: h.hour, ...h.minutes }));
  const stackMax = Math.max(0, ...data.hours.map((h) => rooms.reduce((sum, r) => sum + (h.minutes[r.id] ?? 0), 0)));
  const yMax = niceMax(stackMax, 15, 60);
  const top = rooms[rooms.length - 1]?.id;
  return (
    <div style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={rows} margin={{ top: 8, right: 4, bottom: 0, left: -8 }} barCategoryGap="18%">
          <CartesianGrid vertical={false} stroke={CHART.grid} />
          <XAxis dataKey="hour" tickFormatter={pad2} interval={2} tickLine={false} axisLine={{ stroke: CHART.axis }} tick={axisTick} />
          <YAxis domain={[0, yMax]} ticks={ticks(yMax, 15)} tickLine={false} axisLine={false} tick={axisTick} width={36} />
          <RTooltip cursor={cursor} content={tooltip((l) => hourRange(Number(l)), (v) => `${v} min`)} />
          {rooms.map((r) => (
            <Bar
              key={r.id}
              dataKey={r.id}
              name={ROOM_LABEL[r.room_name]}
              stackId="movement"
              fill={ROOM_HEX[r.room_name]}
              stroke={CHART.surface}
              strokeWidth={rooms.length > 1 ? 2 : 0}
              maxBarSize={24}
              radius={r.id === top ? [4, 4, 0, 0] : 0}
              isAnimationActive={false}
            />
          ))}
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

export function movementLegend(data: MovementDay) {
  const rooms = sortedRooms(data);
  if (rooms.length < 2) return undefined;
  return <ChartLegend items={rooms.map((r) => ({ label: ROOM_LABEL[r.room_name], color: ROOM_HEX[r.room_name] }))} />;
}

export function movementTable(data: MovementDay): TableView {
  const rooms = sortedRooms(data);
  return {
    columns: ["Hour", ...rooms.map((r) => `${ROOM_LABEL[r.room_name]} (min)`)],
    rows: data.hours.map((h) => [hourRange(h.hour), ...rooms.map((r) => h.minutes[r.id] ?? "—")]),
  };
}

// ------------------------------------------------------------------- nights

interface NightPoint {
  date: string;
  value: number | null;
  usual: number;
}

function NightChart({ title, points, color, unit }: { title: string; points: NightPoint[]; color: string; unit: (v: number) => string }) {
  const yMax = niceMax(Math.max(...points.map((p) => Math.max(p.value ?? 0, p.usual))), 2, 4);
  return (
    <div>
      <div className="mb-1 text-xs font-medium text-muted-foreground">{title}</div>
      <div style={{ height: 180 }}>
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={points} margin={{ top: 6, right: 4, bottom: 0, left: -16 }}>
            <CartesianGrid vertical={false} stroke={CHART.grid} />
            <XAxis dataKey="date" tickFormatter={(d: string) => formatShortDate(d)} minTickGap={12} tickLine={false} axisLine={{ stroke: CHART.axis }} tick={axisTick} />
            <YAxis domain={[0, yMax]} allowDecimals={false} tickLine={false} axisLine={false} tick={axisTick} width={36} />
            <RTooltip cursor={cursor} content={tooltip((l) => `Night of ${formatWeekday(String(l))}`, unit)} />
            <Bar dataKey="value" name="This night" fill={color} maxBarSize={18} radius={[4, 4, 0, 0]} isAnimationActive={false} />
            <Line
              dataKey="usual"
              name="Usual"
              type="linear"
              stroke={AVERAGE_LINE}
              strokeWidth={2}
              dot={false}
              activeDot={false}
              isAnimationActive={false}
            />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

export function NightCharts({ data }: { data: Nights }) {
  const bedroom = data.rooms.find((r) => r.room_name === "bedroom");
  const bathroom = data.rooms.find((r) => r.room_name === "bathroom");
  return (
    <div className="grid gap-6 md:grid-cols-2">
      {bedroom ? (
        <NightChart
          title="Bedroom, deep night 00:00–05:00 (minutes with movement)"
          color={ROOM_HEX.bedroom}
          unit={(v) => `${v} min`}
          points={data.nights.map((n) => ({ date: n.date, value: n.deep_night_min[bedroom.id] ?? 0, usual: data.average.deep_night_min[bedroom.id] ?? 0 }))}
        />
      ) : null}
      {bathroom ? (
        <NightChart
          title="Bathroom visits at night"
          color={ROOM_HEX.bathroom}
          unit={(v) => plural(v, "visit")}
          points={data.nights.map((n) => ({ date: n.date, value: n.bathroom_visits, usual: data.average.bathroom_visits }))}
        />
      ) : (
        <div className="flex items-center justify-center rounded border border-dashed p-6 text-sm text-muted-foreground">
          No bathroom sensor in this home.
        </div>
      )}
    </div>
  );
}

export function nightsLegend(data: Nights) {
  const items = [];
  if (data.rooms.some((r) => r.room_name === "bedroom")) items.push({ label: "Bedroom", color: ROOM_HEX.bedroom });
  if (data.rooms.some((r) => r.room_name === "bathroom")) items.push({ label: "Bathroom", color: ROOM_HEX.bathroom });
  items.push({ label: "Usual (average of the 14 nights before)", color: AVERAGE_LINE, kind: "line" as const });
  return <ChartLegend items={items} />;
}

export function nightsTable(data: Nights): TableView {
  const bedroom = data.rooms.find((r) => r.room_name === "bedroom");
  return {
    columns: ["Night of", "Bedroom 00:00–05:00 (min)", "Bathroom visits", "All rooms at night (min)"],
    rows: data.nights.map((n) => [
      formatWeekday(n.date),
      bedroom ? (n.deep_night_min[bedroom.id] ?? 0) : "—",
      n.bathroom_visits,
      n.night_active_min,
    ]),
  };
}

// ---------------------------------------------------------------- analytics

export function OutcomePerDayChart({ data, height = 260 }: { data: Analytics["per_day"]; height?: number }) {
  const max = Math.max(0, ...data.map((d) => d.escalated + d.family_only + d.closed_ok + d.open));
  const yMax = niceMax(max, 2, 4);
  return (
    <div style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 8, right: 4, bottom: 0, left: -16 }} barCategoryGap="20%">
          <CartesianGrid vertical={false} stroke={CHART.grid} />
          <XAxis dataKey="date" tickFormatter={(d: string) => formatShortDate(d)} minTickGap={16} tickLine={false} axisLine={{ stroke: CHART.axis }} tick={axisTick} />
          <YAxis domain={[0, yMax]} allowDecimals={false} tickLine={false} axisLine={false} tick={axisTick} width={36} />
          <RTooltip cursor={cursor} content={tooltip((l) => formatWeekday(String(l)), (v) => String(v), true)} />
          {OUTCOME_ORDER.map((o, i) => (
            <Bar
              key={o}
              dataKey={o}
              name={OUTCOME_LABEL[o]}
              stackId="outcomes"
              fill={OUTCOME_HEX[o]}
              stroke={CHART.surface}
              strokeWidth={2}
              maxBarSize={24}
              radius={i === OUTCOME_ORDER.length - 1 ? [4, 4, 0, 0] : 0}
              isAnimationActive={false}
            />
          ))}
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

export const outcomeLegend = () => <ChartLegend items={OUTCOME_ORDER.map((o) => ({ label: OUTCOME_LABEL[o], color: OUTCOME_HEX[o] }))} />;

export function outcomeTable(data: Analytics["per_day"]): TableView {
  return {
    columns: ["Date", ...OUTCOME_ORDER.map((o) => OUTCOME_LABEL[o])],
    rows: data.map((d) => [formatWeekday(d.date), d.escalated, d.family_only, d.closed_ok, d.open]),
  };
}

export function HourChart({ data, height = 220 }: { data: Analytics["by_hour"]; height?: number }) {
  const yMax = niceMax(Math.max(0, ...data.map((d) => d.count)), 2, 4);
  return (
    <div style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 8, right: 4, bottom: 0, left: -16 }} barCategoryGap="20%">
          <CartesianGrid vertical={false} stroke={CHART.grid} />
          <XAxis dataKey="hour" tickFormatter={pad2} interval={2} tickLine={false} axisLine={{ stroke: CHART.axis }} tick={axisTick} />
          <YAxis domain={[0, yMax]} allowDecimals={false} tickLine={false} axisLine={false} tick={axisTick} width={36} />
          <RTooltip cursor={cursor} content={tooltip((l) => hourRange(Number(l)), (v) => plural(v, "incident"))} />
          <Bar dataKey="count" name="Incidents" fill={ACCENT_MARK} maxBarSize={24} radius={[4, 4, 0, 0]} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

export function hourTable(data: Analytics["by_hour"]): TableView {
  return { columns: ["Hour", "Incidents"], rows: data.map((d) => [hourRange(d.hour), d.count]) };
}

export function RoomRankChart({ data }: { data: Analytics["by_room"] }) {
  const rows = data.map((d) => ({ label: ROOM_LABEL[d.room_name], count: d.count }));
  const height = Math.max(120, rows.length * 44 + 16);
  return (
    <div style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={rows} layout="vertical" margin={{ top: 4, right: 40, bottom: 4, left: 8 }} barCategoryGap="28%">
          <XAxis type="number" hide domain={[0, "dataMax"]} />
          <YAxis type="category" dataKey="label" tickLine={false} axisLine={{ stroke: CHART.axis }} tick={axisTick} width={88} />
          <RTooltip cursor={cursor} content={tooltip((l) => String(l), (v) => plural(v, "incident"))} />
          <Bar dataKey="count" name="Incidents" fill={ACCENT_MARK} maxBarSize={22} radius={[0, 4, 4, 0]} isAnimationActive={false}>
            <LabelList dataKey="count" position="right" fill={CHART.ink} fontSize={12} />
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

export function roomTable(data: Analytics["by_room"]): TableView {
  return { columns: ["Room", "Incidents"], rows: data.map((d) => [ROOM_LABEL[d.room_name], d.count]) };
}

// ------------------------------------------------------------------ reports

export function DailyActiveChart({ data, baselineMin, height = 200 }: { data: { date: string; minutes: number }[]; baselineMin: number; height?: number }) {
  const rows = data.map((d) => ({ date: d.date, hours: Math.round((d.minutes / 60) * 10) / 10 }));
  const baseline = Math.round((baselineMin / 60) * 10) / 10;
  const yMax = niceMax(Math.max(baseline, ...rows.map((r) => r.hours)), 2, 4);
  return (
    <div style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={rows} margin={{ top: 8, right: 4, bottom: 0, left: -16 }} barCategoryGap="20%">
          <CartesianGrid vertical={false} stroke={CHART.grid} />
          <XAxis dataKey="date" tickFormatter={(d: string) => formatShortDate(d)} minTickGap={12} tickLine={false} axisLine={{ stroke: CHART.axis }} tick={axisTick} />
          <YAxis domain={[0, yMax]} tickLine={false} axisLine={false} tick={axisTick} width={36} />
          <RTooltip cursor={cursor} content={tooltip((l) => formatWeekday(String(l)), (v) => `${v} h active`)} />
          <ReferenceLine y={baseline} stroke={AVERAGE_LINE} strokeWidth={2} ifOverflow="extendDomain" />
          <Bar dataKey="hours" name="Active" fill={ACCENT_MARK} maxBarSize={24} radius={[4, 4, 0, 0]} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

export const dailyActiveLegend = () => (
  <ChartLegend
    items={[
      { label: "Active hours", color: ACCENT_MARK },
      { label: "14-day average before the period", color: AVERAGE_LINE, kind: "line" },
    ]}
  />
);

export function dailyActiveTable(data: { date: string; minutes: number }[]): TableView {
  return { columns: ["Date", "Active (h)"], rows: data.map((d) => [formatWeekday(d.date), (d.minutes / 60).toFixed(1)]) };
}
