import { useState } from "react";
import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { CHALLENGE_MAX, CHALLENGE_MIN } from "../constants";
import { distributionMessage } from "../errors";
import { useChallenge } from "../hooks";

/** The investor questions one payment. It waits for CrowdRaise; every other payment goes on. */
export function ChallengeForm({ distributionId, allocationId, onClose }: { distributionId: string; allocationId: string; onClose: () => void }) {
  const [reason, setReason] = useState("");
  const send = useChallenge(distributionId, allocationId);
  return (
    <form
      className="flex flex-col gap-gutter-sm rounded border border-primary/40 p-gutter-md"
      onSubmit={(e) => {
        e.preventDefault();
        send.mutate({ reason: reason.trim() }, { onSuccess: onClose });
      }}
    >
      <label htmlFor="challenge-reason" className="font-label text-label-md">What looks wrong? ({CHALLENGE_MIN} to 2,000 characters)</label>
      <textarea id="challenge-reason" rows={4} maxLength={CHALLENGE_MAX} value={reason} onChange={(e) => setReason(e.target.value)} className="rounded border border-outline-variant bg-surface p-gutter-sm text-body-sm" />
      <p className="text-body-sm text-on-surface-muted">Your payment waits while CrowdRaise checks it. The founder can read what you write.</p>
      {send.isError && <Alert>{distributionMessage(send.error)}</Alert>}
      <div className="flex flex-wrap gap-gutter-sm">
        <Button type="submit" className="w-auto" disabled={reason.trim().length < CHALLENGE_MIN} loading={send.isPending} loadingLabel="Sending...">Send question</Button>
        <Button variant="secondary" className="w-auto" disabled={send.isPending} onClick={onClose}>Cancel</Button>
      </div>
    </form>
  );
}
