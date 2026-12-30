export type MilestoneStatus = "pending" | "submitted" | "approved" | "rejected" | "escalated" | "released" | "partially_released" | "refunded";
export type EvidenceFile = { id: string; filename: string; size_bytes: number; content_type: string };
export type PayoutStatus = "pending" | "sent" | "paid" | "failed" | "reversed";
export type Release = {
  id: string;
  gross_minor: number;
  fee_minor: number;
  net_minor: number;
  status: "pending" | "posted" | "transferred" | "paid_out" | "failed" | "reversed";
  /** Why it waits, for example `no_active_payout_account` or `not_authorized:<reasons>`. Empty when it does not. */
  waiting_reason: string;
  payout_status: PayoutStatus | null;
};
/** All money is in minor units. The fee and net are for what is still unreleased. */
export type Milestone = {
  id: string;
  seq: number;
  title: string;
  description: string;
  status: MilestoneStatus;
  currency: string;
  release_amount_minor: number;
  released_amount_minor: number;
  founder_fee_minor: number;
  net_to_founder_minor: number;
  due_at: string;
  submitted_at: string | null;
  review_deadline_at: string | null;
  decided_at: string | null;
  decision_reason: string;
  evidence: { text: string; documents: EvidenceFile[] } | null;
  is_overdue: boolean;
  release: Release | null;
  payout_hold_until: string | null;
};
export type EscalatedMilestone = Milestone & { contract_id: string; startup_name: string; escalated_at: string | null };
export type PayoutAccount = { status: "pending" | "active" | "restricted"; bank_last4: string; onboarded_at: string | null; hold_until: string | null };
export type Payout = {
  id: string;
  source: "release" | "distribution" | "seller_earning";
  /** Set for a payout of a profit distribution. */
  distribution_id: string | null;
  amount_minor: number;
  currency: string;
  status: PayoutStatus;
  waiting_reason: string;
  contract_id: string | null;
  milestone_seq: number | null;
  sent_at: string | null;
  paid_at: string | null;
};
export type StatementEntry = { entry_id: string; kind: string; created_at: string; amount_minor: number; label: string };
export type Statement = {
  generated_at: string;
  funded_minor: number;
  held_balance_minor: number;
  released_gross_minor: number;
  /** The investor's fees are null for the founder. */
  fees: { investor_minor: number | null; founder_minor: number; investor_refunded_minor: number | null };
  paid_out_minor: number;
  refunded_minor: number;
  distributions_minor: number;
  entries: { results: StatementEntry[]; next_cursor: string | null };
  /** The totals were frozen when the contract was completed. */
  final: boolean;
};
