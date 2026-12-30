import { useState } from "react";
import { Link, useParams } from "react-router";
import { Button } from "@/components/ui/Button";
import { dollarsExact } from "@/features/dashboards/format";
import { Amount } from "@/features/milestones/components/Bits";
import { waitingText } from "@/features/milestones/constants";
import { formatDate } from "@/features/platform/format";
import { Loading } from "@/features/startups/components/LoadState";
import { Badge, DidNotLoad, Panel } from "../components/Bits";
import { ChallengeForm } from "../components/ChallengeForm";
import { PayBox } from "../components/PayBox";
import { ALLOCATION_LOOK, DISTRIBUTION_LOOK, HOLD_LABEL, amountOf } from "../constants";
import { useDistribution } from "../hooks";
import { pctText } from "../numbers";
import { periodLabel } from "../periods";
import type { Allocation, Distribution } from "../types";

const share = (a: Allocation) => (a.ratio_pct ? `${pctText(a.share_pct)} equity, ${pctText(a.ratio_pct)} of profit is shared` : `${pctText(a.share_pct)} of revenue`);

function AllocationRow({ d, a }: { d: Distribution; a: Allocation }) {
  const [asking, setAsking] = useState(false);
  const investor = d.viewer_role === "investor";
  const noAccount = a.status === "pending" && a.waiting_reason === "no_active_payout_account";
  return (
    <li className="flex flex-col gap-gutter-sm py-gutter-md text-body-sm">
      <div className="flex flex-wrap items-start justify-between gap-gutter-sm">
        <div className="min-w-0">
          {!investor && <p className="font-label text-label-lg">{a.investor_name}</p>}
          <p className="text-on-surface-muted">{share(a)}</p>
          <Link to={`/contracts/${a.contract_id}`} className="text-primary hover:underline">Contract<span className="sr-only"> of {a.investor_name}</span></Link>
        </div>
        <div className="flex items-center gap-gutter-md"><span className="font-label text-label-lg tabular-nums">{dollarsExact(a.amount_minor)}</span><Badge look={ALLOCATION_LOOK[a.status]} /></div>
      </div>
      {a.sent_at && <p className="text-on-surface-muted">Sent {formatDate(a.sent_at)}</p>}
      {noAccount && investor ? (
        <p>Waiting for your payout account. <Link to="/settings/payouts" className="font-label text-primary underline">Set up payouts</Link></p>
      ) : (
        a.status === "pending" && a.waiting_reason && <p className="text-on-surface-muted">{noAccount ? "Waiting for the investor's payout account." : waitingText(a.waiting_reason)}</p>
      )}
      {a.status === "failed" && <p className="text-on-surface-muted">CrowdRaise is looking into it. The money stays set aside for this payment.</p>}
      {a.holds.map((h) => <p key={h.id}><span className="font-label">{h.source ? HOLD_LABEL[h.source] : "CrowdRaise is reviewing this payment"}.</span> {h.reason}</p>)}
      {a.can_challenge && !asking && (
        <div className="flex flex-wrap items-center gap-gutter-sm">
          <Button variant="secondary" className="w-auto" onClick={() => setAsking(true)}>Question this amount</Button>
          <p className="text-on-surface-muted">Possible until {formatDate(d.challenge_ends_at)}.</p>
        </div>
      )}
      {asking && <ChallengeForm distributionId={d.id} allocationId={a.id} onClose={() => setAsking(false)} />}
    </li>
  );
}

function Workings({ d }: { d: Distribution }) {
  const w = d.workings;
  if (!w) return null;
  const loss = w.net_profit_minor < 0;
  return (
    <Panel title="How this was worked out" note="Equity holders share the profit left after earlier losses. Revenue-share investors get a part of revenue, also in a loss.">
      <dl className="max-w-[460px] divide-y divide-outline-variant text-body-sm tabular-nums">
        <Amount label="Revenue" value={dollarsExact(w.revenue_minor)} />
        <Amount label={loss ? "Net loss" : "Net profit"} value={dollarsExact(Math.abs(w.net_profit_minor))} />
        <Amount label="Earlier losses not yet recovered" value={dollarsExact(w.carry_before_minor)} />
        <Amount label="Profit after losses" value={dollarsExact(w.profit_after_losses_minor)} />
        <Amount label="Losses left for the next period" value={dollarsExact(w.carry_after_minor)} />
        <Amount label="For investors" value={dollarsExact(d.distributable_minor ?? 0)} strong />
      </dl>
    </Panel>
  );
}

/** One distribution. The founder approves and pays it; an investor sees only their own part. */
export function DistributionPage() {
  const { id = "" } = useParams();
  const q = useDistribution(id);
  if (q.isPending) return <Loading label="Opening the distribution..." />;
  if (q.isError && !q.data) return <DidNotLoad error={q.error} onRetry={q.refetch} />;
  const d = q.data!;
  const investor = d.viewer_role === "investor";
  return (
    <div className="flex flex-col gap-gutter-lg">
      <div>
        <Link to="/distributions" className="font-label text-label-md text-primary hover:underline">← Distributions</Link>
        <div className="mt-1 flex flex-wrap items-center gap-gutter-sm"><h1 className="font-headline text-headline-md">{d.startup_name}, {periodLabel(d.period_start, d.frequency)}</h1><Badge look={DISTRIBUTION_LOOK[d.status]} /></div>
        <p className="text-body-md tabular-nums text-on-surface-muted">{investor ? "Your share" : "For investors"}: <span className="font-label text-on-surface">{dollarsExact(amountOf(d))}</span>{d.completed_at && `, completed ${formatDate(d.completed_at)}`}</p>
      </div>
      {d.viewer_role === "founder" && <PayBox key={d.status} d={d} />}
      <Panel title={investor ? "Your payment" : "Payments to investors"} note={investor && ["computed", "approved", "funding"].includes(d.status) ? "It is sent after the founder has approved and paid for this distribution." : undefined}>
        <ul className="divide-y divide-outline-variant">{d.allocations.map((a) => <AllocationRow key={a.id} d={d} a={a} />)}</ul>
      </Panel>
      <Workings d={d} />
      {d.refunds.length > 0 && (
        <Panel title="Returned to the founder" note="A payment was corrected after the founder had paid, so the difference goes back.">
          <ul className="divide-y divide-outline-variant text-body-sm tabular-nums">
            {d.refunds.map((r) => <li key={r.id} className="flex justify-between py-gutter-sm"><span>{dollarsExact(r.amount_minor)}, {formatDate(r.created_at)}</span><span className="text-on-surface-muted">{r.status === "succeeded" ? "Returned" : r.status === "failed" ? "CrowdRaise is looking into it" : "On its way"}</span></li>)}
          </ul>
        </Panel>
      )}
    </div>
  );
}
