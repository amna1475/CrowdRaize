import type { AllocationStatus, DistributionRow, DistributionStatus, Hold, ReportStatus } from "./types";

const GREY = "bg-surface-muted text-on-surface-muted";
const BLUE = "bg-primary-container text-on-primary-container";
const GREEN = "bg-success-container text-on-success-container";
const AMBER = "bg-warning-container text-on-warning-container";
const RED = "bg-error-container text-on-error-container";
type Look = { label: string; tone: string };

export const REPORT_LOOK: Record<ReportStatus, Look> = { submitted: { label: "Waiting for review", tone: BLUE }, accepted: { label: "Accepted", tone: GREEN }, rejected: { label: "Sent back", tone: AMBER } };
export const DISTRIBUTION_LOOK: Record<DistributionStatus, Look> = {
  computed: { label: "Waiting for approval", tone: BLUE },
  approved: { label: "Approved", tone: BLUE },
  funding: { label: "Waiting for payment", tone: BLUE },
  executing: { label: "Sending", tone: BLUE },
  completed: { label: "Completed", tone: GREEN },
  partially_failed: { label: "Partly sent", tone: AMBER },
  cancelled: { label: "Cancelled", tone: GREY },
};
export const ALLOCATION_LOOK: Record<AllocationStatus, Look> = { pending: { label: "Not sent yet", tone: GREY }, held: { label: "Under review", tone: AMBER }, sent: { label: "Sent", tone: GREEN }, failed: { label: "Transfer failed", tone: RED }, cancelled: { label: "Cancelled", tone: GREY } };
export const HOLD_LABEL: Record<NonNullable<Hold["source"]>, string> = { pnl_flag: "The report needs a check", investor_challenge: "Questioned by the investor", dispute: "Formal dispute", admin: "Held by CrowdRaise" };
export const FLAG_LABEL: Record<string, string> = { net_mismatch: "Your net result differs from ours", large_change: "Large change from the last period", attachment_missing: "No supporting file" };

export const NOTES_MAX = 2000;
export const CHALLENGE_MIN = 20;
export const CHALLENGE_MAX = 2000;

export const amountOf = (d: DistributionRow) => (d.viewer_role === "investor" ? d.my_amount_minor : d.distributable_minor) ?? 0;
