import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { err, me, mockApi, renderApp, resetApp, tokens } from "@/test/utils";
import type { Handler } from "@/test/utils";
import type { Role } from "@/stores/auth";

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
  Element.prototype.scrollIntoView = vi.fn();
  resetApp();
});

const USER: Record<string, string> = { founder: "u1", investor: "u2", admin: "a1" };
const signedIn = (role: Role, permissions = ["contracts"]) => ({
  "POST /auth/token/refresh": { body: tokens(me({ role, id: USER[role]!, ...(role === "admin" ? { admin: { is_super_admin: false, permissions, mfa_enrolled: true } } : {}) })) },
});

const contract = (over: Record<string, unknown> = {}) => ({
  id: "c1", deal_id: null, title: "LedgerMesh AI: SAFE agreement", status: "ACTIVE", status_version: 5, on_hold: false, hold_source: null, funding_mode: "lump_sum", currency: "USD", amount_minor: 10000000,
  startup: { id: "s1", name: "LedgerMesh AI" }, counterpart: { id: "u2", full_name: "Marcus Vance", role: "investor" }, founder: { id: "u1", full_name: "Elena Rostova" }, investor: { id: "u2", full_name: "Marcus Vance" },
  summary_version: 2, version: 1, terms_snapshot: { fees: { founder_pct: "1.00" } }, template_key: "", template_version: null, term_end_date: null, cooling_off_days: 14, cooling_off_started_at: null, esign_envelope_id: "",
  created_at: "2026-12-07T10:00:00Z", updated_at: "2026-12-07T10:00:00Z", countdowns: { cooling_off_ends_at: null, cooling_off_started_at: null, cooling_off_days: 14 }, pending_termination: null, open_dispute: null, ...over,
});
const milestone = (over: Record<string, unknown> = {}) => ({
  id: "m1", seq: 1, title: "MVP launch", description: "Sign-up and billing are live.", status: "pending", currency: "USD", release_amount_minor: 5000000, released_amount_minor: 0,
  founder_fee_minor: 50000, net_to_founder_minor: 4950000, due_at: "2027-03-31T23:59:59Z", submitted_at: null, review_deadline_at: null, decided_at: null, decision_reason: "", evidence: null,
  is_overdue: false, release: null, payout_hold_until: null, ...over,
});
const EVIDENCE = { text: "The MVP is live with sign-up and billing.", documents: [{ id: "f1", filename: "launch.pdf", size_bytes: 248133, content_type: "application/pdf" }] };
const submitted = (over: Record<string, unknown> = {}) => milestone({ status: "submitted", submitted_at: "2027-03-20T10:00:00Z", review_deadline_at: "2027-03-27T10:00:00Z", evidence: EVIDENCE, ...over });
const release = (over: Record<string, unknown> = {}) => ({ id: "r1", gross_minor: 5000000, fee_minor: 50000, net_minor: 4950000, status: "pending", waiting_reason: "", payout_status: null, ...over });
const statement = (over: Record<string, unknown> = {}, entries: unknown[] = [], next: string | null = null) => ({
  contract_id: "c1", currency: "USD", status: "ACTIVE", generated_at: "2027-07-15T10:00:00Z", funded_minor: 10000000, held_balance_minor: 5000000, released_gross_minor: 5000000,
  fees: { investor_minor: 100000, founder_minor: 50000, investor_refunded_minor: 0 }, paid_out_minor: 4950000, refunded_minor: 0, distributions_minor: 0, entries: { results: entries, next_cursor: next }, final: false, ...over,
});
const entry = (n: number, label: string, amount: number) => ({ entry_id: `e${n}`, kind: "release", created_at: "2027-07-10T12:00:00Z", amount_minor: amount, ref_type: "release", ref_id: null, label });
const ACTIVE_ACCOUNT = { status: "active", bank_last4: "6789", onboarded_at: "2027-03-01T09:30:00Z", hold_until: null };
const list = (results: unknown[], next_cursor: string | null = null) => ({ body: { results, next_cursor } });

