import { Link, useParams } from "react-router";
import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { dollarsExact } from "@/features/dashboards/format";
import { Amount } from "@/features/milestones/components/Bits";
import { formatDate } from "@/features/platform/format";
import { Loading } from "@/features/startups/components/LoadState";
import { Badge, DidNotLoad, Panel } from "../components/Bits";
import { ReportForm } from "../components/ReportForm";
import { FLAG_LABEL, REPORT_LOOK } from "../constants";
import { useDistributions, useReports } from "../hooks";
import { periodLabel } from "../periods";
import type { DistributionRow, PnLReport } from "../types";

function ReportCard({ r, distribution }: { r: PnLReport; distribution?: DistributionRow }) {
  return (
    <li className="flex flex-col gap-gutter-sm py-gutter-md">
      <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
        <div><h3 className="font-label text-label-lg">{periodLabel(r.period_start, r.frequency)}</h3><p className="text-body-sm text-on-surface-muted">Sent {formatDate(r.submitted_at)}</p></div>
        <Badge look={REPORT_LOOK[r.status]} />
      </div>
      <dl className="max-w-[420px] text-body-sm tabular-nums">
        <Amount label="Revenue" value={dollarsExact(r.revenue_minor)} />
        <Amount label="Expenses" value={dollarsExact(r.expenses_minor)} />
        <Amount label={r.net_profit_minor < 0 ? "Loss" : "Profit"} value={dollarsExact(Math.abs(r.net_profit_minor))} strong />
      </dl>
      {r.notes && <p className="whitespace-pre-line text-body-sm">{r.notes}</p>}
      {r.attachment && <p className="break-all text-body-sm text-on-surface-muted">File: {r.attachment.filename}</p>}
      {r.review_reason && <Alert tone="warning" title="CrowdRaise sent this report back">{r.review_reason}</Alert>}
      {r.flags.length > 0 && r.status !== "rejected" && (
        <Alert tone="warning" title="CrowdRaise checks this report before investors are paid">
          <ul className="list-disc pl-5">{r.flags.map((f) => <li key={f.code}>{FLAG_LABEL[f.code] ?? "Another point"}: {f.detail}</li>)}</ul>
        </Alert>
      )}
      {distribution ? (
        <Link to={`/distributions/${distribution.id}`} className="font-label text-label-md text-primary hover:underline">Open the distribution of {dollarsExact(distribution.distributable_minor ?? 0)} →</Link>
      ) : (
        r.status === "accepted" && <p className="text-body-sm text-on-surface-muted">{r.net_profit_minor < 0 ? "A loss, so there is no profit to share. It is taken off later profits." : "Nothing to pay out for this period."}</p>
      )}
    </li>
  );
}

/** The founder's profit and loss reports of one startup. */
export function PnLPage() {
  const { id = "" } = useParams();
  const reports = useReports(id);
  const distributions = useDistributions(id);
  const rows = reports.data?.pages.flatMap((p) => p.results) ?? [];
  const made = distributions.data?.pages.flatMap((p) => p.results) ?? [];
  if (reports.isPending || distributions.isPending) return <Loading label="Loading your reports..." />;
  if (reports.isError && !reports.data) return <DidNotLoad error={reports.error} onRetry={reports.refetch} />;
  return (
    <div className="flex flex-col gap-gutter-lg">
      <ReportForm startupId={id} reports={rows} />
      <Panel title="Your reports">
        {distributions.isError && <DidNotLoad error={distributions.error} onRetry={distributions.refetch} />}
        {rows.length === 0 ? (
          <p className="text-body-sm text-on-surface-muted">No reports yet. We remind you before a report is due.</p>
        ) : (
          <ul className="divide-y divide-outline-variant">{rows.map((r) => <ReportCard key={r.id} r={r} distribution={made.find((d) => d.pnl_report_id === r.id)} />)}</ul>
        )}
        {reports.hasNextPage && <Button variant="secondary" className="w-auto self-start" loading={reports.isFetchingNextPage} loadingLabel="Loading..." onClick={() => { void reports.fetchNextPage(); void distributions.fetchNextPage(); }}>Load more</Button>}
      </Panel>
    </div>
  );
}
