import { describe, expect, it } from "vitest";
import { CID, CID2 } from "./fixtures";
import { createMockHandler } from "./index";

async function call(handler: ReturnType<typeof createMockHandler>, method: string, path: string, body?: unknown) {
  const res = await handler(`http://localhost/api/v1${path}`, {
    method,
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const data = res.status === 204 ? null : await res.json();
  return { status: res.status, data };
}

describe("mock API handler", () => {
  it("supports auth, social callbacks, and role switching", async () => {
    const h = createMockHandler("founder");
    expect((await call(h, "POST", "/auth/login", { email: "a@b.com", password: "x" })).status).toBe(200);
    expect((await call(h, "POST", "/auth/social/google", { code: "c", code_verifier: "v", redirect_uri: "r", nonce: "n" })).status).toBe(200);
    expect((await call(h, "POST", "/onboarding/role", { role: "investor" })).data.role).toBe("investor");
    expect((await call(h, "GET", "/auth/me")).data.role).toBe("investor");
  });

  it("supports notifications, preferences, dashboards, and discovery", async () => {
    const h = createMockHandler("investor");
    expect((await call(h, "GET", "/config")).data.features.social_providers).toContain("google");
    expect((await call(h, "GET", "/notifications/unread-count")).data.count).toBe(2);
    expect((await call(h, "POST", "/notifications/n1/read")).status).toBe(200);
    expect((await call(h, "GET", "/notifications/unread-count")).data.count).toBe(1);
    expect((await call(h, "POST", "/notifications/read-all")).data.updated).toBe(1);
    expect((await call(h, "PUT", "/notifications/preferences", { preferences: [{ event_type: "deal.message", in_app: true, email: false, push: false }] })).status).toBe(200);
    expect((await call(h, "GET", "/dashboards/founder")).status).toBe(200);
    expect((await call(h, "GET", "/dashboards/investor")).status).toBe(200);
    expect((await call(h, "GET", "/users/u1/profile")).data.startups.length).toBeGreaterThan(0);
    expect((await call(h, "GET", "/matching/feed")).data.results.length).toBe(3);
    expect((await call(h, "PUT", "/matching/preferences", { risk_appetite: "high" })).data.profile_complete).toBe(true);
  });

  it("supports onboarding uploads, CV extraction, and identity verification", async () => {
    const h = createMockHandler("founder");
    expect((await call(h, "GET", "/onboarding/state")).data.progress_pct).toBe(100);
    expect((await call(h, "PATCH", "/onboarding/profile", { headline: "Updated Headline" })).data.profile.headline).toBe("Updated Headline");
    const presign = await call(h, "POST", "/onboarding/documents", { kind: "cv", filename: "cv.pdf", size: 100, mime: "application/pdf" });
    expect(presign.status).toBe(201);
    expect((await call(h, "POST", `/mock-upload/${presign.data.document_id}`)).status).toBe(200);
    expect((await call(h, "POST", `/onboarding/documents/${presign.data.document_id}/complete`)).data.scan_status).toBe("clean");
    const cvMap = await call(h, "POST", `/onboarding/documents/${presign.data.document_id}/cv-map`);
    expect((await call(h, "GET", `/onboarding/cv/${cvMap.data.cv_extraction_id}`)).data.status).toBe("extracted");
    expect((await call(h, "POST", `/onboarding/cv/${cvMap.data.cv_extraction_id}/apply`, { accepted: { headline: "CV Headline" } })).data.profile.headline).toBe("CV Headline");
    expect((await call(h, "POST", "/onboarding/verification", { id_document_type: "passport" })).status).toBe(201);
  });

  it("supports startups, pitch builder, artifacts, PoC studio, and integrations", async () => {
    const h = createMockHandler("founder");
    expect((await call(h, "GET", "/startups")).data.results.length).toBeGreaterThanOrEqual(3);
    const created = await call(h, "POST", "/startups", { name: "NovaPay", industry: "fintech", stage: "mvp" });
    expect(created.status).toBe(201);
    const sid = created.data.id;
    expect((await call(h, "GET", `/startups/${sid}`)).status).toBe(200);
    expect((await call(h, "POST", `/startups/${sid}/pitch`, { message: "Treasury ops", step: "problem" })).data.sufficient).toBe(true);
    expect((await call(h, "POST", `/startups/${sid}/generate`)).status).toBe(202);
    expect((await call(h, "GET", `/startups/${sid}/artifacts`)).data.all_ready).toBe(true);
    expect((await call(h, "GET", `/artifacts/${sid}-deck-1/download`)).status).toBe(200);
    expect((await call(h, "POST", `/startups/${sid}/poc`)).status).toBe(202);
    expect((await call(h, "GET", `/startups/${sid}/poc`)).data.poc.status).toBe("draft");
    const pocId = `poc-${sid}`;
    expect((await call(h, "POST", `/pocs/${pocId}/edits/visual`, { base_version: 1, patch: [{ op: "replace", path: "/branding/product_name", value: "NovaPay 2" }] })).data.version).toBe(2);
    expect((await call(h, "POST", `/pocs/${pocId}/versions/2/publish`, { acknowledge_soft_failures: true })).data.status).toBe("live");
    expect((await call(h, "POST", "/integrations/oauth/start", { provider: "notion", startup_id: sid })).data.authorize_url).toContain("/integrations/callback");
    expect((await call(h, "GET", `/startups/${sid}/progress`)).status).toBe(200);
    expect((await call(h, "GET", `/startups/${sid}/progress/live`)).data.ok).toBe(true);
  });

  it("supports deals, terms, summaries, offers, contracts, funding, and admin reviews", async () => {
    const h = createMockHandler("investor");
    expect((await call(h, "GET", "/deals/d2")).status).toBe(200);
    expect((await call(h, "GET", "/deals/d2/summary")).status).toBe(200);
    expect((await call(h, "GET", "/deals/d1/summary")).status).toBe(404);
    expect((await call(h, "POST", "/deals/d1/summary")).status).toBe(201);
    expect((await call(h, "POST", "/deals/d1/summary/1/confirm")).data.investor_confirmed).toBe(true);
    expect((await call(h, "POST", "/deals/d1/messages", { body: "Looks good", client_id: "c1" })).status).toBe(201);
    expect((await call(h, "POST", "/deals/d1/terms", { key: "discount_pct", value: "20" })).status).toBe(201);
    expect((await call(h, "POST", "/deals/d1/terms/discount_pct/agree", { version: 1 })).data.investor_agreed).toBe(true);
    expect((await call(h, "POST", "/deals/d1/offers", { investment_amount_minor: 50000000 })).status).toBe(201);
    expect((await call(h, "POST", "/deals/d1/finalize")).data.deal_status).toBe("contracted");

    expect((await call(h, "GET", `/contracts/${CID2}`)).status).toBe(200);
    expect((await call(h, "GET", `/contracts/${CID}/history`)).status).toBe(200);
    expect((await call(h, "GET", `/contracts/${CID}/disputes`)).status).toBe(200);
    expect((await call(h, "GET", `/contracts/${CID}/draft`)).data.status).toBe("ready");
    expect((await call(h, "GET", "/deals/d2/legal/risk")).status).toBe(404);
    const job = (await call(h, "POST", "/deals/d2/legal/risk")).data.job_id;
    expect((await call(h, "GET", `/jobs/${job}`)).data.status).toBe("succeeded");
    expect((await call(h, "POST", "/deals/d2/legal/risk/questions", { question: "What is a SAFE?" })).data.question).toBe("What is a SAFE?");
    expect((await call(h, "GET", "/deals/d2/legal/risk")).data.qa).toHaveLength(1);
    expect((await call(h, "GET", `/contracts/${CID}/briefing`)).data.protections.length).toBeGreaterThan(0);
    expect((await call(h, "GET", `/contracts/${CID}/record`)).data.signatures).toHaveLength(2);
    expect((await call(h, "POST", `/contracts/${CID}/signing-url`, { return_url: "/contracts" })).data.url).toBe("/contracts");
    expect((await call(h, "POST", `/contracts/${CID}/phases/2/funding-instructions`)).data.status).toBe("instructions_sent");

    expect((await call(h, "GET", "/admin/verifications/k1")).status).toBe(200);
    expect((await call(h, "GET", "/admin/verifications/k1/documents/id_front")).data.url).toContain("data:image/svg+xml");
    expect((await call(h, "POST", "/admin/verifications/k1/decision", { decision: "approve", reason: "Verified" })).data.status).toBe("approved");
  });

  it("supports the mentor and the knowledge base", async () => {
    const founder = createMockHandler("founder");
    const first = await call(founder, "POST", "/mentor/s2/messages", { content: "What next?" });
    expect(first.status).toBe(201);
    const itemId = first.data.message.steps[0].item_id;
    expect((await call(founder, "POST", "/mentor/s2/messages", { content: "What next?" })).data.message.steps[0]).toMatchObject({ item_id: itemId, linked_existing: true });
    expect((await call(founder, "PATCH", `/mentor/s2/action-items/${itemId}`, { status: "done" })).data.status).toBe("done");
    expect((await call(founder, "PATCH", `/mentor/s2/action-items/${itemId}`, { status: "dismissed" })).status).toBe(409);

    const admin = createMockHandler("admin");
    const added = await call(admin, "POST", "/admin/kb/documents", { document_id: "d", title: "New", source: "Me", topic: "gtm", reason: "Useful" });
    expect(added.status).toBe(201);
    expect((await call(admin, "GET", "/admin/kb/documents?topic=gtm")).data.results).toHaveLength(1);
    expect((await call(admin, "DELETE", `/admin/kb/documents/${added.data.id}`, { reason: "Old text" })).status).toBe(204);
  });

  it("supports milestones, payouts and the statement", async () => {
    const founder = createMockHandler("founder");
    const mine = (await call(founder, "GET", `/contracts/${CID2}/milestones`)).data.results;
    expect(mine.map((m: { status: string }) => m.status)).toEqual(["submitted", "pending"]);
    expect((await call(founder, "POST", `/milestones/${mine[1].id}/submit`, { text: "The second milestone is done.", document_ids: ["d1"] })).data).toMatchObject({ status: "submitted", evidence: { documents: [{ id: "d1" }] } });
    expect((await call(founder, "GET", "/payouts/account")).data.status).toBe("active");
    expect((await call(founder, "POST", "/payouts/onboarding")).data.onboarding_url).toBe("/settings/payouts?result=return");
    expect((await call(founder, "GET", "/payouts")).status).toBe(200);
    expect((await call(founder, "GET", "/files/d1/download")).data.url).toContain("/mock-files/");

    const investor = createMockHandler("investor");
    expect((await call(investor, "GET", `/contracts/${CID2}`)).data.investor.id).toBe("mock-investor");
    const before = (await call(investor, "GET", `/contracts/${CID2}/statement`)).data;
    expect((await call(investor, "POST", `/milestones/${mine[1].id}/approve`, {})).status).toBe(409);
    expect((await call(investor, "POST", `/milestones/${mine[0].id}/approve`, {})).data).toMatchObject({ status: "released", release: { status: "paid_out" } });
    const after = (await call(investor, "GET", `/contracts/${CID2}/statement`)).data;
    expect(after.released_gross_minor).toBe(47500000);
    expect(after.held_balance_minor).toBe(before.held_balance_minor - 47500000);
    expect(after.paid_out_minor + after.fees.founder_minor).toBe(47500000);

    const admin = createMockHandler("admin");
    const [late] = (await call(admin, "GET", "/admin/milestones/escalated")).data.results;
    expect(late).toMatchObject({ status: "escalated", contract_id: CID2 });
    expect((await call(admin, "POST", `/admin/milestones/${late.id}/decision`, { decision: "reject", reason: "Evidence is missing." })).data.status).toBe("rejected");
    expect((await call(admin, "GET", "/admin/milestones/escalated")).data.results).toHaveLength(0);
  });

  it("supports profit reports, distributions, the calculator and reconciliation", async () => {
    const founder = createMockHandler("founder");
    const [first] = (await call(founder, "GET", "/distributions")).data.results;
    expect(first).toMatchObject({ status: "computed", viewer_role: "founder" });
    expect((await call(founder, "GET", "/startups/s2/pnl")).data.results).toHaveLength(2);
    const approved = (await call(founder, "POST", `/distributions/${first.id}/approve`)).data;
    expect(approved).toMatchObject({ status: "funding", payment: { processing: false } });
    // The page compares this with the real clock, not with the demo's fixed date.
    expect(Date.parse(approved.payment.expires_at)).toBeGreaterThan(Date.now());
    expect((await call(founder, "POST", `/distributions/${first.id}/approve`)).status).toBe(409);
    await call(founder, "GET", `/distributions/${first.id}`);
    expect((await call(founder, "GET", `/distributions/${first.id}`)).data.status).toBe("completed");
    const report = { period_start: "2025-01-01", period_end: "2025-03-31", currency: "USD", revenue_minor: 900, expenses_minor: 100, reported_net_minor: 1, attachment_id: null, notes: "" };
    expect((await call(founder, "POST", "/startups/s2/pnl", report)).data.flags).toHaveLength(1);
    expect((await call(founder, "POST", "/startups/s2/pnl", report)).status).toBe(409);
    expect((await call(founder, "POST", "/ledger/equity/priced_round", { pre_money_valuation: 400, investment_amount: 100 })).data.investor_pct).toBe("20.000000");

    const investor = createMockHandler("investor");
    const mine = (await call(investor, "GET", `/distributions/${first.id}`)).data;
    expect(mine).toMatchObject({ viewer_role: "investor", distributable_minor: null, workings: null });
    expect(mine.allocations).toHaveLength(1);
    const asked = await call(investor, "POST", `/distributions/${first.id}/allocations/${mine.allocations[0].id}/challenge`, { reason: "This should be more." });
    expect(asked.data.allocations[0].status).toBe("held");

    expect((await call(createMockHandler("admin"), "GET", "/admin/reconciliation")).data.results).toHaveLength(2);
  });
});
