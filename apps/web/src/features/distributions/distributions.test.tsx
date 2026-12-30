import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { err, me, mockApi, renderApp, resetApp, tokens } from "@/test/utils";
import type { Handler } from "@/test/utils";
import type { Role } from "@/stores/auth";
import { decimalText, exactDollars, pctText, priceToCents, sharesText, toCents } from "./numbers";
import { endedPeriods, periodLabel } from "./periods";

class QuietSocket {
  static OPEN = 1;
  readyState = 1;
  onopen = null;
  onmessage = null;
  onclose = null;
  send() {}
  close() {}
}
beforeEach(() => {
  vi.unstubAllGlobals();
  vi.stubGlobal("WebSocket", QuietSocket);
  resetApp();
});

const USER: Record<string, string> = { founder: "u1", investor: "u2", admin: "a1" };
const signedIn = (role: Role, permissions = ["monitoring"]) => ({ "POST /auth/token/refresh": { body: tokens(me({ role, id: USER[role]!, ...(role === "admin" ? { admin: { is_super_admin: false, permissions, mfa_enrolled: true } } : {}) })) } });
const list = (results: unknown[], next_cursor: string | null = null) => ({ body: { results, next_cursor } });
const [LAST, BEFORE] = endedPeriods("quarterly", 2);

const allocation = (over: Record<string, unknown> = {}) => ({ id: "a1", contract_id: "c1", investor_id: "u2", investor_name: "Marcus Vance", instrument: "equity", share_pct: "10.00", ratio_pct: "50.00", amount_minor: 50000, status: "pending", waiting_reason: "", sent_at: null, can_challenge: false, holds: [], ...over });
const summary = (over: Record<string, unknown> = {}) => ({ id: "d1", startup_id: "s1", startup_name: "LedgerMesh AI", pnl_report_id: "p1", frequency: "quarterly", period_start: "2027-01-01", period_end: "2027-03-31", currency: "USD", status: "computed", created_at: "2027-04-05T09:00:00Z", completed_at: null, viewer_role: "founder", distributable_minor: 75000, my_amount_minor: null, ...over });
const detail = (over: Record<string, unknown> = {}) => ({
  ...summary(), challenge_ends_at: "2027-04-19T09:00:00Z", approved_at: null, funded_at: null, payment: null, refunds: [],
  workings: { formula: "v1", revenue_minor: 3000000, net_profit_minor: 1000000, carry_before_minor: 0, carry_after_minor: 0, profit_after_losses_minor: 1000000 },
  allocations: [allocation(), allocation({ id: "a2", investor_id: "u3", investor_name: "Priya Shah", share_pct: "5.00", amount_minor: 25000 })], ...over,
});
const mine = (a: Record<string, unknown> = {}, over: Record<string, unknown> = {}) => detail({ viewer_role: "investor", distributable_minor: null, my_amount_minor: 50000, workings: null, allocations: [allocation({ can_challenge: true, ...a })], ...over });
const payment = (over: Record<string, unknown> = {}) => ({ processing_cost_minor: 500, total_due_minor: 75500, url: "https://pay.test/1", expires_at: new Date(Date.now() + 864e5).toISOString(), processing: false, failure: "", ...over });
const report = (over: Record<string, unknown> = {}) => ({ id: "p1", startup_id: "s1", frequency: "quarterly", period_start: BEFORE!.start, period_end: BEFORE!.end, currency: "USD", revenue_minor: 3000000, expenses_minor: 2000000, net_profit_minor: 1000000, status: "accepted", notes: "", attachment: null, submitted_at: "2027-04-05T09:00:00Z", reported_net_minor: null, flags: [], review_reason: "", ...over });
const startup = { id: "s1", name: "LedgerMesh AI", status: "published", tagline: "", industry: "fintech", stage: "mvp", progress_pct: 100, next_action: "view_pitch_page" };

