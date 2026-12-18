import { useEffect, useRef } from "react";
import { Link, NavLink, Outlet } from "react-router";
import { ChevronRight, FlaskConical, ShieldCheck, Volume2, VolumeX } from "lucide-react";
import { Button } from "@/components/ui/button";
import { STATUS_META } from "@/components/badges";
import { useLiveUpdates, useOpenIncidents } from "@/api/hooks";
import { enableSound, playChime, setMuted, useSoundState } from "@/lib/sound";
import { formatTime } from "@/lib/format";
import { ROOM_LABEL } from "@/lib/colors";
import type { OpenIncident, Status } from "@/lib/types";
import { helpWords } from "@/lib/settings";
import { ChatPanel } from "@/components/ChatPanel";
import { cn } from "@/lib/utils";

export function AppLayout() {
  const connected = useLiveUpdates();
  const open = useOpenIncidents();
  const incidents = open.data ?? [];
  useAlertSounds(incidents);

  return (
    <div className="min-h-screen">
      <header className="no-print sticky top-0 z-40">
        <TopBar connected={connected} />
        <AlertBanner incidents={incidents} />
      </header>
      <main className="mx-auto max-w-[1600px] px-6 py-6">
        <Outlet />
      </main>
      <ChatPanel />
    </div>
  );
}

const NAV = [
  { to: "/", label: "Monitoring", end: true },
  { to: "/analytics", label: "Analytics", end: false },
  { to: "/reports", label: "Reports", end: false },
];

/** The API call simulator lives on the server's local port (server/README.md). */
const SIMULATOR_URL = import.meta.env.DEV ? "http://127.0.0.1:8001/sim/" : "/sim/";

function TopBar({ connected }: { connected: boolean }) {
  return (
    <div className="border-b bg-white/95 backdrop-blur">
      <div className="mx-auto flex h-14 max-w-[1600px] items-center gap-6 px-6">
        <Link to="/" className="flex items-center gap-2 rounded-md focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none">
          <ShieldCheck className="size-6 text-brand" aria-hidden />
          <span className="text-lg font-semibold tracking-tight">Keplesafe</span>
        </Link>
        <nav aria-label="Main" className="flex items-center gap-1">
          {NAV.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) =>
                cn(
                  "rounded-md px-3 py-1.5 text-sm font-medium transition-colors focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
                  isActive ? "bg-brand-soft text-brand-ink" : "text-muted-foreground hover:bg-accent hover:text-foreground",
                )
              }
            >
              {item.label}
            </NavLink>
          ))}
        </nav>
        <div className="ml-auto flex items-center gap-3">
          <a
            href={SIMULATOR_URL}
            target="_blank"
            rel="noopener"
            className="hidden items-center gap-1 rounded border border-dashed border-input px-2 py-0.5 text-[11px] text-muted-foreground hover:text-foreground lg:inline-flex"
          >
            <FlaskConical className="size-3" aria-hidden />
            Simulator
          </a>
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-muted-foreground" aria-live="polite">
            <span className={cn("size-2 rounded-full", connected ? "bg-status-good" : "bg-muted-foreground")} aria-hidden />
            {connected ? "Live" : "Reconnecting…"}
          </span>
          <SoundControl />
        </div>
      </div>
    </div>
  );
}

function SoundControl() {
  const sound = useSoundState();
  if (!sound.ready) {
    return (
      <Button variant="outline" size="sm" onClick={() => void enableSound()}>
        <VolumeX className="size-3.5" aria-hidden />
        Click to enable sound
      </Button>
    );
  }
  return (
    <Button
      variant={sound.muted ? "secondary" : "ghost"}
      size="sm"
      onClick={() => setMuted(!sound.muted)}
      aria-pressed={sound.muted}
      className={cn(sound.muted && "text-status-critical")}
    >
      {sound.muted ? <VolumeX className="size-4" aria-hidden /> : <Volume2 className="size-4" aria-hidden />}
      {sound.muted ? "Sound off" : "Sound on"}
    </Button>
  );
}

function bannerStatus(i: OpenIncident): Status {
  if (i.state === "escalated") return i.nobody_reached ? "nobody_reached" : "emergency";
  return "asking";
}

function bannerText(i: OpenIncident): string {
  if (i.state === "escalated") return i.nobody_reached ? "Nobody could be reached. Call the contacts now." : `Calling ${helpWords()}.`;
  if (i.state === "move_check") return "Checking for movement.";
  if (i.state === "get_up") return "Asking whether they can get up.";
  return "Asking whether they are OK.";
}

function AlertBanner({ incidents }: { incidents: OpenIncident[] }) {
  if (incidents.length === 0) return null;
  return (
    <section aria-label="Active alerts" className="border-b bg-white">
      <ul className="mx-auto max-w-[1600px] px-6">
        {incidents.map((i) => {
          const status = bannerStatus(i);
          const meta = STATUS_META[status];
          const critical = status !== "asking";
          return (
            <li key={i.id} className="py-1.5">
              <Link
                to={`/incidents/${i.id}`}
                className="group flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md py-1.5 pr-2 pl-3 text-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                style={{ backgroundColor: meta.tint, boxShadow: `inset 4px 0 0 ${meta.color}` }}
              >
                <span className="inline-flex items-center gap-1.5 font-semibold">
                  <meta.Icon className="size-4" style={{ color: meta.color }} aria-hidden />
                  {meta.label}
                </span>
                <span className={cn("font-medium", critical && "font-semibold")}>{i.elder_name}</span>
                <span className="text-muted-foreground">
                  {ROOM_LABEL[i.room_name]} · {formatTime(i.opened_at)}
                </span>
                <span>{bannerText(i)}</span>
                <span className="ml-auto inline-flex items-center gap-0.5 font-medium text-brand-ink group-hover:underline">
                  Open incident
                  <ChevronRight className="size-4" aria-hidden />
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/** Chime once when an incident starts or changes; repeat every 10 s while one is escalated (UI brief D7). */
function useAlertSounds(incidents: OpenIncident[]) {
  const seen = useRef<Set<string> | null>(null);
  const urgent = incidents.some((i) => i.state === "escalated");
  useEffect(() => {
    const keys = incidents.map((i) => `${i.id}:${i.state}:${i.nobody_reached}`);
    if (seen.current === null) {
      seen.current = new Set(keys);
      return;
    }
    const fresh = keys.filter((k) => !seen.current?.has(k));
    keys.forEach((k) => seen.current?.add(k));
    if (fresh.length) playChime(urgent ? "urgent" : "alert");
  }, [incidents, urgent]);
  useEffect(() => {
    if (!urgent) return;
    const t = setInterval(() => playChime("urgent"), 10_000);
    return () => clearInterval(t);
  }, [urgent]);
}
