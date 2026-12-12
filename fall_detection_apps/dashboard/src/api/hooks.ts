import { useEffect, useState } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { api } from "./client";
import type { AnalyticsFilters, IncidentSortKey, ReportPeriod, Resolution, StatsPeriod } from "@/lib/types";

export const keys = {
  elders: ["elders"] as const,
  openIncidents: ["incidents", "open"] as const,
  elder: (id: string) => ["elder", id] as const,
  movement: (id: string, date: string, room: string) => ["elder", id, "movement", date, room] as const,
  stats: (id: string, period: StatsPeriod) => ["elder", id, "stats", period] as const,
  nights: (id: string) => ["elder", id, "nights"] as const,
  elderIncidents: (id: string) => ["elder", id, "incidents"] as const,
  incident: (id: string) => ["incident", id] as const,
  analytics: (f: AnalyticsFilters) => ["analytics", f] as const,
  incidentList: (f: AnalyticsFilters, sort: IncidentSortKey, dir: string, page: number, size: number) =>
    ["incidents", "list", f, sort, dir, page, size] as const,
};

export const useElders = () => useQuery({ queryKey: keys.elders, queryFn: api.getElders });

export const useOpenIncidents = () => useQuery({ queryKey: keys.openIncidents, queryFn: api.getOpenIncidents });

export const useElder = (id: string) => useQuery({ queryKey: keys.elder(id), queryFn: () => api.getElder(id) });

export const useMovement = (id: string, date: string, room: string) =>
  useQuery({ queryKey: keys.movement(id, date, room), queryFn: () => api.getMovement(id, date, room), placeholderData: keepPreviousData });

export const useStats = (id: string, period: StatsPeriod) =>
  useQuery({ queryKey: keys.stats(id, period), queryFn: () => api.getStats(id, period), placeholderData: keepPreviousData });

export const useNights = (id: string) => useQuery({ queryKey: keys.nights(id), queryFn: () => api.getNights(id, 14) });

export const useElderIncidents = (id: string) =>
  useQuery({ queryKey: keys.elderIncidents(id), queryFn: () => api.getElderIncidents(id, 10) });

export const useIncident = (id: string) => useQuery({ queryKey: keys.incident(id), queryFn: () => api.getIncident(id) });

export const useAnalytics = (filters: AnalyticsFilters) =>
  useQuery({ queryKey: keys.analytics(filters), queryFn: () => api.getAnalytics(filters), placeholderData: keepPreviousData });

export const useIncidentList = (filters: AnalyticsFilters, sort: IncidentSortKey, dir: "asc" | "desc", page: number, size: number) =>
  useQuery({
    queryKey: keys.incidentList(filters, sort, dir, page, size),
    queryFn: () => api.listIncidents(filters, sort, dir, page, size),
    placeholderData: keepPreviousData,
  });

function refreshEverything(qc: QueryClient) {
  void qc.invalidateQueries();
}

export function useResolveIncident(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { resolution: Resolution; note: string; resolved_by: string }) => api.resolveIncident(id, body),
    onSuccess: () => refreshEverything(qc),
  });
}

export function useEscalateIncident(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { escalated_by: string; note: string }) => api.escalateIncident(id, body),
    onSuccess: () => refreshEverything(qc),
  });
}

export function useRecordVisit(elderId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { date: string; visitor: string; type: "care" | "device"; notes: string }) => api.recordVisit(elderId, body),
    onSuccess: () => refreshEverything(qc),
  });
}

export function useReviewSuggestion() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (args: { id: string; action: "accept" | "change" | "dismiss"; date: string | null; note: string; reviewer: string }) =>
      api.reviewSuggestion(args.id, { action: args.action, date: args.date, note: args.note, reviewer: args.reviewer }),
    onSuccess: () => refreshEverything(qc),
  });
}

export function useCheckVisitSuggestion(elderId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.checkVisitSuggestion(elderId),
    onSuccess: () => refreshEverything(qc),
  });
}

export function useCreateReport() {
  return useMutation({
    mutationFn: (body: { elder_id: string | null; period: ReportPeriod; date: string }) => api.createReport(body),
  });
}

/** Mirrors the SSE stream: every live event refreshes the affected data. */
export function useLiveUpdates(): boolean {
  const qc = useQueryClient();
  const [connected, setConnected] = useState(false);
  useEffect(() => {
    const unsubscribe = api.subscribe((event) => {
      void qc.invalidateQueries({ queryKey: keys.elders });
      void qc.invalidateQueries({ queryKey: ["incidents"] });
      void qc.invalidateQueries({ queryKey: ["analytics"] });
      if (event.type === "incident") {
        void qc.invalidateQueries({ queryKey: keys.incident(event.id) });
        void qc.invalidateQueries({ queryKey: ["elder", event.elder_id] });
      } else if (event.type === "elder") {
        void qc.invalidateQueries({ queryKey: ["elder", event.id] });
      } else if (event.type === "device") {
        void qc.invalidateQueries({ queryKey: ["elder"] });
      } else {
        void qc.invalidateQueries({ queryKey: ["elder", event.elder_id] });
      }
    }, setConnected);
    return () => {
      setConnected(false);
      unsubscribe();
    };
  }, [qc]);
  return connected;
}

/** A clock that re-renders the caller every `intervalMs`. */
export function useNow(intervalMs = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(t);
  }, [intervalMs]);
  return now;
}
