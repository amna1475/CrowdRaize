import type { Allocation, CapTable, Distribution, PnLBody, PnLReport, PricedRound, ProfitSplit, ReconciliationRun, SafeConversion } from "@/features/distributions/types";
import { endedPeriods } from "@/features/distributions/periods";
import { CID2, NAMES, day, page, type MockRole } from "./fixtures";

/** Demo data for DIST-F08: profit reports, distributions, the equity calculator and reconciliation. */
export interface MockDistState {
  reports: PnLReport[];
  distributions: Distribution[];
  runs: ReconciliationRun[];
}
type Answer = { status: number; body: unknown };
const ok = (body: unknown, status = 200): Answer => ({ status, body });
const err = (status: number, code: string, message: string, fields?: Record<string, string[]>): Answer => ({ status, body: { error: { code, message, details: fields ? { fields } : {}, request_id: "mock" } } });

const makeReport = (id: string, startupId: string, period: { start: string; end: string }, revenue: number, expenses: number, over: Partial<PnLReport> = {}): PnLReport => ({
  id, startup_id: startupId, frequency: "quarterly", period_start: period.start, period_end: period.end, currency: "USD", revenue_minor: revenue, expenses_minor: expenses, net_profit_minor: revenue - expenses,
  status: "accepted", notes: "", attachment: null, submitted_at: day(-3), reported_net_minor: null, flags: [], review_reason: "", ...over,
});
const row = (id: string, name: string, share: string, amount: number, over: Partial<Allocation> = {}): Allocation => ({
  id, contract_id: CID2, investor_id: name === NAMES.investor ? "mock-investor" : `mock-${id}`, investor_name: name, instrument: "equity", share_pct: share, ratio_pct: "50.00", amount_minor: amount, status: "pending", waiting_reason: "", sent_at: null, can_challenge: true, holds: [], ...over,
});
/** Two investors with 8 % and 4 % of the company, who share half of the profit. */
function makeDistribution(id: string, r: PnLReport, over: Partial<Distribution> = {}, each: Partial<Allocation> = {}): Distribution {
  const base = Math.max(0, r.net_profit_minor);
  const allocations = [row(`${id}-1`, NAMES.investor, "8.00", Math.round(base * 0.04), each), row(`${id}-2`, "Priya Shah", "4.00", Math.round(base * 0.02), each)];
  return {
    id, startup_id: r.startup_id, startup_name: "Helios Robotics", pnl_report_id: r.id, frequency: r.frequency, period_start: r.period_start, period_end: r.period_end, currency: "USD", status: "computed", created_at: day(-3), completed_at: null, viewer_role: "founder",
    distributable_minor: allocations.reduce((n, a) => n + a.amount_minor, 0), my_amount_minor: null, challenge_ends_at: day(11), approved_at: null, funded_at: null, payment: null,
    workings: { revenue_minor: r.revenue_minor, net_profit_minor: r.net_profit_minor, carry_before_minor: 0, carry_after_minor: 0, profit_after_losses_minor: base }, allocations, refunds: [], ...over,
  };
}

export function makeDistState(): MockDistState {
  const [last, before] = endedPeriods("quarterly", 2);
  const reports = [makeReport("pnl-2", "s2", last!, 42_000_000, 27_000_000, { notes: "Two new warehouse customers started." }), makeReport("pnl-1", "s2", before!, 30_000_000, 20_000_000, { submitted_at: day(-90) })];
  return {
    reports,
    distributions: [
      makeDistribution("dist-2", reports[0]!),
      makeDistribution("dist-1", reports[1]!, { status: "completed", created_at: day(-90), completed_at: day(-80), approved_at: day(-88), funded_at: day(-81), challenge_ends_at: day(-76) }, { status: "sent", sent_at: day(-80), can_challenge: false }),
    ],
    runs: [
      { id: "run-2", run_date: day(0).slice(0, 10), trigger: "beat", status: "ok", checked: 4, skipped: 1, mismatches: [], finished_at: day(0) },
      { id: "run-1", run_date: day(-1).slice(0, 10), trigger: "beat", status: "mismatches", checked: 4, skipped: 0, mismatches: [{ account: "platform:USD", ledger_minor: 1_250_000, provider_minor: 1_250_100 }], finished_at: day(-1) },
    ],
  };
}

