import { ACCENT_MARK, CHART } from "@/lib/colors";

/** Today's movement per hour: 24 thin columns, future hours as a hairline. */
export function Sparkline({ values, height = 32 }: { values: (number | null)[]; height?: number }) {
  const width = 24 * 10;
  const max = Math.max(30, ...values.map((v) => v ?? 0));
  const total = values.reduce<number>((a, v) => a + (v ?? 0), 0);
  const peak = values.reduce<number>((best, v, i) => ((v ?? -1) > (values[best] ?? -1) ? i : best), 0);
  const label = `Movement today: ${Math.round(total)} minutes so far, most around ${String(peak).padStart(2, "0")}:00.`;
  return (
    <svg viewBox={`0 0 ${width} ${height}`} className="h-8 w-full" role="img" aria-label={label} preserveAspectRatio="none">
      {values.map((v, i) => {
        const x = i * 10 + 1;
        if (v === null) return <rect key={i} x={x} y={height - 1} width={8} height={1} fill={CHART.grid} />;
        const h = v === 0 ? 1 : Math.max(2, (v / max) * (height - 2));
        return <rect key={i} x={x} y={height - h} width={8} height={h} rx={v === 0 ? 0 : 1.5} fill={v === 0 ? CHART.axis : ACCENT_MARK} />;
      })}
    </svg>
  );
}
