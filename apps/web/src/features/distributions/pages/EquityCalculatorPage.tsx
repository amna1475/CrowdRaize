import { useSearchParams } from "react-router";
import { PricedRoundForm, ProfitSplitForm } from "../components/MoneyCalculators";
import { CapTableForm, SafeForm } from "../components/ShareCalculators";
import type { Mode } from "../types";

const MODES: { mode: Mode; label: string; text: string; Form: () => React.ReactNode }[] = [
  { mode: "priced_round", label: "New investment", text: "What part of the company an investment buys.", Form: PricedRoundForm },
  { mode: "safe_conversion", label: "SAFE conversion", text: "How many shares a SAFE turns into at the next round.", Form: SafeForm },
  { mode: "cap_table", label: "Ownership table", text: "Who owns what, before and after new shares.", Form: CapTableForm },
  { mode: "distribution", label: "Profit sharing", text: "How a profit is split between investors.", Form: ProfitSplitForm },
];

/** Works things out only; nothing is stored. The mode is in the address, so a calculator can be linked. */
export function EquityCalculatorPage() {
  const [params, setParams] = useSearchParams();
  const active = MODES.find((m) => m.mode === params.get("mode")) ?? MODES[0]!;
  return (
    <div className="flex flex-col gap-gutter-lg">
      <div>
        <h1 className="font-headline text-headline-md">Equity calculator</h1>
        <p className="text-body-md text-on-surface-muted">Try numbers before you agree on them. Nothing here is saved or sent to anyone.</p>
      </div>
      <nav aria-label="Calculators" className="flex w-fit flex-wrap gap-1 rounded bg-surface-muted p-1">
        {MODES.map((m) => (
          <button key={m.mode} type="button" aria-current={m === active ? "page" : undefined} onClick={() => setParams({ mode: m.mode }, { replace: true })} className={`rounded px-3 py-1.5 font-label text-label-md ${m === active ? "bg-surface-card text-on-surface shadow-card" : "text-on-surface-muted hover:text-on-surface"}`}>
            {m.label}
          </button>
        ))}
      </nav>
      <p className="text-body-md">{active.text}</p>
      <active.Form key={active.mode} />
      <p className="text-body-sm text-on-surface-muted">For information only. It is not financial, tax or legal advice.</p>
    </div>
  );
}
