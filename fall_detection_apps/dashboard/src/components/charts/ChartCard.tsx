import { useState, type ReactNode } from "react";
import { ChartColumn, FlaskConical, Table as TableIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";

export interface TableView {
  columns: string[];
  rows: (string | number)[][];
}

interface ChartCardProps {
  title: string;
  description?: ReactNode;
  /** Shown inside the card, so the figure itself says the data is simulated (dataviz rule). */
  simulated?: boolean;
  legend?: ReactNode;
  table: TableView;
  /** Previous render held at reduced opacity while new data loads. */
  refreshing?: boolean;
  className?: string;
  children: ReactNode;
}

export function ChartCard({ title, description, simulated, legend, table, refreshing, className, children }: ChartCardProps) {
  const [asTable, setAsTable] = useState(false);
  return (
    <section className={cn("rounded-lg border bg-card p-4", className)} aria-label={title}>
      <div className="mb-3 flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <h3 className="flex flex-wrap items-center gap-2 text-sm font-semibold">
            {title}
            {simulated ? (
              <span className="inline-flex items-center gap-1 rounded border border-dashed border-input px-1.5 py-px text-[11px] font-medium text-muted-foreground">
                <FlaskConical className="size-3" aria-hidden />
                Simulated data
              </span>
            ) : null}
          </h3>
          {description ? <p className="mt-0.5 text-xs text-muted-foreground">{description}</p> : null}
        </div>
        <Button
          variant="ghost"
          size="sm"
          className="no-print h-7 shrink-0 px-2 text-xs text-muted-foreground"
          onClick={() => setAsTable((v) => !v)}
          aria-pressed={asTable}
        >
          {asTable ? <ChartColumn className="size-3.5" aria-hidden /> : <TableIcon className="size-3.5" aria-hidden />}
          {asTable ? "View as chart" : "View as table"}
        </Button>
      </div>
      {legend && !asTable ? <div className="mb-2">{legend}</div> : null}
      <div className={cn("transition-opacity", refreshing && "opacity-50")}>
        {asTable ? (
          <div className="max-h-80 overflow-auto rounded border">
            <Table>
              <TableHeader>
                <TableRow>
                  {table.columns.map((c) => (
                    <TableHead key={c} className="text-xs">
                      {c}
                    </TableHead>
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {table.rows.map((row, i) => (
                  <TableRow key={i}>
                    {row.map((cell, j) => (
                      <TableCell key={j} className="tabular py-1.5 text-xs">
                        {cell}
                      </TableCell>
                    ))}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        ) : (
          children
        )}
      </div>
    </section>
  );
}

export function ChartLegend({ items }: { items: { label: string; color: string; kind?: "box" | "line" }[] }) {
  return (
    <ul className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
      {items.map((item) => (
        <li key={item.label} className="inline-flex items-center gap-1.5">
          {item.kind === "line" ? (
            <span className="h-0.5 w-4 rounded" style={{ backgroundColor: item.color }} aria-hidden />
          ) : (
            <span className="size-2.5 rounded-[3px]" style={{ backgroundColor: item.color }} aria-hidden />
          )}
          {item.label}
        </li>
      ))}
    </ul>
  );
}

interface TooltipItem {
  name?: string | number;
  value?: unknown;
  color?: string;
}

export interface ChartTooltipProps {
  active?: boolean;
  payload?: readonly TooltipItem[];
  label?: unknown;
  title: (label: unknown) => string;
  format: (value: number) => string;
  hideZero?: boolean;
}

// Values lead, names follow; series keyed with a short line (dataviz interaction rules).
export function ChartTooltip({ active, payload, label, title, format, hideZero }: ChartTooltipProps) {
  if (!active || !payload?.length) return null;
  const items = payload.filter((p) => typeof p.value === "number" && (!hideZero || p.value !== 0));
  return (
    <div className="pointer-events-none rounded-md border bg-white px-3 py-2 text-xs shadow-md">
      <div className="mb-1 text-[11px] font-medium text-muted-foreground">{title(label)}</div>
      {items.length === 0 ? <div className="text-muted-foreground">No movement</div> : null}
      {items.map((p) => (
        <div key={String(p.name)} className="flex items-center gap-2 py-0.5">
          <span className="h-0.5 w-3 shrink-0 rounded" style={{ backgroundColor: p.color }} aria-hidden />
          <span className="tabular font-semibold text-foreground">{format(p.value as number)}</span>
          <span className="text-muted-foreground">{p.name}</span>
        </div>
      ))}
    </div>
  );
}