describe("numbers and periods", () => {
  it("turns typed text into exact cents", () => {
    expect([toCents("$1,250.5"), toCents("0.07"), toCents("1.005"), toCents(""), toCents("-5"), toCents("-5", { negative: true }), toCents("1e3")]).toEqual([125050, 7, null, null, null, -500, null]);
    expect([priceToCents("0.0425"), priceToCents("1.5"), priceToCents("12"), priceToCents("x")]).toEqual(["4.25", "150", "1200", null]);
    expect([decimalText("1,000.25"), decimalText("-1")]).toEqual(["1000.25", null]);
    expect([pctText("20.000000"), pctText("33.330000"), pctText("100"), sharesText("1234567.5"), exactDollars("4.2500000000")]).toEqual(["20%", "33.33%", "100%", "1,234,567.5", "$0.0425"]);
  });
  it("lists whole periods that have ended, in UTC", () => {
    const now = new Date("2027-02-10T00:00:00Z");
    expect(endedPeriods("quarterly", 2, now)).toEqual([{ start: "2026-10-01", end: "2026-12-31" }, { start: "2026-07-01", end: "2026-09-30" }]);
    expect(endedPeriods("monthly", 2, now)[1]).toEqual({ start: "2026-12-01", end: "2026-12-31" });
    expect(endedPeriods("annually", 1, now)).toEqual([{ start: "2026-01-01", end: "2026-12-31" }]);
    expect([periodLabel("2027-04-01", "quarterly"), periodLabel("2027-03-01", "monthly"), periodLabel("2027-01-01", "annually")]).toEqual(["Q2 2027", "March 2027", "2027"]);
  });
});

describe("profit reports", () => {
  const open = (reports: unknown[], extra: Record<string, Handler> = {}) => {
    const api = mockApi({ ...signedIn("founder"), "GET /startups/s1": { body: startup }, "GET /startups/s1/pnl": list(reports), "GET /distributions": list([summary()]), ...extra });
    renderApp("/startups/s1/pnl");
    return api;
  };

  it("sends the next unreported period in cents with a file and an idempotency key", async () => {
    const api = open([report()], {
      "POST /files/presign": { status: 201, body: { document_id: "f1", upload_url: "https://storage.test/upload", fields: { key: "k" }, expires_at: "x" } },
      "POST /upload": { status: 204 },
      "POST /files/f1/complete": { body: { id: "f1", scan_status: "clean" } },
      "POST /startups/s1/pnl": { status: 201, body: report({ id: "p2" }) },
    });
    const form = within(await screen.findByRole("region", { name: "Send a report" }));
    expect(form.getByLabelText("Period")).toHaveValue(LAST!.start);
    expect(form.queryByRole("option", { name: new RegExp(`^${periodLabel(BEFORE!.start, "quarterly")}`) })).toBeNull();
    await userEvent.click(form.getByRole("button", { name: "Send report" }));
    expect(form.getAllByText("Enter an amount such as 12,500.00.")).toHaveLength(2);
    expect(api.find("POST", "/startups/s1/pnl")).toHaveLength(0);
    fireEvent.change(form.getByLabelText("Revenue (USD)"), { target: { value: "12,500.50" } });
    fireEvent.change(form.getByLabelText("Expenses (USD)"), { target: { value: "15,000" } });
    expect(form.getByText("Net result: a loss of $2,499.50")).toBeInTheDocument();
    fireEvent.change(form.getByLabelText(/own books/), { target: { value: "-2499.50" } });
    await userEvent.upload(form.getByLabelText(/Supporting file/), new File(["x"], "books.pdf", { type: "application/pdf" }));
    await form.findByText("Ready");
    expect(api.find("POST", "/files/presign")[0]!.body.kind).toBe("pnl_attachment");
    await userEvent.click(form.getByRole("button", { name: "Send report" }));
    await form.findByText("The report was sent.");
    const [sent] = api.find("POST", "/startups/s1/pnl");
    expect(sent!.body).toEqual({ period_start: LAST!.start, period_end: LAST!.end, currency: "USD", revenue_minor: 1250050, expenses_minor: 1500000, reported_net_minor: -249950, attachment_id: "f1", notes: "" });
    expect(sent!.headers.get("Idempotency-Key")).toBeTruthy();
  });

  it("explains when no contract asks for this period type", async () => {
    open([], { "POST /startups/s1/pnl": err(409, "no_distribution_contract", "No.") });
    const form = within(await screen.findByRole("region", { name: "Send a report" }));
    fireEvent.change(form.getByLabelText("Revenue (USD)"), { target: { value: "1" } });
    fireEvent.change(form.getByLabelText("Expenses (USD)"), { target: { value: "1" } });
    await userEvent.click(form.getByRole("button", { name: "Send report" }));
    expect(await form.findByRole("alert")).toHaveTextContent("Check the period type in your contract.");
  });

  it("shows flags, a rejection, a loss and the distribution of each report", async () => {
    open([
      report({ flags: [{ code: "large_change", detail: "Revenue changed by 60%." }] }),
      report({ id: "p2", net_profit_minor: -500, status: "accepted" }),
      report({ id: "p3", status: "rejected", review_reason: "The file is for another year." }),
    ]);
    const s = within(await screen.findByRole("region", { name: "Your reports" }));
    expect(s.getByText(/Revenue changed by 60%/)).toBeInTheDocument();
    expect(s.getByRole("link", { name: /distribution of \$750.00/ })).toHaveAttribute("href", "/distributions/d1");
    expect(s.getByText(/taken off later profits/)).toBeInTheDocument();
    expect(s.getByText("The file is for another year.")).toBeInTheDocument();
  });
});

