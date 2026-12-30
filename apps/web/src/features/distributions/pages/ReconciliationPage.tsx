import { Scale } from "lucide-react";
import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { dollarsExact } from "@/features/dashboards/format";
import { EmptyState } from "@/features/milestones/components/Bits";
import { Loading } from "@/features/startups/components/LoadState";
import { useAuthStore } from "@/stores/auth";
import { Badge, DidNotLoad } from "../components/Bits";
import { useReconciliation } from "../hooks";
import { plainDate } from "../periods";
import type { ReconciliationRun } from "../types";

const LOOK = { ok: { label: "Everything matches", tone: "bg-success-container text-on-success-container" }, mismatches: { label: "Differences found", tone: "bg-error-container text-on-error-container" } };

function Run({ run }: { run: ReconciliationRun }) {
  return (
    <li className="flex flex-col gap-gutter-sm rounded-md border border-outline-variant bg-surface-card p-gutter-lg">
      <div className="flex flex-wrap items-center justify-between gap-gutter-sm"><h2 className="font-title text-title-md">{plainDate(run.run_date)}</h2><Badge look={LOOK[run.status]} /></div>
      <p className="text-body-sm text-on-surface-muted">{run.checked} balances compared{run.skipped > 0 && `, ${run.skipped} left for the next run because money was moving`}. {run.trigger === "beat" ? "Nightly run." : "Started by hand."}</p>
      {run.mismatches.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-body-sm tabular-nums">
            <thead><tr className="border-b border-outline-variant text-on-surface-muted">{["Account", "Our books", "Provider", "Difference"].map((h) => <th key={h} scope="col" className="py-1 pr-gutter-md font-label">{h}</th>)}</tr></thead>
            <tbody>
              {run.mismatches.map((m) => (
                <tr key={m.account} className="border-b border-outline-variant last:border-0">
                  <td className="py-1 pr-gutter-md font-mono text-mono-md">{m.account}</td>
                  {m.error || m.ledger_minor === undefined || m.provider_minor === undefined ? (
                    <td colSpan={3} className="py-1">The provider did not answer ({m.error ?? "no balance"}).</td>
                  ) : (
                    <><td className="py-1 pr-gutter-md">{dollarsExact(m.ledger_minor)}</td><td className="py-1 pr-gutter-md">{dollarsExact(m.provider_minor)}</td><td className="py-1 font-label text-error">{dollarsExact(m.provider_minor - m.ledger_minor)}</td></>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </li>
  );
}

/** The nightly comparison of the ledger with the payment provider, newest first. */
export function ReconciliationPage() {
  const admin = useAuthStore((s) => s.me?.admin);
  const allowed = Boolean(admin && (admin.is_super_admin || admin.permissions.includes("monitoring")));
  const q = useReconciliation(allowed);
  const rows = q.data?.pages.flatMap((p) => p.results) ?? [];
  if (!allowed) return <Alert title="Monitoring permission required">Your admin account does not include the monitoring permission needed to see reconciliation.</Alert>;
  return (
    <div className="flex flex-col gap-gutter-lg">
      <div>
        <h1 className="font-headline text-headline-md">Reconciliation</h1>
        <p className="text-body-md text-on-surface-muted">Every night our books are compared with the payment provider&rsquo;s balances.</p>
      </div>
      {q.isPending ? (
        <Loading label="Loading runs..." />
      ) : q.isError && !q.data ? (
        <DidNotLoad error={q.error} onRetry={q.refetch} />
      ) : rows.length === 0 ? (
        <EmptyState icon={<Scale className="h-8 w-8 text-on-surface-muted" aria-hidden="true" />} title="No runs yet">The first run happens tonight.</EmptyState>
      ) : (
        <ul className="flex flex-col gap-gutter-md">{rows.map((r) => <Run key={r.id} run={r} />)}</ul>
      )}
      {q.hasNextPage && <Button variant="secondary" className="mx-auto w-auto" loading={q.isFetchingNextPage} loadingLabel="Loading..." onClick={() => q.fetchNextPage()}>Load more</Button>}
    </div>
  );
}
