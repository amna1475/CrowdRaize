import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useKeyedPost } from "@/features/milestones/hooks";
import type { Page } from "@/features/platform/types";
import { api } from "@/lib/api";
import type { Distribution, DistributionRow, Mode, PnLBody, PnLReport, ReconciliationRun } from "./types";

export const k = {
  reports: (startupId: string) => ["pnl", startupId] as const,
  all: ["distributions"] as const,
  list: (startupId?: string) => ["distributions", "list", startupId ?? ""] as const,
  one: (id: string) => ["distributions", "one", id] as const,
  runs: ["admin", "reconciliation"] as const,
};
const paged = { initialPageParam: null as string | null };

export const useReports = (startupId: string) =>
  useInfiniteQuery({ ...paged, queryKey: k.reports(startupId), queryFn: ({ pageParam }) => api<Page<PnLReport>>(`/startups/${startupId}/pnl`, { query: { cursor: pageParam } }), getNextPageParam: (last) => last.next_cursor });

export const useDistributions = (startupId?: string) =>
  useInfiniteQuery({ ...paged, queryKey: k.list(startupId), queryFn: ({ pageParam }) => api<Page<DistributionRow>>("/distributions", { query: { startup_id: startupId, cursor: pageParam } }), getNextPageParam: (last) => last.next_cursor });

/** Money moves in the background while the founder's payment or the transfers are under way. */
const isMoving = (d: Distribution) => d.status === "funding" || (d.status === "executing" && d.allocations.some((a) => a.status === "pending" && !a.waiting_reason));
export const useDistribution = (id: string) =>
  useQuery({ queryKey: k.one(id), queryFn: () => api<Distribution>(`/distributions/${id}`), refetchInterval: (q) => (q.state.data && isMoving(q.state.data) ? 5_000 : false) });

export const useReconciliation = (enabled: boolean) =>
  useInfiniteQuery({ ...paged, enabled, queryKey: k.runs, queryFn: ({ pageParam }) => api<Page<ReconciliationRun>>("/admin/reconciliation", { query: { cursor: pageParam } }), getNextPageParam: (last) => last.next_cursor });

export function useSendReport(startupId: string) {
  const qc = useQueryClient();
  return useKeyedPost<PnLBody, PnLReport>((body) => ({ path: `/startups/${startupId}/pnl`, body }), () => Promise.all([qc.invalidateQueries({ queryKey: k.reports(startupId) }), qc.invalidateQueries({ queryKey: k.all })]));
}

/** The founder approves, or asks for a new payment link. */
export function usePay(id: string, action: "approve" | "funding-link") {
  const qc = useQueryClient();
  return useKeyedPost<void, Distribution>(() => ({ path: `/distributions/${id}/${action}` }), () => qc.invalidateQueries({ queryKey: k.all }));
}

export function useChallenge(id: string, allocationId: string) {
  const qc = useQueryClient();
  return useKeyedPost<{ reason: string }, Distribution>((body) => ({ path: `/distributions/${id}/allocations/${allocationId}/challenge`, body }), () => qc.invalidateQueries({ queryKey: k.all }));
}

export const useCalculate = <R,>(mode: Mode) => useMutation({ mutationFn: (body: object) => api<R>(`/ledger/equity/${mode}`, { method: "POST", body }) });
