import { milestoneMessage } from "@/features/milestones/errors";
import { ApiError } from "@/lib/api";

/** The first message of possibly nested field errors, e.g. `{holders: [{}, {pct: ["..."]}]}`. */
function firstText(value: unknown): string | null {
  if (typeof value === "string") return value;
  if (!value || typeof value !== "object") return null;
  for (const inner of Object.values(value)) {
    const text = firstText(inner);
    if (text) return text;
  }
  return null;
}

/** One sentence for a failed report, distribution or calculator call. */
export function distributionMessage(e: unknown): string {
  if (!(e instanceof ApiError)) return milestoneMessage(e);
  switch (e.code) {
    case "no_distribution_contract":
      return "None of your active contracts asks for a report of this length. Check the period type in your contract.";
    case "pnl_period_exists":
      return "There is already a report for this period.";
    case "later_period_computed":
      return "A later period was already worked out, so an earlier one cannot be added any more.";
    case "already_challenged":
      return "This payment is already under review.";
    case "challenge_window_closed":
      return "The time to question this payment is over.";
    case "allocation_not_challengeable":
      return "This payment can no longer be questioned.";
    case "held_payments_disabled":
      return "Payments are switched off right now. Try again later.";
    case "payment_processing":
      return "Your bank is already processing this payment.";
    case "provider_unavailable":
      return "The payment provider does not answer right now. Try again in a moment.";
    case "invalid_status_transition":
      return "This was changed somewhere else. The page now shows its current state.";
    case "validation_error":
      return firstText(e.details.fields) ?? e.message;
    default:
      return milestoneMessage(e);
  }
}
