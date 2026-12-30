import type { ReactNode } from "react";
import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { distributionMessage } from "../errors";
import { Panel } from "./Bits";

export const AMOUNT_ERROR = "Enter an amount such as 500,000.";
export const NUMBER_ERROR = "Enter a number such as 12.5.";

/** The inputs on the left and, once worked out, every step of the result on the right. */
export function CalculatorFrame({ onSubmit, pending, error, result, children }: { onSubmit: () => void; pending: boolean; error: unknown; result: ReactNode; children: ReactNode }) {
  return (
    <div className="grid grid-cols-1 items-start gap-gutter-lg lg:grid-cols-2">
      <Panel title="Your numbers">
        <form noValidate className="flex flex-col gap-gutter-md" onSubmit={(e) => { e.preventDefault(); onSubmit(); }}>
          {children}
          {error != null && <Alert>{distributionMessage(error)}</Alert>}
          <Button type="submit" className="w-auto self-start" loading={pending} loadingLabel="Working it out...">Calculate</Button>
        </form>
      </Panel>
      <div aria-live="polite">{result ?? <Panel title="Result"><p className="text-body-sm text-on-surface-muted">Enter your numbers and choose Calculate.</p></Panel>}</div>
    </div>
  );
}

export function Steps({ rows, title = "Result" }: { title?: string; rows: (readonly [label: string, value: string, strong?: boolean] | null)[] }) {
  return (
    <Panel title={title}>
      <dl className="divide-y divide-outline-variant text-body-md tabular-nums">
        {rows.map((r) => r && <div key={r[0]} className="flex justify-between gap-gutter-md py-1.5"><dt className="text-on-surface-muted">{r[0]}</dt><dd className={`break-all text-right ${r[2] ? "font-label" : ""}`}>{r[1]}</dd></div>)}
      </dl>
    </Panel>
  );
}

export type Line = { key: number; name: string; value: string };

/** Rows of a name and a number that can be added and removed. */
export function Lines({ legend, nameLabel, valueLabel, lines, onChange, showErrors, isValid }: { legend: string; nameLabel: string; valueLabel: string; lines: Line[]; onChange: (lines: Line[]) => void; showErrors: boolean; isValid: (value: string) => boolean }) {
  const set = (key: number, patch: Partial<Line>) => onChange(lines.map((l) => (l.key === key ? { ...l, ...patch } : l)));
  const input = "min-h-[44px] w-full rounded border border-outline-variant bg-surface-card px-gutter-sm text-body-md";
  return (
    <fieldset className="flex flex-col gap-gutter-sm">
      <legend className="mb-1 font-label text-label-md">{legend}</legend>
      {lines.map((l, i) => {
        const bad = showErrors && (!l.name.trim() || !isValid(l.value));
        return (
          <div key={l.key}>
            <div className="flex items-center gap-gutter-sm">
              <input aria-label={`${nameLabel} ${i + 1}`} placeholder={nameLabel} maxLength={200} value={l.name} onChange={(e) => set(l.key, { name: e.target.value })} className={input} />
              <input aria-label={`${valueLabel} ${i + 1}`} placeholder={valueLabel} inputMode="decimal" value={l.value} onChange={(e) => set(l.key, { value: e.target.value })} className={input} />
              <button type="button" aria-label={`Remove row ${i + 1}`} disabled={lines.length === 1} onClick={() => onChange(lines.filter((x) => x.key !== l.key))} className="font-label text-label-md text-primary hover:underline disabled:opacity-40">Remove</button>
            </div>
            {bad && <p role="alert" className="text-body-sm text-error">Enter a name and a number.</p>}
          </div>
        );
      })}
      <button type="button" onClick={() => onChange([...lines, { key: Math.max(...lines.map((l) => l.key)) + 1, name: "", value: "" }])} className="self-start font-label text-label-md text-primary hover:underline">Add a row</button>
    </fieldset>
  );
}