/** What each reader sees, like distributions/api/rows.py. */
function view(d: Distribution, role: MockRole): Distribution {
  if (role !== "investor") return { ...d, viewer_role: role === "admin" ? "admin" : "founder", allocations: d.allocations.map((a) => ({ ...a, can_challenge: false })) };
  const allocations = d.allocations.filter((a) => a.investor_id === "mock-investor");
  return { ...d, viewer_role: "investor", distributable_minor: null, my_amount_minor: allocations.reduce((n, a) => n + a.amount_minor, 0), payment: null, workings: null, refunds: [], allocations };
}

const num = (v: unknown) => (v === null || v === undefined || v === "" ? null : Number(v));
/** Plain JavaScript numbers are enough for the demo; the real API calculates with exact decimals. */
function calculate(mode: string, b: Record<string, unknown>): Answer {
  if (mode === "priced_round") {
    const [pre, amount, shares] = [num(b.pre_money_valuation)!, num(b.investment_amount)!, num(b.shares_outstanding)];
    const pct = (amount / (pre + amount)) * 100;
    const price = shares ? pre / shares : null;
    return ok({ pre_money_minor: pre, investment_minor: amount, post_money_minor: pre + amount, investor_pct: pct.toFixed(6), existing_pct: (100 - pct).toFixed(6), shares_outstanding: shares ? String(shares) : null, price_per_share_minor: price ? price.toFixed(10) : null, new_shares: price ? String(+(amount / price).toFixed(4)) : null, shares_after: price ? String(+(shares! + amount / price).toFixed(4)) : null } satisfies PricedRound);
  }
  if (mode === "safe_conversion") {
    const [amount, cap, discount, pre, price, shares] = [num(b.investment_amount)!, num(b.valuation_cap), num(b.discount_pct), num(b.next_round_pre_money)!, num(b.next_round_price)!, num(b.pre_money_shares)];
    if (shares && Math.abs(price - pre / shares) > price * 0.0001) return err(400, "validation_error", "Some fields are invalid.", { next_round_price: ["This price does not match the company value divided by the shares."] });
    const capPrice = cap && shares ? cap / shares : null;
    const lower = discount ? price * (1 - discount / 100) : null;
    const used = Math.min(price, capPrice ?? price, lower ?? price);
    const got = amount / used;
    return ok({
      investment_minor: amount, valuation_cap_minor: cap, discount_pct: discount ? discount.toFixed(6) : null, next_round_pre_money_minor: pre, next_round_price_minor: price.toFixed(10), pre_money_shares: shares ? String(shares) : null, cap_price_minor: capPrice?.toFixed(10) ?? null, discounted_price_minor: lower?.toFixed(10) ?? null,
      conversion_price_minor: used.toFixed(10), rule: used === capPrice ? "cap" : used === lower ? "discount" : "round_price", shares: String(+got.toFixed(4)), value_at_round_price_minor: (got * price).toFixed(10), ownership_pct: shares ? ((got / (shares + got)) * 100).toFixed(6) : null,
    } satisfies SafeConversion);
  }
  if (mode === "cap_table") {
    const holders = b.holders as { name: string; shares: string }[];
    const issue = b.new_issuance as { name: string; shares: string } | null;
    const before = holders.reduce((n, h) => n + Number(h.shares), 0);
    const after = before + Number(issue?.shares ?? 0);
    const known = holders.some((h) => h.name === issue?.name);
    const rows = [...holders.map((h) => ({ name: h.name, was: Number(h.shares), is: Number(h.shares) + (h.name === issue?.name ? Number(issue.shares) : 0) })), ...(issue && !known ? [{ name: issue.name, was: 0, is: Number(issue.shares) }] : [])];
    return ok({ total_before: String(before), total_after: String(after), rows: rows.map((r) => ({ name: r.name, shares_before: String(r.was), pct_before: ((r.was / before) * 100).toFixed(6), shares_after: String(r.is), pct_after: ((r.is / after) * 100).toFixed(6) })) } satisfies CapTable);
  }
  if (mode === "distribution") {
    const [net, carry, ratio] = [num(b.net_profit)!, num(b.carry_forward) ?? 0, num(b.ratio_pct)!];
    const profit = Math.max(0, net - carry);
    const shared = (profit * ratio) / 100;
    const allocations = (b.holders as { id: string; pct: string }[]).map((h) => ({ id: h.id, pct: Number(h.pct).toFixed(6), exact_amount: ((shared * Number(h.pct)) / 100).toFixed(10), amount_minor: Math.round((shared * Number(h.pct)) / 100) }));
    return ok({ net_profit_minor: net, carry_forward_minor: carry, profit_after_losses_minor: profit, ratio_pct: ratio.toFixed(6), distributable_exact: shared.toFixed(10), total_minor: allocations.reduce((n, a) => n + a.amount_minor, 0), carry_forward_after_minor: Math.max(0, carry - net), allocations } satisfies ProfitSplit);
  }
  return err(404, "not_found", "Not found.");
}

