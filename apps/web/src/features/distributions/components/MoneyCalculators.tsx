import { useState } from "react";
import { TextField } from "@/components/ui/TextField";
import { dollarsExact } from "@/features/dashboards/format";
import { useCalculate } from "../hooks";
import { decimalText, exactDollars, pctText, sharesText, toCents } from "../numbers";
import type { PricedRound, ProfitSplit } from "../types";
import { AMOUNT_ERROR, CalculatorFrame, type Line, Lines, NUMBER_ERROR, Steps } from "./CalculatorFrame";

const isPct = (text: string) => {
  const t = decimalText(text);
  return t !== null && Number(t) <= 100;
};

export function PricedRoundForm() {
  const [pre, setPre] = useState("");
  const [amount, setAmount] = useState("");
  const [shares, setShares] = useState("");
  const [checked, setChecked] = useState(false);
  const calc = useCalculate<PricedRound>("priced_round");
  const [p, a, s] = [toCents(pre), toCents(amount), shares.trim() ? decimalText(shares) : ""];
  const run = () => {
    setChecked(true);
    if (p && a && s !== null) calc.mutate({ pre_money_valuation: p, investment_amount: a, shares_outstanding: s || null });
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
              ["Company value before", dollarsExact(r.pre_money_minor)],
              ["Investment", dollarsExact(r.investment_minor)],
              ["Company value after", dollarsExact(r.post_money_minor)],
              ["The investor owns", pctText(r.investor_pct), true],
              ["Everyone else owns", pctText(r.existing_pct)],
              r.shares_outstanding ? ["Shares before", sharesText(r.shares_outstanding)] : null,
              r.price_per_share_minor ? ["Price per share", exactDollars(r.price_per_share_minor)] : null,
              r.new_shares ? ["New shares", sharesText(r.new_shares)] : null,
              r.shares_after ? ["Shares after", sharesText(r.shares_after)] : null,
            ]}
          />
        )
      }
    >
      <TextField label="Company value before the investment (USD)" inputMode="decimal" value={pre} onChange={(e) => setPre(e.target.value)} hint="Also called pre-money valuation." error={checked && !p ? AMOUNT_ERROR : undefined} />
      <TextField label="Investment (USD)" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} error={checked && !a ? AMOUNT_ERROR : undefined} />
      <TextField label="Shares before the investment (optional)" inputMode="decimal" value={shares} onChange={(e) => setShares(e.target.value)} hint="Adds the price per share and the number of new shares." error={checked && s === null ? NUMBER_ERROR : undefined} />
    </CalculatorFrame>
  );
}

export function ProfitSplitForm() {
  const [net, setNet] = useState("");
  const [carry, setCarry] = useState("");
  const [ratio, setRatio] = useState("");
  const [lines, setLines] = useState<Line[]>([{ key: 1, name: "", value: "" }]);
  const [checked, setChecked] = useState(false);
  const calc = useCalculate<ProfitSplit>("distribution");
  const n = toCents(net, { negative: true });
  const c = carry.trim() ? toCents(carry) : 0;
  const run = () => {
    setChecked(true);
    if (n === null || c === null || !isPct(ratio) || lines.some((l) => !l.name.trim() || !isPct(l.value))) return;
    calc.mutate({ net_profit: n, carry_forward: c, ratio_pct: decimalText(ratio), holders: lines.map((l) => ({ id: l.name.trim(), pct: decimalText(l.value) })) });
  };
  const r = calc.data;
  return (
    <CalculatorFrame
      onSubmit={run}
      pending={calc.isPending}
      error={calc.error}
      result={
        r && (
          <div className="flex flex-col gap-gutter-md">
            <Steps
              rows={[
                [r.net_profit_minor < 0 ? "Net loss" : "Net profit", dollarsExact(Math.abs(r.net_profit_minor))],
                ["Earlier losses", dollarsExact(r.carry_forward_minor)],
                ["Profit after losses", dollarsExact(r.profit_after_losses_minor)],
                ["Part of the profit that is shared", pctText(r.ratio_pct)],
                ["Profit to share", exactDollars(r.distributable_exact)],
                ["Paid to these investors", dollarsExact(r.total_minor), true],
                ["Losses left for the next period", dollarsExact(r.carry_forward_after_minor)],
              ]}
            />
            <Steps title="Each investor" rows={r.allocations.flatMap((a) => [[`${a.id} (${pctText(a.pct)})`, dollarsExact(a.amount_minor), true] as const, [`${a.id}, before rounding`, exactDollars(a.exact_amount)] as const])} />
          </div>
        )
      }
    >
      <TextField label="Net profit (USD)" inputMode="decimal" value={net} onChange={(e) => setNet(e.target.value)} hint="Use a minus sign for a loss." error={checked && n === null ? AMOUNT_ERROR : undefined} />
      <TextField label="Earlier losses not yet recovered (optional, USD)" inputMode="decimal" value={carry} onChange={(e) => setCarry(e.target.value)} error={checked && c === null ? AMOUNT_ERROR : undefined} />
      <TextField label="Part of the profit that is shared (%)" inputMode="decimal" value={ratio} onChange={(e) => setRatio(e.target.value)} error={checked && !isPct(ratio) ? "Enter a percentage from 0 to 100." : undefined} />
      <Lines legend="Investors and their equity" nameLabel="Investor" valueLabel="Equity %" lines={lines} onChange={setLines} showErrors={checked} isValid={isPct} />
    </CalculatorFrame>
  );
}
