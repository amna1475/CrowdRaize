import { useState } from "react";
import { Link, useParams } from "react-router";
import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { LegalPanel } from "@/features/legal/components/LegalPanel";
import { LoadError, Loading } from "@/features/startups/components/LoadState";
import { ChatPanel } from "../components/ChatPanel";
import { DealStatusBadge } from "../components/DealStatusBadge";
import { OfferPanel } from "../components/OfferPanel";
import { PrivatePanel } from "../components/PrivatePanel";
import { SummaryPanel } from "../components/SummaryPanel";
import { dealMessage } from "../errors";
import { useAbandon, useDeal } from "../hooks";
import { useRoomLive } from "../realtime";
import type { DealDetail } from "../types";

function AbandonForm({ deal }: { deal: DealDetail }) {
  const abandon = useAbandon(deal.id);
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  if (!open) {
    return (
      <Button variant="ghost" className="w-auto text-error hover:bg-error-container" onClick={() => setOpen(true)}>
        Abandon deal
      </Button>
    );
  }
  return (
    <form
      className="flex w-full max-w-[420px] flex-col gap-gutter-xs rounded border border-error/30 bg-error-container/40 p-gutter-sm"
      onSubmit={(e) => {
        e.preventDefault();
        abandon.mutate(reason.trim(), { onSuccess: () => setOpen(false) });
      }}
    >
      <label htmlFor="abandon-reason" className="font-label text-label-md">
        Why are you walking away? {deal.counterpart.full_name} will see this. (10 to 500 characters)
      </label>
      <textarea id="abandon-reason" rows={3} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} className="rounded border border-outline-variant bg-surface-card p-gutter-sm text-body-sm" />
      {abandon.isError && <Alert>{dealMessage(abandon.error)}</Alert>}
      <div className="flex gap-gutter-sm">
        <Button type="submit" className="w-auto bg-error text-on-error hover:bg-error" disabled={reason.trim().length < 10} loading={abandon.isPending} loadingLabel="Abandoning...">
          Abandon this deal
        </Button>
        <Button variant="secondary" className="w-auto" onClick={() => setOpen(false)}>
          Keep negotiating
        </Button>
      </div>
    </form>
  );
}

/** Deal room: offers & counter-offers at the top, chat + AI advisory side-by-side, term sheet & summary below. */
export function DealRoomPage() {
  const { id = "" } = useParams();
  const q = useDeal(id);
  const live = useRoomLive(id, q.data?.my_party);
  const [draft, setDraft] = useState("");

  if (q.isPending) return <Loading label="Opening the deal room..." />;
  if (q.isError) return <LoadError error={q.error} onRetry={() => q.refetch()} what="This deal" />;
  const deal = q.data;
  const canAbandon = deal.status !== "abandoned" && deal.status !== "contracted" && !deal.contract_id;

  return (
    <div className="flex flex-col gap-gutter-md">
      <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
        <div className="flex flex-wrap items-center gap-gutter-md">
          <Link to="/deals" className="font-label text-label-md text-primary hover:underline">
            ← Deals
          </Link>
          <h1 className="font-title text-title-md">
            Deal room · {deal.startup.name} <span className="font-body text-body-md text-on-surface-muted">with {deal.counterpart.full_name}</span>
          </h1>
        </div>
        <div className="flex items-center gap-gutter-sm">
          <Link to="/tools/equity-calculator" className="font-label text-label-md text-primary hover:underline">Equity calculator</Link>
          <DealStatusBadge status={deal.status} />
          {deal.contract_id && (
            <Link to={`/contracts/${deal.contract_id}`} className="inline-flex min-h-10 items-center rounded bg-primary px-gutter-md font-label text-label-md text-on-primary hover:bg-primary-hover">
              Open contract
            </Link>
          )}
        </div>
      </div>

      {deal.status === "abandoned" && (
        <Alert tone="warning" title={`Abandoned by the ${deal.abandoned_by ?? "other party"}`}>
          {deal.abandoned_reason ?? "No reason was given."} This room is now read-only.
        </Alert>
      )}
      {deal.status === "summary_pending" && <Alert tone="info">A summary is waiting for both of you to confirm. Terms are locked until it is confirmed or someone asks for changes.</Alert>}

      <OfferPanel deal={deal} />

      <div className="grid grid-cols-1 items-start gap-gutter-lg lg:grid-cols-12">
        <ChatPanel key={deal.id} deal={deal} live={live} draft={draft} setDraft={setDraft} />
        <PrivatePanel deal={deal} live={live} onUse={(t) => setDraft(t)} />
      </div>

      <LegalPanel dealId={deal.id} otherParty={deal.counterpart.full_name} locked={deal.status === "abandoned"} />

      <SummaryPanel deal={deal} />

      {canAbandon && <div className="flex justify-end"><AbandonForm deal={deal} /></div>}
    </div>
  );
}