/** Answers the DIST routes; null for every other path. */
export function handleDistributions(state: MockDistState, role: MockRole, method: string, seg: string[], body: Record<string, unknown>): Answer | null {
  const get = method === "GET";
  if (seg[0] === "startups" && seg[2] === "pnl") {
    const id = seg[1]!;
    if (get) return ok(page(state.reports.filter((r) => r.startup_id === id)));
    if (id !== "s2") return err(409, "no_distribution_contract", "No active contract of this startup asks for a report of this length.");
    const b = body as PnLBody;
    if (state.reports.some((r) => r.period_start === b.period_start && r.period_end === b.period_end)) return err(409, "pnl_period_exists", "There is already a report for this period.");
    const months = (Number(b.period_end.slice(5, 7)) - Number(b.period_start.slice(5, 7)) + 1) as 1 | 3 | 12;
    if (months !== 3) return err(409, "no_distribution_contract", "No active contract of this startup asks for a report of this length.");
    const net = b.revenue_minor - b.expenses_minor;
    const flags = b.reported_net_minor !== null && b.reported_net_minor !== net ? [{ code: "net_mismatch", detail: "The net result you entered is not revenue minus expenses." }] : [];
    const r = makeReport(`pnl-${state.reports.length + 1}`, id, { start: b.period_start, end: b.period_end }, b.revenue_minor, b.expenses_minor, { notes: b.notes, flags, reported_net_minor: b.reported_net_minor, submitted_at: day(0), attachment: b.attachment_id ? { id: b.attachment_id, filename: "attachment" } : null });
    state.reports.unshift(r);
    const held: Partial<Allocation> = flags.length ? { status: "held", can_challenge: false, holds: [{ id: `hold-${r.id}`, source: "pnl_flag", reason: flags[0]!.detail, created_at: day(0) }] } : {};
    if (net > 0) state.distributions.unshift(makeDistribution(`dist-${state.reports.length}`, r, { created_at: day(0), challenge_ends_at: day(14) }, held));
    return ok(r, 201);
  }
  if (method === "POST" && seg[0] === "ledger" && seg[1] === "equity") return calculate(seg[2] ?? "", body);
  if (get && seg[0] === "admin" && seg[1] === "reconciliation") return ok(page(state.runs));
  if (seg[0] !== "distributions") return null;
  if (seg.length === 1) return ok(page(state.distributions.map((d) => view(d, role))));
  const d = state.distributions.find((x) => x.id === seg[1]);
  if (!d) return err(404, "not_found", "Not found.");
  if (get) {
    // The demo's bank answers as soon as the page asks again after approving.
    const seen = view(d, role);
    if (d.status === "funding") {
      d.status = "completed";
      Object.assign(d, { funded_at: day(0), completed_at: day(0) });
      d.allocations = d.allocations.map((a) => (a.status === "pending" ? { ...a, status: "sent", sent_at: day(0), can_challenge: false } : a));
    }
    return ok(seen);
  }
  if (seg[2] === "approve") {
    if (d.status !== "computed") return err(409, "invalid_status_transition", "This distribution was already approved.");
    const total = d.distributable_minor ?? 0;
    Object.assign(d, { status: "funding", approved_at: day(0), payment: { processing_cost_minor: 500, total_due_minor: total + 500, url: `/distributions/${d.id}?mock_checkout=1`, expires_at: new Date(Date.now() + 7 * 86_400_000).toISOString(), processing: false, failure: "" } });
    return ok(view(d, role));
  }
  if (seg[2] === "funding-link") return ok(view(d, role));
  const a = d.allocations.find((x) => x.id === seg[3]);
  if (seg[4] !== "challenge" || !a) return err(404, "not_found", "Not found.");
  if (a.status !== "pending") return err(409, "already_challenged", "This payment is already under review.");
  Object.assign(a, { status: "held", can_challenge: false, holds: [{ id: `hold-${a.id}`, source: "investor_challenge", reason: String(body.reason), created_at: day(0) }] });
  return ok(view(d, role));
}
