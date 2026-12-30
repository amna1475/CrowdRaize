import { Link, useSearchParams } from "react-router";
import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { dollarsExact } from "@/features/dashboards/format";
import { formatDate } from "@/features/platform/format";
import { Loading } from "@/features/startups/components/LoadState";
import { DidNotLoad, PayoutHold } from "../components/Bits";
import { PAYOUT_LABEL, waitingText } from "../constants";
import { milestoneMessage } from "../errors";
import { useAuthStore } from "@/stores/auth";
import { usePayoutAccount, usePayouts, useStartOnboarding } from "../hooks";
import type { PayoutAccount } from "../types";

const ACCOUNT: Record<PayoutAccount["status"] | "none", { title: string; text: string; button: string }> = {
  none: { title: "No payout account yet", text: "Connect a US bank account to receive your money. The payment provider checks your details; CrowdRaise only sees the last four digits.", button: "Set up payouts" },
  pending: { title: "Setup is not finished", text: "The payment provider still needs some details from you.", button: "Continue setup" },
  restricted: { title: "The provider needs more from you", text: "Payouts are paused until you update your details.", button: "Update your details" },
  active: { title: "Your payout account is active", text: "Changing the bank account can pause payouts for a while.", button: "Change bank account" },
};

/** Where a founder gets milestone money and an investor gets profit shares. The payment provider returns here with `?result=return` or `refresh`. */
export function PayoutsPage() {
  const [params] = useSearchParams();
  const investor = useAuthStore((s) => s.me?.role) === "investor";
  const result = params.get("result");
  const account = usePayoutAccount({ poll: result === "return" });
  const payouts = usePayouts();
  const start = useStartOnboarding();
  const a = account.data;
  const view = ACCOUNT[a?.status ?? "none"];
  const rows = payouts.data?.pages.flatMap((p) => p.results) ?? [];
  return (
    <div className="flex flex-col gap-gutter-lg">
      <div>
        <h1 className="font-headline text-headline-md">Payout account</h1>
        <p className="text-body-md text-on-surface-muted">{investor ? "Where your share of a startup's profit is sent." : "Where the money of your approved milestones is sent."}</p>
      </div>
      {account.isPending ? (
        <Loading label="Loading your payout account..." />
      ) : account.isError ? (
        <DidNotLoad error={account.error} onRetry={account.refetch} />
      ) : (
        <>
          {result === "refresh" && a?.status !== "active" && <Alert tone="warning">The setup link expired. Start again below; what you already entered is kept.</Alert>}
          {result === "return" && a?.status === "pending" && <Alert tone="info">The payment provider is still checking your details. This page updates by itself.</Alert>}
          {a?.hold_until && <PayoutHold until={a.hold_until} />}
          <section aria-label="Account" className="flex flex-col items-start gap-gutter-sm rounded-md border border-outline-variant bg-surface-card p-gutter-lg">
            <h2 className="font-title text-title-md">{view.title}</h2>
            {a?.bank_last4 && <p className="text-body-md">Bank account ending in {a.bank_last4}{a.onboarded_at && `, connected on ${formatDate(a.onboarded_at)}`}</p>}
            <p className="max-w-[64ch] text-body-sm text-on-surface-muted">{view.text}</p>
            {start.isError && <Alert>{milestoneMessage(start.error)}</Alert>}
            <Button variant={a?.status === "active" ? "secondary" : "primary"} className="w-auto" loading={start.isPending || start.isSuccess} loadingLabel="Opening the provider's page..." onClick={() => start.mutate(undefined, { onSuccess: ({ onboarding_url }) => window.location.assign(onboarding_url) })}>
              {view.button}
            </Button>
          </section>
        </>
      )}
      <section aria-label="Payouts" className="flex flex-col gap-gutter-sm rounded-md border border-outline-variant bg-surface-card p-gutter-lg">
        <h2 className="font-title text-title-md">Payouts</h2>
        {payouts.isPending ? (
          <Loading label="Loading payouts..." />
        ) : payouts.isError && !payouts.data ? (
          <DidNotLoad error={payouts.error} onRetry={payouts.refetch} />
        ) : rows.length === 0 ? (
          <p className="text-body-sm text-on-surface-muted">No payouts yet. {investor ? "Your share of a distribution" : "Money for approved milestones"} is sent once your payout account is active.</p>
        ) : (
          <ul className="divide-y divide-outline-variant text-body-sm tabular-nums">
            {rows.map((p) => (
              <li key={p.id} className="flex flex-wrap items-center justify-between gap-gutter-sm py-gutter-sm">
                <div>
                  <p className="font-label text-label-lg">{dollarsExact(p.amount_minor)}</p>
                  {p.distribution_id && <Link to={`/distributions/${p.distribution_id}`} className="text-primary hover:underline">Profit distribution</Link>}
                  {p.contract_id && p.milestone_seq !== null && <Link to={`/contracts/${p.contract_id}?tab=milestones`} className="text-primary hover:underline">Milestone {p.milestone_seq}</Link>}
                </div>
                <p className="text-right">
                  <span className="font-label">{PAYOUT_LABEL[p.status]}</span>
                  <span className="block text-on-surface-muted">{p.status === "pending" && p.waiting_reason ? (p.waiting_reason === "no_active_payout_account" ? "Waiting for your payout account." : waitingText(p.waiting_reason)) : p.paid_at ? formatDate(p.paid_at) : p.sent_at ? `Sent ${formatDate(p.sent_at)}` : ""}</span>
                </p>
              </li>
            ))}
          </ul>
        )}
        {payouts.hasNextPage && <Button variant="secondary" className="w-auto self-start" loading={payouts.isFetchingNextPage} loadingLabel="Loading..." onClick={() => payouts.fetchNextPage()}>Load more</Button>}
      </section>
    </div>
  );
}
