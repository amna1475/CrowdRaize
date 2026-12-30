import { ExternalLink } from "lucide-react";
import { useState } from "react";
import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { dollarsExact } from "@/features/dashboards/format";
import { Amount } from "@/features/milestones/components/Bits";
import { formatDate } from "@/features/platform/format";
import { distributionMessage } from "../errors";
import { usePay } from "../hooks";
import type { Distribution } from "../types";
import { Panel } from "./Bits";

/** The founder approves the total and then pays it by bank debit. */
export function PayBox({ d }: { d: Distribution }) {
  const [sure, setSure] = useState(false);
  const approve = usePay(d.id, "approve");
  const link = usePay(d.id, "funding-link");
  const total = dollarsExact(d.distributable_minor ?? 0);

  if (d.status === "computed") {
    return (
      <Panel title="Approve this distribution" note={`Check the amounts below. After you approve, you pay ${total} plus the bank's processing cost, and CrowdRaise sends each investor their share.`}>
        {approve.isError && <Alert>{distributionMessage(approve.error)}</Alert>}
        {sure ? (
          <div className="flex flex-wrap items-center gap-gutter-sm">
            <p className="text-body-md">Approve {total} for your investors?</p>
            <Button className="w-auto" loading={approve.isPending} loadingLabel="Approving..." onClick={() => approve.mutate()}>Yes, approve</Button>
            <Button variant="secondary" className="w-auto" disabled={approve.isPending} onClick={() => setSure(false)}>Not yet</Button>
          </div>
        ) : (
          <Button className="w-auto self-start" onClick={() => setSure(true)}>Approve {total}</Button>
        )}
      </Panel>
    );
  }
  if (d.status !== "approved" && d.status !== "funding") return null;
  const p = d.payment;
  const expired = Boolean(p?.expires_at && new Date(p.expires_at).getTime() <= Date.now());
  return (
    <Panel title="Pay for this distribution" note="You pay by bank debit on our payment partner's page. Investors are paid after your bank confirms, which can take a few business days.">
      {p && (
        <dl className="max-w-[420px] divide-y divide-outline-variant text-body-md tabular-nums">
          <Amount label="For your investors" value={total} />
          <Amount label="Bank processing cost" value={dollarsExact(p.processing_cost_minor)} />
          <Amount label="You pay" value={dollarsExact(p.total_due_minor)} strong />
        </dl>
      )}
      {p?.failure && <Alert title="The last payment did not work">{p.failure}</Alert>}
      {link.isError && <Alert>{distributionMessage(link.error)}</Alert>}
      {p?.processing ? (
        <Alert tone="info">Your bank is processing the payment. This page updates by itself.</Alert>
      ) : p?.url && !expired ? (
        <div>
          <a href={p.url} target="_blank" rel="noopener noreferrer" className="inline-flex min-h-[44px] w-fit items-center gap-2 rounded bg-primary px-gutter-lg font-label text-label-lg text-on-primary hover:bg-primary-hover">
            Continue to your bank <ExternalLink className="h-4 w-4" aria-hidden="true" />
          </a>
          {p.expires_at && <p className="mt-1 text-body-sm text-on-surface-muted">This link works until {formatDate(p.expires_at)}.</p>}
        </div>
      ) : (
        <Button className="w-auto self-start" loading={link.isPending} loadingLabel="Preparing..." onClick={() => link.mutate()}>Get a payment link</Button>
      )}
    </Panel>
  );
}
