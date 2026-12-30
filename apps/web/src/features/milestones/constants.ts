import type { MilestoneStatus, PayoutStatus, Release } from "./types";

export const STATUS_LABEL: Record<MilestoneStatus, string> = {
  pending: "Not started",
  submitted: "Waiting for review",
  approved: "Approved",
  rejected: "Changes requested",
  escalated: "With CrowdRaise",
  released: "Released",
  partially_released: "Partly released",
  refunded: "Refunded",
};
export const STATUS_TONE: Record<MilestoneStatus, string> = {
  pending: "bg-surface-muted text-on-surface-muted",
  submitted: "bg-primary-container text-on-primary-container",
  approved: "bg-success-container text-on-success-container",
  rejected: "bg-warning-container text-on-warning-container",
  escalated: "bg-tertiary-container text-on-tertiary-container",
  released: "bg-success-container text-on-success-container",
  partially_released: "bg-warning-container text-on-warning-container",
  refunded: "bg-surface-muted text-on-surface-muted",
};
export const PAYOUT_LABEL: Record<PayoutStatus, string> = { pending: "Waiting", sent: "On its way", paid: "Paid", failed: "Failed", reversed: "Returned" };

/** The states in which the founder can send evidence (milestones/constants.py SUBMITTABLE). */
export const SUBMITTABLE: MilestoneStatus[] = ["pending", "rejected", "partially_released"];
export const TEXT_MIN = 20;
export const REASON_MIN = 10;

const WAITING: Record<string, string> = {
  no_active_payout_account: "Waiting for the founder's payout account.",
  payout_account_change_hold: "Waiting for the hold after the bank account change to end.",
  release_dispute_open: "Waiting for a dispute to be decided.",
  founder_suspended: "Waiting for CrowdRaise to finish an account review.",
  account_suspended: "Waiting for CrowdRaise to finish an account review.",
  payout_hold: "Waiting for CrowdRaise to review this payment.",
  funds_not_moved: "Waiting for the investor's payment to arrive in the held account.",
  not_authorized: "Waiting for checks on the contract to clear.",
};
/** Some reasons carry details after a colon. */
export const waitingText = (reason: string) => (reason ? (WAITING[reason.split(":")[0]!] ?? "Waiting for a check to finish.") : null);

export function releaseText(r: Release): string {
  const waiting = waitingText(r.waiting_reason);
  if (waiting) return waiting;
  if (r.payout_status === "paid" || r.status === "paid_out") return "Paid to the founder's bank.";
  if (r.payout_status === "sent") return "On its way to the founder's bank.";
  if (r.status === "failed" || r.payout_status === "failed") return "The transfer failed. CrowdRaise is looking into it.";
  if (r.status === "reversed" || r.payout_status === "reversed") return "The transfer was returned. CrowdRaise is looking into it.";
  return "The release is being processed.";
}
