import type { ReactNode } from "react";
import { CircleExclamationPoint, LoaderCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export function LoadingState({ label = "Loading…", className }: { label?: string; className?: string }) {
  return (
    <div className={cn("flex items-center justify-center gap-2 py-12 text-sm text-muted-foreground", className)} role="status">
      <LoaderCircle className="size-4 animate-spin" aria-hidden />
      {label}
    </div>
  );
}

export function ErrorState({ message, onRetry }: { message?: string; onRetry?: () => void }) {
  return (
    <div className="flex items-center gap-3 rounded-lg border border-[#f3c4c4] bg-[#fdecec] px-4 py-3 text-sm" role="alert">
      <CircleExclamationPoint className="size-4 shrink-0 text-status-critical" aria-hidden />
      <span>{message ?? "Can't reach the server. Retrying…"}</span>
      {onRetry ? (
        <Button size="sm" variant="outline" className="ml-auto" onClick={onRetry}>
          Retry
        </Button>
      ) : null}
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="rounded-lg border border-dashed px-6 py-10 text-center">
      <div className="text-sm font-medium">{title}</div>
      {children ? <div className="mt-1 text-sm text-muted-foreground">{children}</div> : null}
    </div>
  );
}