const workspace = (role: Role, rows: unknown[], extra: Record<string, Handler> = {}, over: Record<string, unknown> = {}) =>
  mockApi({
    ...signedIn(role),
    "GET /contracts/c1": { body: contract(over) },
    "GET /contracts/c1/history": list([]),
    "GET /contracts/c1/disputes": list([]),
    "GET /contracts/c1/draft": { body: { status: "none" } },
    "GET /contracts/c1/record": err(404, "not_found", "Not found."),
    "GET /contracts/c1/milestones": list(rows),
    "GET /contracts/c1/statement": { body: statement() },
    "GET /payouts/account": { body: ACTIVE_ACCOUNT },
    ...extra,
  });
const section = async () => within(await screen.findByRole("region", { name: "Milestones" }));

describe("milestones on the contract page", () => {
  it("shows each milestone with its status, due date, fee and what the founder receives", async () => {
    workspace("investor", [milestone(), milestone({ id: "m2", seq: 2, title: "First customers", status: "rejected", decision_reason: "No paying users yet.", is_overdue: true })]);
    renderApp("/contracts/c1?tab=milestones");
    const s = await section();
    const items = await s.findAllByRole("listitem");
    expect(items[0]).toHaveTextContent("1. MVP launch");
    expect(items[0]).toHaveTextContent("Not started");
    expect(items[0]).toHaveTextContent("$50,000.00");
    expect(items[0]).toHaveTextContent("$500.00");
    expect(items[0]).toHaveTextContent("$49,500.00");
    expect(items[1]).toHaveTextContent("Changes requested");
    expect(items[1]).toHaveTextContent("Overdue");
    expect(items[1]).toHaveTextContent("No paying users yet.");
    await waitFor(() => expect(Element.prototype.scrollIntoView).toHaveBeenCalled());
  });

  it("lists the agreed milestones, and asks the milestone API nothing, before the contract is signed", async () => {
    const api = workspace("founder", [], {}, { status: "DRAFT", terms_snapshot: { milestones: [{ seq: 1, title: "SOC 2 audit", description: "", release_amount: 50000000, due_date: "2027-06-01" }], fees: { founder_pct: "2.00" } } });
    renderApp("/contracts/c1");
    await screen.findByRole("heading", { name: "LedgerMesh AI: SAFE agreement" });
    expect(screen.getByText(/1\. SOC 2 audit/)).toBeInTheDocument();
    expect(screen.getByText(/founder fee 2.00% on release/)).toBeInTheDocument();
    expect(api.find("GET", "/contracts/c1/milestones")).toHaveLength(0);
    expect(api.find("GET", "/contracts/c1/statement")).toHaveLength(0);
  });

  it("lets the founder upload files and submit evidence with an idempotency key", async () => {
    let done = false;
    const api = workspace("founder", [], {
      "GET /contracts/c1/milestones": () => list([done ? submitted() : milestone()]),
      "POST /files/presign": { status: 201, body: { document_id: "f1", upload_url: "https://storage.test/upload", fields: { key: "k" }, expires_at: "x" } },
      "POST /upload": { status: 204 },
      "POST /files/f1/complete": { body: { id: "f1", scan_status: "pending" } },
      "GET /files/f1": { body: { id: "f1", scan_status: "clean" } },
      "POST /milestones/m1/submit": () => {
        done = true;
        return { body: submitted() };
      },
    });
    renderApp("/contracts/c1");
    const s = await section();
    await userEvent.click(await s.findByRole("button", { name: "Submit evidence" }));
    const send = s.getByRole("button", { name: "Send to the investor" });
    expect(send).toBeDisabled();
    await userEvent.type(s.getByLabelText(/what did you finish/i), "The MVP is live with sign-up and billing.");
    await userEvent.upload(s.getByLabelText(/files/i), new File(["%PDF"], "launch.pdf", { type: "application/pdf" }));
    expect(await s.findByText("launch.pdf")).toBeInTheDocument();
    await waitFor(() => expect(send).toBeEnabled());
    await userEvent.click(send);
    expect(await s.findByText("Waiting for review")).toBeInTheDocument();
    expect(api.find("POST", "/files/presign")[0]!.body).toEqual({ kind: "milestone_evidence", filename: "launch.pdf", size: 4, mime: "application/pdf" });
    const call = api.find("POST", "/milestones/m1/submit")[0]!;
    expect(call.body).toEqual({ text: "The MVP is live with sign-up and billing.", document_ids: ["f1"] });
    expect(call.headers.get("Idempotency-Key")).toMatch(/^[0-9a-f-]{36}$/);
  });

  it("refuses a file of the wrong type before uploading it", async () => {
    const api = workspace("founder", [milestone()]);
    renderApp("/contracts/c1");
    const s = await section();
    await userEvent.click(await s.findByRole("button", { name: "Submit evidence" }));
    await userEvent.upload(s.getByLabelText(/files/i), new File(["x"], "run.exe", { type: "application/x-msdownload" }), { applyAccept: false });
    expect(await s.findByText(/use a pdf, png, jpg, excel or csv file/i)).toBeInTheDocument();
    expect(api.find("POST", "/files/presign")).toHaveLength(0);
  });

  it("shows the investor the fee and net before approving, and keeps the key across a lost connection", async () => {
    let tries = 0;
    let done = false;
    const api = workspace("investor", [], {
      "GET /contracts/c1/milestones": () => list([done ? submitted({ status: "approved", release: release() }) : submitted()]),
      "POST /milestones/m1/approve": () => {
        if (++tries === 1) throw new TypeError("offline");
        done = true;
        return { body: submitted({ status: "approved" }) };
      },
    });
    renderApp("/contracts/c1");
    const s = await section();
    expect(await s.findByText(EVIDENCE.text)).toBeInTheDocument();
    await userEvent.click(s.getByRole("button", { name: "Approve" }));
    const dialog = within(screen.getByRole("dialog", { name: /approve milestone 1/i }));
    expect(dialog.getByText("$50,000.00")).toBeInTheDocument();
    expect(dialog.getByText("$500.00")).toBeInTheDocument();
    expect(dialog.getByText("$49,500.00")).toBeInTheDocument();
    expect(api.find("POST", "/milestones/m1/approve")).toHaveLength(0);
    await userEvent.click(dialog.getByRole("button", { name: "Approve and release" }));
    expect(await dialog.findByText(/couldn't reach crowdraise/i)).toBeInTheDocument();
    await userEvent.click(dialog.getByRole("button", { name: "Approve and release" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    const [a, b] = api.find("POST", "/milestones/m1/approve");
    expect(a!.headers.get("Idempotency-Key")).toBeTruthy();
    expect(b!.headers.get("Idempotency-Key")).toBe(a!.headers.get("Idempotency-Key"));
  });

  it("needs a reason to reject, and sends it", async () => {
    const api = workspace("investor", [submitted()], { "POST /milestones/m1/reject": { body: submitted({ status: "rejected" }) } });
    renderApp("/contracts/c1");
    const s = await section();
    await userEvent.click(await s.findByRole("button", { name: "Request changes" }));
    const dialog = within(screen.getByRole("dialog", { name: /request changes to milestone 1/i }));
    const send = dialog.getByRole("button", { name: "Send back" });
    await userEvent.type(dialog.getByLabelText(/what is missing/i), "Too short");
    expect(send).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/what is missing/i), ", please add users.");
    await userEvent.click(send);
    await waitFor(() => expect(api.find("POST", "/milestones/m1/reject")).toHaveLength(1));
    expect(api.find("POST", "/milestones/m1/reject")[0]!.body).toEqual({ reason: "Too short, please add users." });
    expect(api.find("POST", "/milestones/m1/reject")[0]!.headers.get("Idempotency-Key")).toBeTruthy();
  });

  it("closes the dialog with Escape without deciding", async () => {
    const api = workspace("investor", [submitted()]);
    renderApp("/contracts/c1");
    const s = await section();
    await userEvent.click(await s.findByRole("button", { name: "Approve" }));
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(s.getByRole("button", { name: "Approve" })).toHaveFocus();
    expect(api.find("POST", "/milestones/m1/approve")).toHaveLength(0);
  });

  it("opens an evidence file through a fresh link", async () => {
    const open = vi.fn();
    vi.stubGlobal("open", open);
    workspace("investor", [submitted()], { "GET /files/f1/download": { body: { url: "https://storage.test/launch.pdf", expires_at: "x" } } });
    renderApp("/contracts/c1");
    const s = await section();
    await userEvent.click(await s.findByRole("button", { name: /launch\.pdf/ }));
    await waitFor(() => expect(open).toHaveBeenCalledWith("https://storage.test/launch.pdf", "_blank", "noopener"));
  });

  it("offers each side only its own actions, and none while the contract cannot take them", async () => {
    workspace("founder", [submitted()]);
    const page = renderApp("/contracts/c1");
    let s = await section();
    await s.findByText("Waiting for review");
    expect(s.queryByRole("button", { name: /approve|request changes|submit evidence/i })).not.toBeInTheDocument();
    page.unmount();
    resetApp();
    workspace("founder", [milestone()], {}, { on_hold: true, hold_source: "admin" });
    const held = renderApp("/contracts/c1");
    s = await section();
    expect(await s.findByText(/on hold, so evidence cannot be sent/i)).toBeInTheDocument();
    expect(s.queryByRole("button", { name: "Submit evidence" })).not.toBeInTheDocument();
    held.unmount();
    resetApp();
    workspace("investor", [submitted()], {}, { status: "DISPUTED", open_dispute: { id: "x", kind: "standard", subject_type: "contract", status: "open" } });
    renderApp("/contracts/c1");
    s = await section();
    expect(await s.findByText(/open dispute/i)).toBeInTheDocument();
    expect(s.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it("reloads and explains when an administrator took over the decision", async () => {
    let escalated = false;
    workspace("investor", [], {
      "GET /contracts/c1/milestones": () => list([escalated ? submitted({ status: "escalated" }) : submitted()]),
      "POST /milestones/m1/approve": () => {
        escalated = true;
        return err(409, "milestone_escalated", "x");
      },
    });
    renderApp("/contracts/c1");
    const s = await section();
    await userEvent.click(await s.findByRole("button", { name: "Approve" }));
    await userEvent.click(screen.getByRole("button", { name: "Approve and release" }));
    expect(await screen.findByText(/administrator is now deciding/i)).toBeInTheDocument();
    expect(await s.findByText("With CrowdRaise")).toBeInTheDocument();
  });

  it("explains a waiting release, the payout hold and the missing payout account", async () => {
    workspace("founder", [submitted({ status: "approved", payout_hold_until: "2027-04-05T10:00:00Z", release: release({ waiting_reason: "payout_account_change_hold" }) })], { "GET /payouts/account": err(404, "not_found", "Not found.") });
    renderApp("/contracts/c1");
    const s = await section();
    expect(await s.findByText(/payouts are on hold until april 5, 2027/i)).toBeInTheDocument();
    expect(s.getByText(/waiting for the hold after the bank account change/i)).toBeInTheDocument();
    expect(await s.findByRole("link", { name: "Set up payouts" })).toHaveAttribute("href", "/settings/payouts");
  });

  it("never asks for the payout account as an investor", async () => {
    const api = workspace("investor", [milestone()]);
    renderApp("/contracts/c1");
    await (await section()).findByText("Not started");
    expect(api.find("GET", "/payouts/account")).toHaveLength(0);
  });
});

describe("contract statement", () => {
  it("shows the totals and loads older entries", async () => {
    const api = workspace("investor", [], {
      "GET /contracts/c1/statement": () =>
        api.find("GET", "/contracts/c1/statement").at(-1)!.search.get("cursor")
          ? { body: statement({}, [entry(2, "Investor payment", 10000000)]) }
          : { body: statement({}, [entry(1, "Milestone 1 release", -5000000)], "next") },
    });
    renderApp("/contracts/c1");
    const s = within(await screen.findByRole("region", { name: "Statement" }));
    expect(await s.findByText("$100,000.00")).toBeInTheDocument();
    expect(s.getByText("Investor fees")).toBeInTheDocument();
    expect(s.getByText("Milestone 1 release")).toBeInTheDocument();
    expect(s.getByText("-$50,000.00")).toBeInTheDocument();
    await userEvent.click(s.getByRole("button", { name: "Load older entries" }));
    expect(await s.findByText("Investor payment")).toBeInTheDocument();
    expect(s.getByText("Milestone 1 release")).toBeInTheDocument();
  });

  it("does not show the founder a row for the investor's fees, and marks a final statement", async () => {
    workspace("founder", [], { "GET /contracts/c1/statement": { body: statement({ final: true, fees: { investor_minor: null, founder_minor: 50000, investor_refunded_minor: null } }) } }, { status: "COMPLETED" });
    renderApp("/contracts/c1");
    const s = within(await screen.findByRole("region", { name: "Statement" }));
    expect(await s.findByText(/final figures/i)).toBeInTheDocument();
    expect(s.queryByText("Investor fees")).not.toBeInTheDocument();
  });
});

describe("milestones overview", () => {
  const summary = (id: string, name: string, over: Record<string, unknown> = {}) => ({ ...contract(), id, startup: { id: `s-${id}`, name }, ...over });
  it("puts what the investor must review first and leaves out unsigned contracts", async () => {
    const api = mockApi({
      ...signedIn("investor"),
      "GET /contracts": list([summary("c1", "Alpha"), summary("c2", "Beta"), summary("c3", "Gamma", { status: "DRAFT" })]),
      "GET /contracts/c1/milestones": list([milestone()]),
      "GET /contracts/c2/milestones": list([submitted({ id: "m9", title: "Pilot" })]),
    });
    renderApp("/milestones");
    expect(await screen.findByRole("heading", { name: "Milestone reviews" })).toBeInTheDocument();
    expect(await screen.findByText("1 milestone needs your review.")).toBeInTheDocument();
    const cards = screen.getAllByRole("region");
    expect(cards[0]).toHaveAccessibleName("Beta");
    expect(within(cards[0]!).getByRole("link", { name: /review evidence/i })).toHaveAttribute("href", "/contracts/c2?tab=milestones");
    expect(api.find("GET", "/contracts/c3/milestones")).toHaveLength(0);
  });

  it("tells the founder what to work on, and survives one contract that does not load", async () => {
    mockApi({
      ...signedIn("founder"),
      "GET /contracts": list([summary("c1", "Alpha"), summary("c2", "Beta")]),
      "GET /contracts/c1/milestones": list([milestone({ status: "rejected" })]),
      "GET /contracts/c2/milestones": err(500, "internal_error", "x"),
      "GET /payouts/account": { body: ACTIVE_ACCOUNT },
    });
    renderApp("/milestones");
    expect(await screen.findByRole("heading", { name: "Milestones" })).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: /submit evidence/i })).toBeInTheDocument();
    expect(await screen.findByText(/these milestones did not load/i)).toBeInTheDocument();
  });

  it("explains an empty list", async () => {
    mockApi({ ...signedIn("founder"), "GET /contracts": list([]), "GET /payouts/account": { body: ACTIVE_ACCOUNT } });
    renderApp("/milestones");
    expect(await screen.findByRole("heading", { name: /no milestones yet/i })).toBeInTheDocument();
  });
});

describe("payout account", () => {
  const payout = { id: "p1", amount_minor: 4950000, currency: "USD", status: "pending", waiting_reason: "no_active_payout_account", contract_id: "c1", milestone_seq: 1, sent_at: null, paid_at: null };
  it("starts the setup and sends the founder to the provider's page", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    const api = mockApi({ ...signedIn("founder"), "GET /payouts/account": err(404, "not_found", "x"), "GET /payouts": list([payout]), "POST /payouts/onboarding": { body: { onboarding_url: "https://connect.test/setup", status: "pending" } } });
    renderApp("/settings/payouts");
    expect(await screen.findByText(/waiting for your payout account/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Set up payouts" }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("https://connect.test/setup"));
    expect(api.find("POST", "/payouts/onboarding")[0]!.headers.get("Idempotency-Key")).toBeTruthy();
  });

  it("shows the active account, its hold, and never claims success from the return link", async () => {
    mockApi({ ...signedIn("founder"), "GET /payouts/account": { body: { ...ACTIVE_ACCOUNT, status: "pending", bank_last4: "" } }, "GET /payouts": list([]) });
    const page = renderApp("/settings/payouts?result=return");
    expect(await screen.findByText(/still checking your details/i)).toBeInTheDocument();
    expect(await screen.findByText(/once your payout account is active/i)).toBeInTheDocument();
    page.unmount();
    resetApp();
    mockApi({ ...signedIn("founder"), "GET /payouts/account": { body: { ...ACTIVE_ACCOUNT, hold_until: "2027-04-05T10:00:00Z" } }, "GET /payouts": list([]) });
    renderApp("/settings/payouts");
    expect(await screen.findByText(/ending in 6789/)).toBeInTheDocument();
    expect(screen.getByText(/payouts are on hold until april 5, 2027/i)).toBeInTheDocument();
  });

  it("says what to fix when the founder is not eligible", async () => {
    mockApi({ ...signedIn("founder"), "GET /payouts/account": err(404, "not_found", "x"), "GET /payouts": list([]), "POST /payouts/onboarding": err(403, "state_required", "x") });
    renderApp("/settings/payouts");
    await userEvent.click(await screen.findByRole("button", { name: "Set up payouts" }));
    expect(await screen.findByText(/add your us state/i)).toBeInTheDocument();
  });

  it("is for founders and investors only", async () => {
    mockApi(signedIn("engineer"));
    renderApp("/settings/payouts");
    expect(await screen.findByRole("heading", { name: /don't have access/i })).toBeInTheDocument();
  });
});

describe("escalated milestones (admin)", () => {
  const escalated = { ...submitted({ status: "escalated" }), contract_id: "c1", startup_name: "Acme Robotics", investor_id: "u2", founder_id: "u1", escalated_at: "2027-03-27T10:15:00Z" };
  it("lists them at the address in the notification and decides with a reason", async () => {
    let done = false;
    const api = mockApi({
      ...signedIn("admin"),
      "GET /admin/milestones/escalated": () => list(done ? [] : [escalated]),
      "POST /admin/milestones/m1/decision": () => {
        done = true;
        return { body: submitted({ status: "approved" }) };
      },
    });
    renderApp("/admin/milestones/escalated");
    expect(await screen.findByRole("heading", { name: "Escalated milestones" })).toBeInTheDocument();
    expect(await screen.findByText("Acme Robotics")).toBeInTheDocument();
    expect(screen.getByText(EVIDENCE.text)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    const dialog = within(screen.getByRole("dialog"));
    const go = dialog.getByRole("button", { name: "Approve and release" });
    expect(go).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/reason/i), "The evidence shows the launch.");
    await userEvent.click(go);
    expect(await screen.findByText(/nothing is waiting/i)).toBeInTheDocument();
    const call = api.find("POST", "/admin/milestones/m1/decision")[0]!;
    expect(call.body).toEqual({ decision: "approve", reason: "The evidence shows the launch." });
    expect(call.headers.get("Idempotency-Key")).toBeTruthy();
  });

  it("does not load without the contracts permission", async () => {
    const api = mockApi(signedIn("admin", ["kyc"]));
    renderApp("/admin/milestones");
    expect(await screen.findByText(/contracts permission required/i)).toBeInTheDocument();
    expect(api.find("GET", "/admin/milestones/escalated")).toHaveLength(0);
  });
});
