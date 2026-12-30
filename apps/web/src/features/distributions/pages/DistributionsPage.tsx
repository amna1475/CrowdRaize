import { ChartPie } from "lucide-react";
import { Link } from "react-router";
import { Button } from "@/components/ui/Button";
import { dollarsExact } from "@/features/dashboards/format";
import { EmptyState } from "@/features/milestones/components/Bits";
import { Loading } from "@/features/startups/components/LoadState";
import { useAuthStore } from "@/stores/auth";
import { Badge, DidNotLoad } from "../components/Bits";
import { DISTRIBUTION_LOOK, amountOf } from "../constants";
import { useDistributions } from "../hooks";
import { periodLabel } from "../periods";

/** Profit shares: the founder's to approve and pay, or the investor's to receive. */
export function DistributionsPage() {
  const role = useAuthStore((s) => s.me?.role);
  const q = useDistributions();
  const rows = q.data?.pages.flatMap((p) => p.results) ?? [];
  return (
    <div className="flex flex-col gap-gutter-lg">
      <div>
        <h1 className="font-headline text-headline-md">Distributions</h1>
        <p className="text-body-md text-on-surface-muted">{role === "investor" ? "Your share of the profit of the startups you invested in." : role === "founder" ? "The profit you share with your investors. Send a report from your startup's page to start one." : "Every distribution on the platform."}</p>
      </div>
      {q.isPending ? (
        <Loading label="Loading distributions..." />
      ) : q.isError && !q.data ? (
        <DidNotLoad error={q.error} onRetry={q.refetch} />
      ) : rows.length === 0 ? (
        <EmptyState icon={<ChartPie className="h-8 w-8 text-on-surface-muted" aria-hidden="true" />} title="No distributions yet">
          {role === "founder" ? <>They appear after you report a profit. <Link to="/startups" className="text-primary underline">Open your startups</Link></> : "They appear after a founder reports a profit for a period."}
        </EmptyState>
      ) : (
        <ul className="divide-y divide-outline-variant rounded-md border border-outline-variant bg-surface-card">
          {rows.map((d) => (
            <li key={d.id} className="flex flex-wrap items-center justify-between gap-gutter-sm px-gutter-lg py-gutter-md">
              <div className="min-w-0">
                <Link to={`/distributions/${d.id}`} className="font-title text-title-md text-primary hover:underline">{d.startup_name}, {periodLabel(d.period_start, d.frequency)}</Link>
                <p className="text-body-sm text-on-surface-muted tabular-nums">{d.viewer_role === "investor" ? "Your share" : "For investors"}: {dollarsExact(amountOf(d))}</p>
              </div>
              <Badge look={DISTRIBUTION_LOOK[d.status]} />
            </li>
          ))}
        </ul>
      )}
      {q.hasNextPage && <Button variant="secondary" className="mx-auto w-auto" loading={q.isFetchingNextPage} loadingLabel="Loading..." onClick={() => q.fetchNextPage()}>Load more</Button>}
    </div>
  );
}
