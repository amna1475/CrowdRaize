import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef } from "react";
import { k as contractKeys } from "@/features/contracts/hooks";
import type { Page } from "@/features/platform/types";
import { api, ApiError } from "@/lib/api";
import type { EscalatedMilestone, Milestone, Payout, PayoutAccount, Statement } from "./types";

/** Contract keys come first, so a live contract update refreshes the milestones and statement too. */
export const k = {
  list: (contractId: string) => [...contractKeys.one(contractId), "milestones"] as const,
  statement: (contractId: string) => [...contractKeys.one(contractId), "statement"] as const,
  account: ["payouts", "account"] as const,
  payouts: ["payouts", "list"] as const,
  escalated: ["admin", "milestones", "escalated"] as const,
};

/** The server is still moving the money of an approved milestone, and nothing blocks it. */
const isMoving = (m: Milestone) => m.status === "approved" && (!m.release || (["pending", "posted"].includes(m.release.status) && !m.release.waiting_reason));

export const milestonesQuery = (contractId: string) => ({
  queryKey: k.list(contractId),
  queryFn: async () => (await api<Page<Milestone>>(`/contracts/${contractId}/milestones`)).results,
});
export const useMilestones = (contractId: string) => useQuery({ ...milestonesQuery(contractId), refetchInterval: (q) => (q.state.data?.some(isMoving) ? 5_000 : false) });

const cursorPages = { initialPageParam: null as string | null };
export const useStatement = (contractId: string) =>
  useInfiniteQuery({
    ...cursorPages,
    queryKey: k.statement(contractId),
    queryFn: ({ pageParam }) => api<Statement>(`/contracts/${contractId}/statement`, { query: { cursor: pageParam } }),
    getNextPageParam: (last) => last.entries.next_cursor,
  });
export const usePayouts = () =>
  useInfiniteQuery({ ...cursorPages, queryKey: k.payouts, queryFn: ({ pageParam }) => api<Page<Payout>>("/payouts", { query: { cursor: pageParam } }), getNextPageParam: (last) => last.next_cursor });
export const useEscalated = (enabled: boolean) =>
  useInfiniteQuery({
    ...cursorPages,
    enabled,
    queryKey: k.escalated,
    queryFn: ({ pageParam }) => api<Page<EscalatedMilestone>>("/admin/milestones/escalated", { query: { cursor: pageParam } }),
    getNextPageParam: (last) => last.next_cursor,
  });

/** `null` until the founder has started the setup (the API answers 404). */
export const usePayoutAccount = ({ enabled = true, poll = false } = {}) =>
  useQuery({
    queryKey: k.account,
    enabled,
    queryFn: async (): Promise<PayoutAccount | null> => {
      try {
        return await api<PayoutAccount>("/payouts/account");
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return null;
        throw e;
      }
    },
    refetchInterval: (q) => (poll && q.state.data?.status === "pending" ? 5_000 : false),
  });

/**
 * A POST with an `Idempotency-Key`. After a lost connection the same request is sent again with the same key, so the
 * server acts once; any answer from the server, or a changed request, starts a new key.
 */
export function useKeyedPost<V, R>(request: (v: V) => { path: string; body?: object }, refresh: () => Promise<unknown>) {
  const sent = useRef<{ request: string; key: string } | null>(null);
  return useMutation({
    mutationFn: (v: V) => {
      const { path, body } = request(v);
      const signature = JSON.stringify([path, body]);
      if (sent.current?.request !== signature) sent.current = { request: signature, key: crypto.randomUUID() };
      return api<R>(path, { method: "POST", body, idempotencyKey: sent.current.key });
    },
    onSuccess: () => {
      sent.current = null;
      return refresh();
    },
    onError: (e) => {
      if (e instanceof ApiError && e.status === 0) return;
      sent.current = null;
      void refresh(); // someone else may have changed it
    },
  });
}

export function useSubmitEvidence(contractId: string, milestoneId: string) {
  const qc = useQueryClient();
  return useKeyedPost<{ text: string; document_ids: string[] }, Milestone>((body) => ({ path: `/milestones/${milestoneId}/submit`, body }), () => qc.invalidateQueries({ queryKey: k.list(contractId) }));
}

export type Decision = { decision: "approve" | "reject"; reason: string };

/** The investor's decision, or an administrator's on an escalated milestone. */
export function useDecide(contractId: string, milestoneId: string, asAdmin: boolean) {
  const qc = useQueryClient();
  return useKeyedPost<Decision, Milestone>(
    ({ decision, reason }) => (asAdmin ? { path: `/admin/milestones/${milestoneId}/decision`, body: { decision, reason } } : { path: `/milestones/${milestoneId}/${decision}`, body: reason ? { reason } : {} }),
    () => Promise.all([qc.invalidateQueries({ queryKey: contractKeys.one(contractId) }), qc.invalidateQueries({ queryKey: ["dashboards"] }), ...(asAdmin ? [qc.invalidateQueries({ queryKey: k.escalated })] : [])]),
  );
}

export function useStartOnboarding() {
  const qc = useQueryClient();
  return useKeyedPost<void, { onboarding_url: string }>(() => ({ path: "/payouts/onboarding" }), () => qc.invalidateQueries({ queryKey: k.account }));
}
