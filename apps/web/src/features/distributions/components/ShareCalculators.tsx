import { useState } from "react";
import { TextField } from "@/components/ui/TextField";
import { dollarsExact } from "@/features/dashboards/format";
import { useCalculate } from "../hooks";
import { decimalText, exactDollars, pctText, priceToCents, sharesText, toCents } from "../numbers";
import type { CapTable, SafeConversion } from "../types";
import { Panel } from "./Bits";
import { AMOUNT_ERROR, CalculatorFrame, type Line, Lines, NUMBER_ERROR, Steps } from "./CalculatorFrame";

const RULE: Record<SafeConversion["rule"], string> = { cap: "The valuation cap gives the lowest price", discount: "The discount gives the lowest price", round_price: "The price of the round" };
const EMPTY = { investment: "", cap: "", discount: "", preMoney: "", price: "", shares: "" };

export function SafeForm() {
  const [v, setV] = useState(EMPTY);
  const [checked, setChecked] = useState(false);
  const calc = useCalculate<SafeConversion>("safe_conversion");
  const field = (key: keyof typeof EMPTY) => ({ inputMode: "decimal" as const, value: v[key], onChange: (e: React.ChangeEvent<HTMLInputElement>) => setV({ ...v, [key]: e.target.value }) });
  const optional = <T,>(text: string, parse: (t: string) => T | null) => (text.trim() ? parse(text) : undefined);
  const investment = toCents(v.investment);
  const cap = optional(v.cap, toCents);
  const discount = optional(v.discount, decimalText);
  const preMoney = toCents(v.preMoney);
  const price = priceToCents(v.price);
  const shares = optional(v.shares, decimalText);
  const needsShares = cap !== undefined && shares === undefined;
  const run = () => {
    setChecked(true);
    if (!investment || cap === null || discount === null || !preMoney || price === null || shares === null || needsShares) return;
    calc.mutate({ investment_amount: investment, valuation_cap: cap ?? null, discount_pct: discount ?? null, next_round_pre_money: preMoney, next_round_price: price, pre_money_shares: shares ?? null });
  };
  const r = calc.data;
  return (
    <CalculatorFrame
      onSubmit={run}
      pending={calc.isPending}
      error={calc.error}
      result={
        r && (
          <Steps
            rows={[
              ["Invested through the SAFE", dollarsExact(r.investment_minor)],
              ["Company value before the round", dollarsExact(r.next_round_pre_money_minor)],
              ["Share price of the round", exactDollars(r.next_round_price_minor)],
              r.pre_money_shares ? ["Shares before the round", sharesText(r.pre_money_shares)] : null,
              r.valuation_cap_minor !== null ? ["Valuation cap", dollarsExact(r.valuation_cap_minor)] : null,
              r.cap_price_minor ? ["Price with the cap", exactDollars(r.cap_price_minor)] : null,
              r.discount_pct ? ["Discount", pctText(r.discount_pct)] : null,
              r.discounted_price_minor ? ["Price with the discount", exactDollars(r.discounted_price_minor)] : null,
              ["Used price", RULE[r.rule]],
              ["Conversion price", exactDollars(r.conversion_price_minor)],
              ["Shares received", sharesText(r.shares), true],
              ["Worth at the round's price", exactDollars(r.value_at_round_price_minor, 2)],
              r.ownership_pct ? ["Part of the company", pctText(r.ownership_pct), true] : null,
            ]}
          />
        )
      }
    >
      <TextField label="Invested through the SAFE (USD)" {...field("investment")} error={checked && !investment ? AMOUNT_ERROR : undefined} />
      <TextField label="Valuation cap (optional, USD)" {...field("cap")} error={checked && cap === null ? AMOUNT_ERROR : undefined} />
      <TextField label="Discount (optional, %)" {...field("discount")} error={checked && discount === null ? NUMBER_ERROR : undefined} />
      <TextField label="Company value before the next round (USD)" {...field("preMoney")} error={checked && !preMoney ? AMOUNT_ERROR : undefined} />
      <TextField label="Share price of the next round (USD)" {...field("price")} error={checked && price === null ? NUMBER_ERROR : undefined} />
      <TextField label="Shares before the next round" {...field("shares")} hint="Needed when there is a valuation cap." error={checked && (shares === null || needsShares) ? "Enter the number of shares." : undefined} />
    </CalculatorFrame>
  );
}

const isShares = (text: string) => decimalText(text) !== null;

export function CapTableForm() {
  const [lines, setLines] = useState<Line[]>([{ key: 1, name: "", value: "" }]);
  const [issue, setIssue] = useState({ name: "", shares: "" });
  const [checked, setChecked] = useState(false);
  const calc = useCalculate<CapTable>("cap_table");
  const issuing = issue.name.trim() !== "" || issue.shares.trim() !== "";
  const run = () => {
    setChecked(true);
    if (lines.some((l) => !l.name.trim() || !isShares(l.value)) || (issuing && (!issue.name.trim() || !isShares(issue.shares)))) return;
    calc.mutate({ holders: lines.map((l) => ({ name: l.name.trim(), shares: decimalText(l.value) })), new_issuance: issuing ? { name: issue.name.trim(), shares: decimalText(issue.shares) } : null });
  };
  const r = calc.data;
  return (
    <CalculatorFrame
      onSubmit={run}
      pending={calc.isPending}
      error={calc.error}
      result={
        r && (
          <Panel title="Result">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-body-sm tabular-nums">
                <thead><tr className="border-b border-outline-variant text-on-surface-muted">{["Owner", "Shares before", "Part before", "Shares after", "Part after"].map((h) => <th key={h} scope="col" className="py-1 pr-gutter-sm font-label">{h}</th>)}</tr></thead>
                <tbody>{r.rows.map((row, i) => <tr key={i} className="border-b border-outline-variant"><td className="py-1 pr-gutter-sm">{row.name}</td><td>{sharesText(row.shares_before)}</td><td>{pctText(row.pct_before)}</td><td>{sharesText(row.shares_after)}</td><td className="font-label">{pctText(row.pct_after)}</td></tr>)}</tbody>
                <tfoot><tr className="font-label"><td className="py-1">Total</td><td>{sharesText(r.total_before)}</td><td /><td>{sharesText(r.total_after)}</td><td /></tr></tfoot>
              </table>
            </div>
          </Panel>
        )
      }
    >
      <Lines legend="Owners today" nameLabel="Owner" valueLabel="Shares" lines={lines} onChange={setLines} showErrors={checked} isValid={isShares} />
      <TextField label="New shares go to (optional)" maxLength={200} value={issue.name} onChange={(e) => setIssue({ ...issue, name: e.target.value })} error={checked && issuing && !issue.name.trim() ? "Enter a name." : undefined} />
      <TextField label="Number of new shares (optional)" inputMode="decimal" value={issue.shares} onChange={(e) => setIssue({ ...issue, shares: e.target.value })} error={checked && issuing && !isShares(issue.shares) ? NUMBER_ERROR : undefined} />
    </CalculatorFrame>
  );
}