describe("distributions", () => {
  it("lists what the founder shares and what the investor receives", async () => {
    mockApi({ ...signedIn("investor"), "GET /distributions": list([summary({ viewer_role: "investor", distributable_minor: null, my_amount_minor: 50000, status: "completed" })]) });
    renderApp("/distributions");
    expect(await screen.findByRole("link", { name: "LedgerMesh AI, Q1 2027" })).toHaveAttribute("href", "/distributions/d1");
    expect(screen.getByText(/Your share: \$500.00/)).toBeInTheDocument();
    expect(screen.getByText("Completed")).toBeInTheDocument();
  });

  it("lets the founder check the workings, approve and go to the bank", async () => {
    let approved = false;
    const api = mockApi({
      ...signedIn("founder"),
      "GET /distributions/d1": () => ({ body: approved ? detail({ status: "funding", payment: payment() }) : detail() }),
      "POST /distributions/d1/approve": () => {
        approved = true;
        return { body: detail({ status: "funding", payment: payment() }) };
      },
    });
    renderApp("/distributions/d1");
    const work = within(await screen.findByRole("region", { name: "How this was worked out" }));
    expect(work.getByText("$30,000.00")).toBeInTheDocument();
    expect(screen.getByText("Priya Shah")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Approve $750.00" }));
    expect(api.find("POST", "/distributions/d1/approve")).toHaveLength(0);
    await userEvent.click(screen.getByRole("button", { name: "Yes, approve" }));
    expect(await screen.findByRole("link", { name: /Continue to your bank/ })).toHaveAttribute("href", "https://pay.test/1");
    expect(screen.getByText("$755.00")).toBeInTheDocument();
    expect(api.find("POST", "/distributions/d1/approve")[0]!.headers.get("Idempotency-Key")).toBeTruthy();
  });

  it("offers a new link after a failed payment and none while the bank works", async () => {
    let body = detail({ status: "funding", payment: payment({ url: "", failure: "The bank refused the debit." }) });
    const api = mockApi({ ...signedIn("founder"), "GET /distributions/d1": () => ({ body }), "POST /distributions/d1/funding-link": () => { body = detail({ status: "funding", payment: payment({ processing: true, url: "" }) }); return { body }; } });
    renderApp("/distributions/d1");
    expect(await screen.findByText("The bank refused the debit.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Get a payment link" }));
    expect(await screen.findByText(/Your bank is processing the payment/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Get a payment link" })).toBeNull();
    expect(api.find("POST", "/distributions/d1/funding-link")).toHaveLength(1);
  });

  it("lets the investor question their own payment", async () => {
    let held = false;
    const why = "My share should be higher than this.";
    const api = mockApi({
      ...signedIn("investor"),
      "GET /distributions/d1": () => ({ body: held ? mine({ status: "held", can_challenge: false, holds: [{ id: "h1", source: "investor_challenge", reason: why, created_at: "2027-04-06T09:00:00Z" }] }) : mine() }),
      "POST /distributions/d1/allocations/a1/challenge": () => { held = true; return { body: mine() }; },
    });
    renderApp("/distributions/d1");
    await userEvent.click(await screen.findByRole("button", { name: "Question this amount" }));
    expect(screen.queryByRole("region", { name: "How this was worked out" })).toBeNull();
    const send = screen.getByRole("button", { name: "Send question" });
    fireEvent.change(screen.getByLabelText(/What looks wrong/), { target: { value: "Too short" } });
    expect(send).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/What looks wrong/), { target: { value: `  ${why}  ` } });
    await userEvent.click(send);
    expect(await screen.findByText("Under review")).toBeInTheDocument();
    expect(screen.getByText(why)).toBeInTheDocument();
    expect(api.find("POST", "/distributions/d1/allocations/a1/challenge")[0]!.body).toEqual({ reason: why });
  });

  it("says a payment is under review without the reason, and asks for a payout account", async () => {
    mockApi({ ...signedIn("investor"), "GET /distributions/d1": { body: mine({}, { status: "executing", allocations: [allocation({ status: "held", holds: [{ id: "h1", source: null, reason: "", created_at: "x" }] }), allocation({ id: "a9", waiting_reason: "no_active_payout_account" })] }) } });
    renderApp("/distributions/d1");
    expect(await screen.findByText(/CrowdRaise is reviewing this payment/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Set up payouts" })).toHaveAttribute("href", "/settings/payouts");
  });

  it("opens the payout page for an investor and links a payout to its distribution", async () => {
    mockApi({ ...signedIn("investor"), "GET /payouts/account": err(404, "not_found", "x"), "GET /payouts": list([{ id: "po1", source: "distribution", distribution_id: "d1", amount_minor: 50000, currency: "USD", status: "paid", waiting_reason: "", contract_id: "c1", milestone_seq: null, sent_at: null, paid_at: "2027-04-09T09:00:00Z" }]) });
    renderApp("/settings/payouts");
    expect(await screen.findByRole("link", { name: "Profit distribution" })).toHaveAttribute("href", "/distributions/d1");
    expect(screen.queryByText(/^Milestone (\d|null)/)).toBeNull();
  });
});

describe("equity calculator", () => {
  const open = (mode: string, reply: Handler) => {
    const api = mockApi({ ...signedIn("founder"), [`POST /ledger/equity/${mode}`]: reply });
    renderApp(`/tools/equity-calculator?mode=${mode}`);
    return api;
  };
  const type = (label: RegExp | string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
  const go = () => userEvent.click(screen.getByRole("button", { name: "Calculate" }));

  it("shows every step of a new investment", async () => {
    const api = open("priced_round", { body: { pre_money_minor: 400000000, investment_minor: 100000000, post_money_minor: 500000000, investor_pct: "20.000000", existing_pct: "80.000000", shares_outstanding: "1000000", price_per_share_minor: "400.0000000000", new_shares: "250000", shares_after: "1250000" } });
    await screen.findByLabelText(/Company value before/);
    await go();
    expect(api.find("POST", "/ledger/equity/priced_round")).toHaveLength(0);
    type(/Company value before/, "4,000,000");
    type("Investment (USD)", "1000000");
    type(/Shares before/, "1,000,000");
    await go();
    const result = within(await screen.findByRole("region", { name: "Result" }));
    for (const text of ["$5,000,000.00", "20%", "80%", "$4.00", "250,000", "1,250,000"]) expect(await result.findByText(text)).toBeInTheDocument();
    expect(api.find("POST", "/ledger/equity/priced_round")[0]!.body).toEqual({ pre_money_valuation: 400000000, investment_amount: 100000000, shares_outstanding: "1000000" });
  });

  it("asks for the shares when a SAFE has a cap and shows the server's field error", async () => {
    const api = open("safe_conversion", err(400, "validation_error", "Some fields are invalid.", { fields: { next_round_price: ["This price does not match."] } }));
    await screen.findByLabelText(/Invested through/);
    type(/Invested through/, "100000");
    type(/Valuation cap/, "5000000");
    type(/Company value before the next/, "10000000");
    type(/Share price/, "1.005");
    await go();
    expect(screen.getByText("Enter the number of shares.")).toBeInTheDocument();
    type(/Shares before the next/, "10000000");
    await go();
    expect(await screen.findByText("This price does not match.")).toBeInTheDocument();
    expect(api.find("POST", "/ledger/equity/safe_conversion")[0]!.body).toEqual({ investment_amount: 10000000, valuation_cap: 500000000, discount_pct: null, next_round_pre_money: 1000000000, next_round_price: "100.5", pre_money_shares: "10000000" });
  });

  it("works out an ownership table with new shares", async () => {
    const api = open("cap_table", { body: { total_before: "100", total_after: "125", rows: [{ name: "Elena", shares_before: "100", pct_before: "100.000000", shares_after: "100", pct_after: "80.000000" }, { name: "Marcus", shares_before: "0", pct_before: "0.000000", shares_after: "25", pct_after: "20.000000" }] } });
    await screen.findByLabelText("Owner 1");
    type("Owner 1", "Elena");
    type("Shares 1", "100");
    type(/New shares go to/, "Marcus");
    type(/Number of new shares/, "25");
    await go();
    expect(await screen.findByRole("row", { name: /Marcus 0 0% 25 20%/ })).toBeInTheDocument();
    expect(api.find("POST", "/ledger/equity/cap_table")[0]!.body).toEqual({ holders: [{ name: "Elena", shares: "100" }], new_issuance: { name: "Marcus", shares: "25" } });
  });

  it("splits a profit after earlier losses between several investors", async () => {
    const api = open("distribution", { body: { net_profit_minor: 100000, carry_forward_minor: 20000, profit_after_losses_minor: 80000, ratio_pct: "50.000000", distributable_exact: "40000.0000000000", total_minor: 6000, carry_forward_after_minor: 0, allocations: [{ id: "A", pct: "10.000000", exact_amount: "4000.0000000000", amount_minor: 4000 }, { id: "B", pct: "5.000000", exact_amount: "2000.0000000000", amount_minor: 2000 }] } });
    await screen.findByLabelText("Investor 1");
    type(/Net profit/, "1000");
    type(/Earlier losses/, "200");
    type(/Part of the profit/, "50");
    type("Investor 1", "A");
    type("Equity % 1", "10");
    await userEvent.click(screen.getByRole("button", { name: "Add a row" }));
    type("Investor 2", "B");
    type("Equity % 2", "101");
    await go();
    expect(screen.getByText("Enter a name and a number.")).toBeInTheDocument();
    type("Equity % 2", "5");
    await go();
    const each = within(await screen.findByRole("region", { name: "Each investor" }));
    expect(each.getByText("A (10%)")).toBeInTheDocument();
    expect(screen.getByText("$800.00")).toBeInTheDocument();
    expect(api.find("POST", "/ledger/equity/distribution")[0]!.body).toEqual({ net_profit: 100000, carry_forward: 20000, ratio_pct: "50", holders: [{ id: "A", pct: "10" }, { id: "B", pct: "5" }] });
  });
});

describe("reconciliation", () => {
  const run = (over: Record<string, unknown> = {}) => ({ id: "r1", run_date: "2027-04-05", trigger: "beat", status: "ok", checked: 3, skipped: 0, mismatches: [], finished_at: "2027-04-05T02:00:00Z", ...over });
  it("shows runs with differences and unanswered accounts", async () => {
    mockApi({ ...signedIn("admin"), "GET /admin/reconciliation": list([run(), run({ id: "r2", run_date: "2027-04-04", status: "mismatches", skipped: 1, mismatches: [{ account: "platform:USD", ledger_minor: 1000, provider_minor: 1100 }, { account: "fa_1", error: "timeout" }] })]) });
    renderApp("/admin/reconciliation");
    expect(await screen.findByRole("heading", { name: "Apr 5, 2027" })).toBeInTheDocument();
    expect(screen.getByRole("row", { name: "platform:USD $10.00 $11.00 $1.00" })).toBeInTheDocument();
    expect(screen.getByText(/did not answer \(timeout\)/)).toBeInTheDocument();
  });
  it("asks nothing without the monitoring permission", async () => {
    const api = mockApi({ ...signedIn("admin", ["kyc"]) });
    renderApp("/admin/reconciliation");
    expect(await screen.findByText("Monitoring permission required")).toBeInTheDocument();
    await act(async () => {});
    await waitFor(() => expect(api.find("GET", "/admin/reconciliation")).toHaveLength(0));
  });
});
