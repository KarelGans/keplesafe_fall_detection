// The dashboard's only door to data: the server's local port (docs/API.md §4).
//
// The server serves this app on http://127.0.0.1:8001/, so every path is relative. In
// development (npm run dev on port 5173), Vite forwards /api to the server (vite.config.ts).
// The server must be running: `uv run python -m keplesafe` in server/.

import type {
  Analytics,
  AnalyticsFilters,
  ElderDetail,
  ElderStats,
  ElderTile,
  IncidentDetail,
  IncidentPage,
  IncidentRow,
  IncidentSortKey,
  LiveEvent,
  MovementDay,
  Nights,
  OpenIncident,
  Report,
  ReportPeriod,
  Resolution,
  StatsPeriod,
  VisitSuggestion,
} from "@/lib/types";

export type ChatMessage = { role: "user" | "assistant"; content: string };
/** One lookup the assistant made: a tool and its arguments (server/keplesafe/chat.py). */
export type ChatLookup = { tool: string; args: Record<string, string | number> };
export type ChatAnswer = { reply: string; used: ChatLookup[]; model: string; ms: number };

/** An error the server answered with: {"error": {"code", "message"}} (API.md §1). */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

type Params = Record<string, string | number | null | undefined>;

async function request<T>(method: "GET" | "POST", path: string, body?: unknown, params?: Params): Promise<T> {
  const url = new URL(`/api/v1${path}`, window.location.origin);
  for (const [k, v] of Object.entries(params ?? {})) {
    if (v !== null && v !== undefined && v !== "") url.searchParams.set(k, String(v));
  }
  let res: Response;
  try {
    res = await fetch(url, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "unreachable", "The server isn't answering. Is it running?");
  }
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = null;
  }
  if (!res.ok) {
    const err = (data as { error?: { code?: string; message?: string } } | null)?.error;
    throw new ApiError(res.status, err?.code ?? "http_error", err?.message ?? `HTTP ${res.status}`);
  }
  return data as T;
}

const enc = encodeURIComponent;

function filterParams(f: AnalyticsFilters): Params {
  return { from: f.from, to: f.to, elder: f.elder, room: f.room, outcome: f.outcome, source: f.source };
}

export const api = {
  /** GET /api/v1/elders */
  getElders: (): Promise<ElderTile[]> => request("GET", "/elders"),
  /** POST /api/v1/chat: the data assistant answers the last question (it can take a minute or two) */
  chat: (messages: ChatMessage[]): Promise<ChatAnswer> => request("POST", "/chat", { messages }),
  /** GET /api/v1/incidents/open (alert banner) */
  getOpenIncidents: (): Promise<OpenIncident[]> => request("GET", "/incidents/open"),
  /** GET /api/v1/elders/{id} */
  getElder: (id: string): Promise<ElderDetail> => request("GET", `/elders/${enc(id)}`),
  /** GET /api/v1/elders/{id}/movement?date=&room= */
  getMovement: (id: string, date: string, room: string): Promise<MovementDay> =>
    request("GET", `/elders/${enc(id)}/movement`, undefined, { date, room }),
  /** GET /api/v1/elders/{id}/stats?period= */
  getStats: (id: string, period: StatsPeriod): Promise<ElderStats> => request("GET", `/elders/${enc(id)}/stats`, undefined, { period }),
  /** GET /api/v1/elders/{id}/nights?days=14 */
  getNights: (id: string, days = 14): Promise<Nights> => request("GET", `/elders/${enc(id)}/nights`, undefined, { days }),
  /** GET /api/v1/elders/{id}/incidents?limit= */
  getElderIncidents: (id: string, limit = 10): Promise<IncidentRow[]> =>
    request("GET", `/elders/${enc(id)}/incidents`, undefined, { limit }),
  /** GET /api/v1/incidents/{id} */
  getIncident: (id: string): Promise<IncidentDetail> => request("GET", `/incidents/${enc(id)}`),
  /** POST /api/v1/incidents/{id}/resolve */
  resolveIncident: (id: string, body: { resolution: Resolution; note: string; resolved_by: string }): Promise<IncidentDetail> =>
    request("POST", `/incidents/${enc(id)}/resolve`, body),
  /** POST /api/v1/incidents/{id}/escalate: staff call the hospital and the family now */
  escalateIncident: (id: string, body: { escalated_by: string; note: string }): Promise<IncidentDetail> =>
    request("POST", `/incidents/${enc(id)}/escalate`, body),
  /** POST /api/v1/elders/{id}/visits */
  recordVisit: (
    elderId: string,
    body: { date: string; visitor: string; type: "care" | "device"; notes: string },
  ): Promise<ElderDetail> => request("POST", `/elders/${enc(elderId)}/visits`, body),
  /** POST /api/v1/elders/{id}/visit-suggestion/check ("Check again"; the agent can take up to a minute) */
  checkVisitSuggestion: (elderId: string): Promise<VisitSuggestion> => request("POST", `/elders/${enc(elderId)}/visit-suggestion/check`),
  /** POST /api/v1/visit-suggestions/{id}/review */
  reviewSuggestion: (
    id: string,
    body: { action: "accept" | "change" | "dismiss"; date: string | null; note: string; reviewer: string },
  ): Promise<ElderDetail> => request("POST", `/visit-suggestions/${enc(id)}/review`, body),
  /** GET /api/v1/analytics?from=&to=&elder=&room=&outcome=&source= */
  getAnalytics: (filters: AnalyticsFilters): Promise<Analytics> => request("GET", "/analytics", undefined, filterParams(filters)),
  /** GET /api/v1/incidents?<filters>&sort=&limit=&offset= (page counts from 0) */
  listIncidents: (
    filters: AnalyticsFilters,
    sort: IncidentSortKey,
    dir: "asc" | "desc",
    page: number,
    pageSize: number,
  ): Promise<IncidentPage> => {
    const limit = Math.min(pageSize, 5000);
    return request("GET", "/incidents", undefined, {
      ...filterParams(filters),
      sort: `${dir === "desc" ? "-" : ""}${sort}`,
      limit,
      offset: page * limit,
    });
  },
  /** POST /api/v1/reports */
  createReport: (body: { elder_id: string | null; period: ReportPeriod; date: string }): Promise<Report> =>
    request("POST", "/reports", body),
  /** GET /api/v1/stream/dashboard (Server-Sent Events, API.md §4.11). Reconnects by itself. */
  subscribe: (listener: (event: LiveEvent) => void, onStatus: (connected: boolean) => void): (() => void) => {
    const source = new EventSource("/api/v1/stream/dashboard");
    const on = (name: string, map: (d: Record<string, string>) => LiveEvent) =>
      source.addEventListener(name, (e) => {
        try {
          listener(map(JSON.parse((e as MessageEvent<string>).data)));
        } catch {
          // A malformed event is skipped; the next one refreshes the page anyway.
        }
      });
    on("incident", (d) => ({ type: "incident", change: d.change as Extract<LiveEvent, { type: "incident" }>["change"], id: d.id, elder_id: d.elder_id }));
    on("elder", (d) => ({ type: "elder", id: d.id }));
    on("device", (d) => ({ type: "device", device_id: d.device_id }));
    on("visit_suggestion", (d) => ({ type: "visit_suggestion", elder_id: d.elder_id, id: d.id }));
    source.onopen = () => onStatus(true);
    source.onerror = () => onStatus(source.readyState === EventSource.OPEN);
    return () => source.close();
  },
};
