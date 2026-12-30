/** Shapes of distributions/api/serializers.py. Money is in cents; percentages, prices and share counts are text. */
export type Frequency = "monthly" | "quarterly" | "annually";
export type ReportStatus = "submitted" | "accepted" | "rejected";
export type PnLReport = {
  id: string;
  startup_id: string;
  frequency: Frequency;
  period_start: string;
  period_end: string;
  currency: string;
  revenue_minor: number;
  expenses_minor: number;
  net_profit_minor: number;
  status: ReportStatus;
  notes: string;
  attachment: { id: string; filename: string } | null;
  submitted_at: string;
  reported_net_minor: number | null;
  flags: { code: string; detail: string }[];
  review_reason: string;
};
export type PnLBody = { period_start: string; period_end: string; currency: "USD"; revenue_minor: number; expenses_minor: number; reported_net_minor: number | null; attachment_id: string | null; notes: string };

export type DistributionStatus = "computed" | "approved" | "funding" | "executing" | "completed" | "partially_failed" | "cancelled";
export type AllocationStatus = "pending" | "held" | "sent" | "failed" | "cancelled";
/** `source` is null and `reason` empty when the reader may only know that the payment is under review. */
export type Hold = { id: string; source: "pnl_flag" | "investor_challenge" | "dispute" | "admin" | null; reason: string; created_at: string };
export type Allocation = {
  id: string;
  contract_id: string;
  investor_id: string;
  investor_name: string;
  instrument: string;
  share_pct: string;
  /** Equity only: the part of the profit that is paid out. */
  ratio_pct: string | null;
  amount_minor: number;
  status: AllocationStatus;
  waiting_reason: string;
  sent_at: string | null;
  can_challenge: boolean;
  holds: Hold[];
};
/** An investor gets `my_amount_minor`; the founder and administrators get `distributable_minor`. */
export type DistributionRow = {
  id: string;
  startup_id: string;
  startup_name: string;
  pnl_report_id: string;
  frequency: Frequency;
  period_start: string;
  period_end: string;
  currency: string;
  status: DistributionStatus;
  created_at: string;
  completed_at: string | null;
  viewer_role: "founder" | "investor" | "admin";
  distributable_minor: number | null;
  my_amount_minor: number | null;
};
export type Workings = { revenue_minor: number; net_profit_minor: number; carry_before_minor: number; carry_after_minor: number; profit_after_losses_minor: number };
export type Distribution = DistributionRow & {
  challenge_ends_at: string;
  approved_at: string | null;
  funded_at: string | null;
  payment: { processing_cost_minor: number; total_due_minor: number; url: string; expires_at: string | null; processing: boolean; failure: string } | null;
  workings: Workings | null;
  allocations: Allocation[];
  refunds: { id: string; amount_minor: number; status: string; created_at: string }[];
};

export type ReconciliationRun = {
  id: string;
  run_date: string;
  trigger: "beat" | "command";
  status: "ok" | "mismatches";
  checked: number;
  skipped: number;
  mismatches: { account: string; ledger_minor?: number; provider_minor?: number; error?: string }[];
  finished_at: string;
};

export type Mode = "priced_round" | "safe_conversion" | "cap_table" | "distribution";
export type PricedRound = { pre_money_minor: number; investment_minor: number; post_money_minor: number; investor_pct: string; existing_pct: string; shares_outstanding: string | null; price_per_share_minor: string | null; new_shares: string | null; shares_after: string | null };
export type SafeConversion = {
  investment_minor: number;
  valuation_cap_minor: number | null;
  discount_pct: string | null;
  next_round_pre_money_minor: number;
  next_round_price_minor: string;
  pre_money_shares: string | null;
  cap_price_minor: string | null;
  discounted_price_minor: string | null;
  conversion_price_minor: string;
  rule: "cap" | "discount" | "round_price";
  shares: string;
  value_at_round_price_minor: string;
  ownership_pct: string | null;
};
export type CapTable = { total_before: string; total_after: string; rows: { name: string; shares_before: string; pct_before: string; shares_after: string; pct_after: string }[] };
export type ProfitSplit = {
  net_profit_minor: number;
  carry_forward_minor: number;
  profit_after_losses_minor: number;
  ratio_pct: string;
  distributable_exact: string;
  total_minor: number;
  carry_forward_after_minor: number;
  allocations: { id: string; pct: string; exact_amount: string; amount_minor: number }[];
};
