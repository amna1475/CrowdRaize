import { useState } from "react";
import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { TextField, inputClass } from "@/components/ui/TextField";
import { dollarsExact } from "@/features/dashboards/format";
import { ACCEPT, checkFile, uploadEvidence } from "@/features/milestones/upload";
import { NOTES_MAX } from "../constants";
import { distributionMessage } from "../errors";
import { useSendReport } from "../hooks";
import { toCents } from "../numbers";
import { FREQUENCY_LABEL, endedPeriods, periodLabel, plainDate } from "../periods";
import type { Frequency, PnLReport } from "../types";
import { Panel } from "./Bits";

const COUNT: Record<Frequency, number> = { monthly: 12, quarterly: 6, annually: 3 };
const AMOUNT = "Enter an amount such as 12,500.00.";
type FileState = { name: string; id?: string; error?: string };

/** One period of profit and loss. The net result is worked out here only to show it; the server computes its own. */
export function ReportForm({ startupId, reports }: { startupId: string; reports: PnLReport[] }) {
  const [frequency, setFrequency] = useState<Frequency>(reports[0]?.frequency ?? "quarterly");
  const [chosen, setChosen] = useState("");
  const [revenue, setRevenue] = useState("");
  const [expenses, setExpenses] = useState("");
  const [ownNet, setOwnNet] = useState("");
  const [notes, setNotes] = useState("");
  const [file, setFile] = useState<FileState | null>(null);
  const [checked, setChecked] = useState(false);
  const send = useSendReport(startupId);

  const taken = new Set(reports.filter((r) => r.frequency === frequency && r.status !== "rejected").map((r) => r.period_start));
  const options = endedPeriods(frequency, COUNT[frequency]).filter((p) => !taken.has(p.start));
  const period = options.find((p) => p.start === chosen) ?? options[0];
  const rev = toCents(revenue);
  const exp = toCents(expenses);
  const own = ownNet.trim() ? toCents(ownNet, { negative: true }) : null;
  const ownWrong = ownNet.trim() !== "" && own === null;
  const uploading = Boolean(file && !file.id && !file.error);
  const net = rev !== null && exp !== null ? rev - exp : null;

  const choose = (f: File | undefined) => {
    if (!f) return;
    const problem = checkFile(f);
    setFile({ name: f.name, ...(problem ? { error: problem } : {}) });
    if (problem) return;
    // A file chosen later replaces this one, so a late answer must not change it.
    const finish = (patch: Partial<FileState>) => setFile((now) => (now?.name === f.name ? { ...now, ...patch } : now));
    uploadEvidence(f, "pnl_attachment").then((id) => finish({ id }), (e) => finish({ error: distributionMessage(e) }));
  };

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    setChecked(true);
    if (!period || rev === null || exp === null || ownWrong || uploading || file?.error) return;
    send.mutate(
      { period_start: period.start, period_end: period.end, currency: "USD", revenue_minor: rev, expenses_minor: exp, reported_net_minor: own, attachment_id: file?.id ?? null, notes: notes.trim() },
      {
        onSuccess: () => {
          for (const clear of [setChosen, setRevenue, setExpenses, setOwnNet, setNotes]) clear("");
          setFile(null);
          setChecked(false);
        },
      },
    );
  };

  return (
    <Panel title="Send a report" note="Use whole calendar periods that have ended. Your contract says how often you report. CrowdRaise works out what each investor receives; you approve it before any money moves.">
      <form noValidate onSubmit={submit} className="flex flex-col gap-gutter-md">
        <div className="grid grid-cols-1 gap-gutter-md sm:grid-cols-2">
          <div className="flex flex-col gap-gutter-xs">
            <label htmlFor="pnl-frequency" className="font-label text-label-md">Period type</label>
            <select id="pnl-frequency" value={frequency} onChange={(e) => setFrequency(e.target.value as Frequency)} className={inputClass}>
              {Object.entries(FREQUENCY_LABEL).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </div>
          <div className="flex flex-col gap-gutter-xs">
            <label htmlFor="pnl-period" className="font-label text-label-md">Period</label>
            <select id="pnl-period" value={period?.start ?? ""} disabled={!period} onChange={(e) => setChosen(e.target.value)} className={inputClass}>
              {!period && <option value="">Every recent period is reported</option>}
              {options.map((p) => <option key={p.start} value={p.start}>{periodLabel(p.start, frequency)} ({plainDate(p.start)} to {plainDate(p.end)})</option>)}
            </select>
          </div>
          <TextField label="Revenue (USD)" inputMode="decimal" value={revenue} onChange={(e) => setRevenue(e.target.value)} error={checked && rev === null ? AMOUNT : undefined} />
          <TextField label="Expenses (USD)" inputMode="decimal" value={expenses} onChange={(e) => setExpenses(e.target.value)} error={checked && exp === null ? AMOUNT : undefined} />
        </div>
        <p role="status" className="text-body-md tabular-nums">{net === null ? "Net result: enter revenue and expenses." : net < 0 ? `Net result: a loss of ${dollarsExact(-net)}` : `Net result: a profit of ${dollarsExact(net)}`}</p>
        <TextField label="Net result in your own books (optional)" inputMode="decimal" value={ownNet} onChange={(e) => setOwnNet(e.target.value)} hint="Use a minus sign for a loss. If it differs from ours, the payments wait until CrowdRaise has checked the report." error={checked && ownWrong ? AMOUNT : undefined} />
        <div className="flex flex-col gap-gutter-xs">
          <label htmlFor="pnl-notes" className="font-label text-label-md">Notes (optional)</label>
          <textarea id="pnl-notes" rows={3} maxLength={NOTES_MAX} value={notes} onChange={(e) => setNotes(e.target.value)} aria-describedby="pnl-notes-hint" className="rounded border border-outline-variant bg-surface p-gutter-sm text-body-sm" />
          <p id="pnl-notes-hint" className="text-body-sm text-on-surface-muted">Explain a large change from the last period here. Your investors can read this.</p>
        </div>
        <div className="flex flex-col gap-gutter-xs">
          <label htmlFor="pnl-file" className="font-label text-label-md">Supporting file (optional). PDF, PNG, JPG, Excel or CSV, up to 10 MB</label>
          <input id="pnl-file" type="file" accept={ACCEPT} className="text-body-sm" onChange={(e) => { choose(e.target.files?.[0]); e.target.value = ""; }} />
          {file && (
            <p className="flex flex-wrap items-center gap-gutter-sm text-body-sm">
              <span className="break-all">{file.name}</span>
              <span role="status" className={file.error ? "text-error" : "text-on-surface-muted"}>{file.error ?? (file.id ? "Ready" : "Uploading and scanning...")}</span>
              <button type="button" aria-label={`Remove ${file.name}`} className="font-label text-primary hover:underline" onClick={() => setFile(null)}>Remove</button>
            </p>
          )}
        </div>
        {send.isError && <Alert>{distributionMessage(send.error)}</Alert>}
        {send.isSuccess && !checked && <Alert tone="success">The report was sent.</Alert>}
        <Button type="submit" className="w-auto self-start" disabled={!period || uploading || Boolean(file?.error)} loading={send.isPending} loadingLabel="Sending...">Send report</Button>
      </form>
    </Panel>
  );
}
