import type { Briefing, LegalAnswer, RiskReport } from "@/features/legal/types";
import type { ContractClause, ContractDraftVersion, DisputeOutcome } from "@/features/contracts/types";
import type { Party } from "@/features/deals/types";
import type { IntegrationResource, Provider } from "@/features/integrations/types";
import type { KnowledgeDoc } from "@/features/admin/kb/types";
import type { ItemStatus, MentorMessage } from "@/features/mentor/types";
import type { DocKind, IdType, ProfileValues, StepKey as OnboardingStepKey } from "@/features/onboarding/types";
import type { PatchOp, VersionDetail } from "@/features/poc/types";
import type { ArtifactKind, StepKey as PitchStepKey } from "@/features/startups/types";
import {
  CID,
  CID2,
  MOCK_IMAGE_DATA_URL,
  NAMES,
  NOW,
  day,
  meFor,
  page,
  type MockContractState,
  type MockRole,
  type MockState,
} from "./fixtures";
import { handleDistributions } from "./distributions";

export type MockResponse = { status: number; body: unknown };
const MOCK_LEGAL_LABELS = {
  ai_generated: true,
  disclaimer: "This is an AI-generated informational draft, not legal advice. Consult a qualified lawyer before signing.",
};
const mockLegalReport = (qa: LegalAnswer[] = []): RiskReport => ({
  id: "legal-1",
  source: "current_terms",
  jurisdiction_label: "US federal + Delaware",
  summary: "One term needs attention before you agree.",
  risks: [{ id: "lr-1", term_key: "liquidation_preference", clause_ref: null, severity: "high", explanation: "This decides who is paid first if the company is sold.", guidance: "Ask what each of you would receive if the company sold for less than it raised." }],
  created_at: new Date().toISOString(),
  ...MOCK_LEGAL_LABELS,
  qa,
});
const mockLegalReports = new Map<string, RiskReport>();
const MOCK_BRIEFING: Briefing = {
  contract_version: 1,
  protections: ["Money is held until a milestone is approved."],
  obligations: ["Send the agreed updates on time."],
  risks: ["A milestone can take longer than planned."],
  deadlines: [],
  scenarios: [{ if: "A milestone is late", then: "The next payment waits." }],
  plain_text: `${MOCK_LEGAL_LABELS.disclaimer}\n\nMoney moves in steps. Each step needs a finished milestone.`,
  created_at: day(-1),
  disclaimer: MOCK_LEGAL_LABELS.disclaimer,
};

const ok = (body: unknown, status = 200): MockResponse => ({ status, body });
const noContent = (): MockResponse => ({ status: 204, body: null });
const err = (status: number, code: string, message: string): MockResponse => ({
  status,
  body: { error: { code, message, details: {}, request_id: "mock" } },
});

function parseBody(raw?: BodyInit | null): Record<string, unknown> {
  if (typeof raw !== "string" || !raw) return {};
  try {
    return JSON.parse(raw) as Record<string, unknown>;
  } catch {
    return {};
  }
}

const audit = (seq: number, action: string, target: string | null, tid: string | null) => ({
  seq,
  ts: day(-seq / 10),
  actor_id: null,
  actor_role: "admin",
  action,
  target_type: target,
  target_id: tid,
  data: {},
});

function mockStatement(c: MockContractState, party: Party) {
  const paid = c.phases.filter((p) => p.status === "paid");
  const releases = c.milestones.flatMap((x) => (x.release ? [{ ...x.release, seq: x.seq, at: x.decided_at ?? day(0) }] : []));
  const sum = (values: number[]) => values.reduce((a, b) => a + b, 0);
  const investor = party === "investor";
  return {
    contract_id: c.detail.id,
    currency: "USD",
    status: c.detail.status,
    generated_at: new Date().toISOString(),
    funded_minor: sum(paid.map((p) => p.amount_minor)),
    held_balance_minor: c.held.balance_minor,
    released_gross_minor: sum(releases.map((r) => r.gross_minor)),
    fees: { investor_minor: investor ? sum(paid.map((p) => p.investor_fee_minor)) : null, founder_minor: sum(releases.map((r) => r.fee_minor)), investor_refunded_minor: investor ? 0 : null },
    paid_out_minor: sum(releases.map((r) => r.net_minor)),
    refunded_minor: 0,
    distributions_minor: 0,
    entries: page([
      ...releases.map((r) => ({ entry_id: r.id, kind: "release", created_at: r.at, amount_minor: -r.gross_minor, ref_type: "release", ref_id: r.id, label: `Milestone ${r.seq} release` })).reverse(),
      ...paid.map((p) => ({ entry_id: `pay-${p.seq}`, kind: "payment", created_at: p.paid_at ?? day(0), amount_minor: p.amount_minor, ref_type: "payment", ref_id: null, label: `Payment ${p.seq} received` })).reverse(),
    ]),
    final: false,
  };
}

export function handleMockRequest(
  state: MockState,
  method: string,
  path: string,
  searchParams: URLSearchParams,
  rawBody?: BodyInit | null,
): MockResponse {
  const m = method.toUpperCase();
  const body = parseBody(rawBody);
  const party: Party = state.role === "founder" ? "founder" : "investor";
  const seg = path.split("/").filter(Boolean);

  // Mock upload & file serving callbacks
  if (m === "POST" && seg[0] === "mock-upload") return ok({ ok: true });
  if (m === "GET" && seg[0] === "mock-files") return ok({ url: MOCK_IMAGE_DATA_URL, filename: seg[1] ?? "document.pdf" });

  // Auth & social callbacks
  if (m === "POST" && path === "/auth/token/refresh") {
    return ok({ access_token: "mock-token", token_type: "Bearer", expires_in: 900, user: meFor(state.role) });
  }
  if (m === "GET" && path === "/auth/me") return ok(meFor(state.role));
  if (m === "POST" && path === "/auth/logout") return noContent();
  if (m === "POST" && path === "/auth/login") {
    return ok({ access_token: "mock-token", token_type: "Bearer", expires_in: 900, user: meFor(state.role) });
  }
  if (m === "POST" && path === "/auth/login/mfa") {
    return ok({ access_token: "mock-token", token_type: "Bearer", expires_in: 900, user: meFor("admin") });
  }
  if (m === "POST" && path === "/auth/register") return ok({ message: "Verification email sent." }, 201);
  if (m === "POST" && path === "/auth/verify-email") return ok({ user: meFor(state.role) });
  if (m === "POST" && path === "/auth/verify-email/resend") return ok({ message: "Verification email sent." });
  if (m === "POST" && path === "/auth/password/reset") return ok({ message: "Password reset email sent." });
  if (m === "POST" && path === "/auth/password/reset/confirm") return ok({ message: "Password updated." });
  if (m === "POST" && seg[0] === "auth" && seg[1] === "social" && seg.length === 3) {
    if (seg[2] === "complete-role") {
      return ok({ access_token: "mock-token", token_type: "Bearer", expires_in: 900, user: meFor(state.role) });
    }
    return ok({ access_token: "mock-token", token_type: "Bearer", expires_in: 900, user: meFor(state.role) });
  }
  if (m === "POST" && path === "/onboarding/role") {
    const nextRole = (body.role as MockRole) || "founder";
    state.role = nextRole;
    return ok(meFor(nextRole));
  }

  // Platform config & notifications
  if (m === "GET" && path === "/config") {
    return ok({
      product_name: "CrowdRaise",
      api_version: "v1",
      provider_modes: { oauth_google: "fake", oauth_linkedin: "fake" },
      payment_provider: "fake",
      support_email: "support@crowdraise.app",
      features: { ai_budget_level: "normal", ai_paused_until: null, social_providers: ["google", "linkedin"] },
      texts: {
        ai_generated_label: "AI-generated — assistance only, not financial/legal advice",
        ai_info_disclaimer: "AI output is informational only and is not investment advice.",
        legal_disclaimer: "This is an informational draft, not legal advice.",
      },
    });
  }
  if (m === "GET" && path === "/notifications/unread-count") {
    return ok({ count: state.notifications.filter((n) => !n.read_at).length });
  }
  if (m === "GET" && path === "/notifications") {
    const unreadOnly = searchParams.get("unread") === "true";
    const items = unreadOnly ? state.notifications.filter((n) => !n.read_at) : state.notifications;
    return ok(page(items));
  }
  if (m === "POST" && path === "/notifications/read-all") {
    let updated = 0;
    const now = new Date().toISOString();
    state.notifications.forEach((n) => {
      if (!n.read_at) {
        n.read_at = now;
        updated += 1;
      }
    });
    return ok({ updated });
  }
  if (m === "POST" && seg[0] === "notifications" && seg[2] === "read" && seg.length === 3) {
    const item = state.notifications.find((n) => n.id === seg[1]);
    if (!item) return err(404, "not_found", "Notification not found.");
    item.read_at = item.read_at ?? new Date().toISOString();
    return ok(item);
  }
  if (m === "GET" && path === "/notifications/preferences") {
    return ok({ preferences: state.notificationPreferences });
  }
  if (m === "PUT" && path === "/notifications/preferences") {
    const incoming = (body.preferences as Array<{ event_type: string; in_app: boolean; email: boolean; push: boolean }>) ?? [];
    for (const row of incoming) {
      const target = state.notificationPreferences.find((p) => p.event_type === row.event_type);
      if (target && !target.mandatory) {
        target.in_app = row.in_app;
        target.email = row.email;
        target.push = row.push;
      }
    }
    return ok({ preferences: state.notificationPreferences });
  }

  // Dashboards
  if (m === "GET" && path === "/dashboards/founder") {
    const startups = Object.values(state.startups).map((s) => ({
      id: s.startup.id,
      name: s.startup.name,
      slug: s.startup.slug,
      tagline: s.startup.tagline,
      industry: s.startup.industry,
      stage: s.startup.stage,
      status: s.startup.status,
      currency: "USD",
      equity_offered_pct: s.startup.equity_offered_pct,
      funding_ask_minor: s.startup.funding_ask_minor,
      raised_minor: 95000000,
      held_minor: 47500000,
      released_minor: 20000000,
      funding_progress_pct: "11.88",
      committed_minor: 95000000,
      committed_investors: 2,
      round: { round_type: "Series A", opens_on: null, closes_on: null, days_remaining: 30, is_active: true },
      pitch_views: { views: 120, unique_viewers: 40, window_days: 180 },
      live_demo_url: s.startup.live_demo_url,
      offers: [{ deal_id: "d1", investor: { id: "u2", short_name: "Marcus V." }, status: "open", updated_at: day(-1) }],
      offers_total: 1,
    }));
    return ok({
      as_of: NOW,
      metrics: {
        total_raised: { USD: 95000000 },
        held_balance: { USD: 47500000 },
        released: { USD: 20000000 },
        fees_deducted: {},
        refunded: {},
        committed: { USD: 95000000 },
        active_contracts: Object.keys(state.contracts).length,
        active_investors: 2,
        pending_offers: 3,
        deals: { open: 2, summary_pending: 1, agreed: 1, contracting: 1 },
        pitch_views: null,
      },
      startups: startups.slice(0, 1),
      contracts: [
        {
          id: CID,
          startup: { id: "s1", name: "LedgerMesh AI" },
          investor: { id: "u2", full_name: "Marcus Vance" },
          status: state.contracts[CID]?.detail.status ?? "ACTIVE",
          on_hold: state.contracts[CID]?.detail.on_hold ?? false,
          amount_minor: 95000000,
          currency: "USD",
          funded_minor: 95000000,
          held_minor: 47500000,
          released_minor: 20000000,
          current_milestone: { id: "m2", seq: 2, title: "SOC 2 audit", status: "submitted", due_at: day(2), overdue: false },
          next_deadline: { kind: "milestone", ref_id: "m2", seq: 2, due_at: day(2), overdue: false },
        },
      ],
      milestones_timeline: [
        { id: "m2", contract_id: CID, startup_id: "s1", seq: 2, title: "SOC 2 audit", due_at: day(2), status: "submitted", release_amount_minor: 47500000, currency: "USD", overdue: false },
      ],
      funding_series: [
        { date: "2026-08-01", currency: "USD", amount_minor: 10000000 },
        { date: "2026-09-01", currency: "USD", amount_minor: 25000000 },
        { date: "2026-10-01", currency: "USD", amount_minor: 35000000 },
        { date: "2026-11-01", currency: "USD", amount_minor: 15000000 },
        { date: "2026-12-01", currency: "USD", amount_minor: 10000000 },
      ],
      activity: [{ kind: "contract.state", text: "Your contract with Marcus V. for LedgerMesh AI is now active.", at: day(-1), link: `/contracts/${CID}` }],
    });
  }

  if (m === "GET" && path === "/dashboards/investor") {
    return ok({
      as_of: NOW,
      metrics: {
        deployed: { USD: 95000000 },
        released: { USD: 20000000 },
        held_balance: { USD: 72500000 },
        fees_paid: { USD: 950000 },
        refunded: {},
        total_returns: {},
        roi_pct: { USD: "0.00" },
        committed: { USD: 145000000 },
        startups_count: 2,
        active_contracts: 2,
        deals: { open: 2, summary_pending: 0, agreed: 1, contracting: 0 },
        active_deals: 3,
        awaiting_my_review: 1,
      },
      portfolio_health: { worst: "at_risk", counts: { on_track: 1, at_risk: 1, off_track: 0, unknown: 0 } },
      investments: [
        {
          contract_id: CID,
          startup: { id: "s1", name: "LedgerMesh AI", slug: "ledgermesh-ai", industry: "fintech", stage: "series_a" },
          status: state.contracts[CID]?.detail.status ?? "ACTIVE",
          on_hold: false,
          currency: "USD",
          amount_minor: 70000000,
          deployed_minor: 47500000,
          held_minor: 47500000,
          released_minor: 0,
          fees_paid_minor: 475000,
          refunded_minor: 0,
          returns_minor: 0,
          next_milestone: null,
          next_deadline: { kind: "phase", ref_id: "p2", seq: 2, due_at: day(6), overdue: false },
          last_distribution: null,
          indicator: "on_track",
        },
        {
          contract_id: CID2,
          startup: { id: "s2", name: "Helios Robotics", slug: "helios-robotics", industry: "cleantech", stage: "growth" },
          status: state.contracts[CID2]?.detail.status ?? "AWAITING_FUNDING",
          on_hold: false,
          currency: "USD",
          amount_minor: 75000000,
          deployed_minor: 22500000,
          held_minor: 47500000,
          released_minor: 0,
          fees_paid_minor: 475000,
          refunded_minor: 0,
          returns_minor: 0,
          next_milestone: null,
          next_deadline: { kind: "phase", ref_id: "p2", seq: 2, due_at: day(6), overdue: false },
          last_distribution: null,
          indicator: "at_risk",
        },
      ],
    });
  }

  // Public founder profile
  if (m === "GET" && seg[0] === "users" && seg[2] === "profile" && seg.length === 3) {
    const startups = Object.values(state.startups).map((s) => ({
      id: s.startup.id,
      name: s.startup.name,
      tagline: s.startup.tagline,
      industry: s.startup.industry,
      stage: s.startup.stage,
      status: s.startup.status,
      funding_ask_minor: s.startup.funding_ask_minor,
      currency: s.startup.currency,
      equity_offered_pct: s.startup.equity_offered_pct,
      has_live_poc: Boolean(s.poc?.status === "live"),
      published_at: s.startup.published_at,
    }));
    return ok({
      id: seg[1],
      full_name: NAMES.founder,
      role: "founder",
      country: "US",
      state: "CA",
      headline: state.profile.profile.headline ?? "Founder & CEO",
      background: state.profile.profile.background ?? "",
      skills: state.profile.profile.skills ?? [],
      education: state.profile.profile.education ?? [],
      startup_history: state.profile.profile.startup_history ?? [],
      links: state.profile.profile.links ?? {},
      startups,
    });
  }

  // Mentor. Answers come as plain JSON here; the real API streams them.
  if (seg[0] === "mentor" && seg[1]) {
    if (!state.startups[seg[1]]) return err(404, "not_found", "Not found.");
    const mentor = (state.mentor[seg[1]] ??= { messages: [], items: [] });
    if (m === "GET" && seg[2] === "history") return ok(page(mentor.messages));
    if (m === "GET" && seg[2] === "action-items") return ok(page([...mentor.items]));
    if (m === "PATCH" && seg[2] === "action-items") {
      const index = mentor.items.findIndex((i) => i.id === seg[3]);
      const item = mentor.items[index];
      if (!item) return err(404, "not_found", "Not found.");
      const status = body.status as ItemStatus;
      if (item.status !== "open" && status !== "open" && status !== item.status) return err(409, "illegal_transition", "Reopen the item first.");
      const now = new Date().toISOString();
      const updated = { ...item, status, status_changed_at: now, completed_at: status === "done" ? now : null, age_days: status === "open" ? 0 : null };
      mentor.items[index] = updated;
      return ok(updated);
    }
    if (m === "POST" && seg[2] === "messages") {
      const n = mentor.messages.length + 1;
      const now = new Date().toISOString();
      const text = "Write down one number that shows whether you are moving";
      const outcome = "1 metric with a weekly target";
      const known = mentor.items.find((i) => i.status === "open" && i.text === text);
      const itemId = known?.id ?? `mi-${n}`;
      const base: MentorMessage = { id: `mu-${n}`, role: "user", content: String(body.content), steps: [], route: null, confidence: null, citations: [], ai_generated: false, ai_model: "", ai_prompt_version: "", advisory_scope: null, created_at: now };
      const message: MentorMessage = { ...base, id: `ma-${n}`, role: "assistant", content: "Pick one goal for the month and say no to the rest. A single number you check every week keeps the team honest.", steps: [{ text, measurable_outcome: outcome, item_id: itemId, linked_existing: !!known }], route: "none", confidence: 0, ai_generated: true, ai_model: "mock", ai_prompt_version: "mentor_answer@v3", advisory_scope: "information_only" };
      if (!known) mentor.items = [{ id: itemId, text, measurable_outcome: outcome, status: "open", source_message: message.id, completed_at: null, created_at: now, status_changed_at: null, age_days: 0 }, ...mentor.items];
      mentor.messages = [message, base, ...mentor.messages];
      return ok({ user_message: base, message }, 201);
    }
  }

  // Knowledge base (admin)
  if (seg[0] === "admin" && seg[1] === "kb") {
    if (m === "GET") return ok(page(state.knowledge.filter((d) => (!searchParams.get("status") || d.status === searchParams.get("status")) && (!searchParams.get("topic") || d.topic === searchParams.get("topic")))));
    if (m === "POST") {
      const now = new Date().toISOString();
      const row: KnowledgeDoc = { id: `kb-${Date.now()}`, title: String(body.title), source: String(body.source), topic: body.topic as KnowledgeDoc["topic"], status: "indexed", failure_code: null, chunk_count: 3, curated: false, created_by: { id: "mock-admin", full_name: NAMES.admin }, created_at: now, indexed_at: now };
      state.knowledge = [row, ...state.knowledge];
      return ok(row, 201);
    }
    if (m === "DELETE") {
      state.knowledge = state.knowledge.filter((d) => d.id !== seg[3]);
      return noContent();
    }
  }

  // Matching / Discovery
  if (m === "GET" && path === "/matching/feed") {
    const excludeEngaged = searchParams.get("exclude_engaged") === "true";
    const engagedIds = new Set(Object.values(state.deals).map((d) => d.detail.startup.id));
    const scores: Record<string, number> = { s1: 90, s2: 72, s3: 48 };
    const results = Object.values(state.startups)
      .filter((s) => !excludeEngaged || !engagedIds.has(s.startup.id))
      .map((s) => {
        const score = scores[s.startup.id] ?? 65;
        return {
          startup_id: s.startup.id,
          name: s.startup.name,
          tagline: s.startup.tagline,
          industry: s.startup.industry,
          stage: s.startup.stage,
          funding_ask_minor: s.startup.funding_ask_minor,
          currency: s.startup.currency,
          equity_offered_pct: s.startup.equity_offered_pct,
          score,
          match_pct: score,
          has_live_poc: Boolean(s.poc),
          published_at: s.startup.published_at,
        };
      });
    return ok({
      results,
      next_cursor: null,
      meta: {
        disclaimer: "Match % reflects your stated preferences only. It is not investment advice.",
        advisory_scope: "information_only",
        ai_generated: false,
        profile_completeness_pct: state.matchingPreferences.profile_completeness_pct,
        profile_complete: state.matchingPreferences.profile_complete,
        scores_refreshing: false,
        accreditation_status: "none",
      },
    });
  }
  if (m === "GET" && path === "/matching/preferences") return ok(state.matchingPreferences);
  if (m === "PUT" && path === "/matching/preferences") {
    state.matchingPreferences = {
      ...state.matchingPreferences,
      ...(body as Partial<typeof state.matchingPreferences>),
      profile_completeness_pct: 100,
      profile_complete: true,
      missing_fields: [],
    };
    return ok(state.matchingPreferences);
  }

  // Onboarding & Files
  if (m === "GET" && path === "/onboarding/state") return ok(state.wizard);
  if (m === "GET" && path === "/onboarding/profile") return ok(state.profile);
  if (m === "PATCH" && path === "/onboarding/profile") {
    state.profile = {
      ...state.profile,
      profile: { ...state.profile.profile, ...(body as ProfileValues) },
      completeness_pct: 100,
      missing_fields: [],
    };
    return ok(state.profile);
  }
  if (m === "POST" && seg[0] === "onboarding" && seg[1] === "steps" && seg[3] === "complete" && seg.length === 4) {
    const key = seg[2] as OnboardingStepKey;
    state.wizard.steps = state.wizard.steps.map((s) => (s.key === key ? { ...s, status: "completed" } : s));
    return ok(state.wizard);
  }
  if (m === "GET" && path === "/onboarding/eligibility") return ok(state.eligibility);
  if (m === "POST" && path === "/onboarding/documents") {
    const id = `doc-${Date.now()}`;
    state.documents[id] = {
      id,
      kind: (body.kind as DocKind) ?? "cv",
      filename: String(body.filename ?? "upload.pdf"),
      mime: String(body.mime ?? "application/pdf"),
      size: Number(body.size ?? 1024),
      upload_status: "presigned",
      scan_status: "pending",
    };
    return ok({ document_id: id, upload_url: `/api/v1/mock-upload/${id}`, fields: {}, expires_at: day(1) }, 201);
  }
  if (m === "POST" && seg[0] === "onboarding" && seg[1] === "documents" && seg[3] === "complete" && seg.length === 4) {
    const doc = state.documents[seg[2]] ?? {
      id: seg[2],
      kind: "cv" as DocKind,
      filename: "upload.pdf",
      mime: "application/pdf",
      size: 1024,
      upload_status: "uploaded" as const,
      scan_status: "clean" as const,
    };
    doc.upload_status = "uploaded";
    doc.scan_status = "clean";
    state.documents[seg[2]] = doc;
    return ok(doc);
  }
  if (m === "POST" && path === "/files/presign") return handleMockRequest(state, "POST", "/onboarding/documents", searchParams, rawBody);
  if (m === "POST" && seg[0] === "files" && seg[2] === "complete") return handleMockRequest(state, "POST", `/onboarding/documents/${seg[1]}/complete`, searchParams);
  if (m === "GET" && seg[0] === "files" && seg.length === 2) {
    const doc = state.documents[seg[1]] ?? {
      id: seg[1],
      kind: "cv" as DocKind,
      filename: "document.pdf",
      mime: "application/pdf",
      size: 1024,
      upload_status: "uploaded" as const,
      scan_status: "clean" as const,
    };
    return ok(doc);
  }
  if (m === "POST" && seg[0] === "onboarding" && seg[1] === "documents" && seg[3] === "cv-map" && seg.length === 4) {
    const cvId = `cv-${Date.now()}`;
    state.cvExtractions[cvId] = {
      id: cvId,
      document_id: seg[2],
      status: "extracted",
      error_code: null,
      truncated: false,
      suggested_fields: {
        headline: "Founder & Systems Architect",
        skills: ["Fintech", "Distributed Systems", "Compliance"],
      },
      diff: {
        headline: { current: state.profile.profile.headline ?? "", suggested: "Founder & Systems Architect" },
      },
      ai_generated: true,
    };
    return ok({ cv_extraction_id: cvId, job_id: `job-${cvId}`, status: "extracted" }, 202);
  }
  if (m === "GET" && seg[0] === "onboarding" && seg[1] === "cv" && seg.length === 3) {
    const cv = state.cvExtractions[seg[2]];
    if (!cv) return err(404, "not_found", "CV extraction not found.");
    return ok(cv);
  }
  if (m === "POST" && seg[0] === "onboarding" && seg[1] === "cv" && seg[3] === "apply" && seg.length === 4) {
    const cv = state.cvExtractions[seg[2]];
    if (cv) cv.status = "applied";
    const accepted = (body.accepted as ProfileValues) ?? {};
    state.profile = { ...state.profile, profile: { ...state.profile.profile, ...accepted } };
    return ok(state.profile);
  }
  if (m === "POST" && path === "/onboarding/verification") {
    state.verificationCase = {
      id: "vc-mock-1",
      status: "approved",
      attempt: state.verificationCase.attempt + 1,
      id_document_type: (body.id_document_type as IdType) ?? "passport",
      reason: "",
      requested_documents: [],
      submitted_at: new Date().toISOString(),
      decided_at: new Date().toISOString(),
      pending_notice_sent: false,
    };
    state.wizard.steps = state.wizard.steps.map((s) => (s.key === "identity" ? { ...s, status: "completed" } : s));
    return ok(state.verificationCase, 201);
  }
  if (m === "GET" && path === "/onboarding/verification") return ok(state.verificationCase);

  // Admin endpoints
  if (m === "GET" && path === "/admin/verifications") {
    const status = searchParams.get("status");
    const items = Object.values(state.adminVerifications)
      .map((v) => v.list)
      .filter((v) => !status || v.status === status);
    return ok(page(items));
  }
  if (m === "GET" && seg[0] === "admin" && seg[1] === "verifications" && seg.length === 3) {
    const item = state.adminVerifications[seg[2]];
    if (!item) return err(404, "not_found", "Verification case not found.");
    return ok(item.detail);
  }
  if (m === "GET" && seg[0] === "admin" && seg[1] === "verifications" && seg[3] === "documents" && seg.length === 5) {
    if (!state.adminVerifications[seg[2]]) return err(404, "not_found", "Verification case not found.");
    return ok({ url: MOCK_IMAGE_DATA_URL, expires_at: day(1) });
  }
  if (m === "POST" && seg[0] === "admin" && seg[1] === "verifications" && seg[3] === "decision" && seg.length === 4) {
    const item = state.adminVerifications[seg[2]];
    if (!item) return err(404, "not_found", "Verification case not found.");
    const decision = String(body.decision ?? "approve");
    const nextStatus = decision === "approve" ? "approved" : decision === "reject" ? "rejected" : "document_requested";
    item.list.status = nextStatus;
    item.detail.status = nextStatus;
    item.detail.reason = String(body.reason ?? "");
    item.detail.decided_at = new Date().toISOString();
    item.detail.reviewer = { id: "mock-admin" };
    return ok(item.detail);
  }
  if (m === "GET" && path === "/admin/audit") {
    return ok(page([audit(8842, "contract.hold_placed", "contract", CID), audit(8841, "payment.failed", "payment", null), audit(8839, "kyc.verified", "user", null)]));
  }
  if (m === "GET" && path === "/admin/audit/verify") return ok({ valid: true, checked: 8842, first_invalid_seq: null });

  // Artifacts global endpoints
  if (m === "GET" && seg[0] === "artifacts" && seg[2] === "download" && seg.length === 3) {
    return ok({ url: `/api/v1/mock-files/artifact-${seg[1]}.pdf`, expires_at: day(1) });
  }
  if (m === "POST" && seg[0] === "artifacts" && seg[2] === "recheck" && seg.length === 3) {
    return ok({ quality: { status: "passed", weighted: 93, scores: { clarity: 94, completeness: 92 } } });
  }

  // Integrations
  if (m === "GET" && path === "/integrations/connections") {
    const sid = searchParams.get("startup_id");
    const all = Object.values(state.startups).flatMap((s) => s.integrations);
    return ok(page(sid ? all.filter((i) => i.startup_id === sid) : all));
  }
  if (m === "POST" && path === "/integrations/oauth/start") {
    const provider = (body.provider as Provider) ?? "jira";
    const startupId = String(body.startup_id ?? "s1");
    const st = state.startups[startupId];
    if (st && !st.integrations.some((i) => i.provider === provider)) {
      const id = `int-${startupId}-${provider}`;
      st.integrations.push({
        id,
        startup_id: startupId,
        provider,
        status: "connected",
        account_name: `${st.startup.name} ${provider === "jira" ? "Engineering" : "Workspace"}`,
        account_ref: `${provider}-01`,
        scopes: ["read"],
        resources: [{ id: "res-1", name: "Roadmap", type: provider === "jira" ? "project" : "database" }],
        last_synced_at: new Date().toISOString(),
        last_error: "",
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      });
      st.progress.connections[provider] = id;
    }
    return ok({ authorize_url: `/startups/${startupId}/integrations/callback?provider=${provider}&status=connected` });
  }
  if (seg[0] === "integrations" && seg[1] === "connections" && seg.length >= 3) {
    const intId = seg[2];
    const owner = Object.values(state.startups).find((s) => s.integrations.some((i) => i.id === intId));
    const conn = owner?.integrations.find((i) => i.id === intId);
    if (!conn || !owner) return err(404, "not_found", "Integration connection not found.");
    if (m === "GET" && seg[3] === "resources") {
      const resources: IntegrationResource[] = [
        { id: "proj-1", name: "Core Platform", type: "project", selected: conn.resources.some((r) => r.id === "proj-1") },
        { id: "proj-2", name: "Customer Onboarding", type: "project", selected: conn.resources.some((r) => r.id === "proj-2") },
      ];
      return ok(page(resources));
    }
    if (m === "PUT" && seg[3] === "resources") {
      const ids = (body.resource_ids as string[]) ?? [];
      conn.resources = ids.map((id) => ({ id, name: id === "proj-2" ? "Customer Onboarding" : "Core Platform", type: "project" }));
      return ok(conn);
    }
    if (m === "POST" && seg[3] === "sync") {
      conn.last_synced_at = new Date().toISOString();
      return ok({ status: "synced" });
    }
    if (m === "DELETE" && seg.length === 3) {
      owner.integrations = owner.integrations.filter((i) => i.id !== intId);
      owner.progress.connections[conn.provider] = null;
      return noContent();
    }
  }

  // Startups & Pitch & Artifacts & Startup-scoped PoC / Progress / Members
  if (m === "GET" && path === "/startups") {
    return ok(page(Object.values(state.startups).map((s) => s.startup)));
  }
  if (m === "POST" && path === "/startups") {
    const id = `s-${Date.now()}`;
    const name = String(body.name ?? "Untitled Startup");
    const slug = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || id;
    const now = new Date().toISOString();
    state.startups[id] = {
      startup: {
        id,
        name,
        slug,
        tagline: String(body.tagline ?? ""),
        industry: String(body.industry ?? "fintech"),
        stage: String(body.stage ?? "mvp"),
        status: "draft",
        funding_ask_minor: 50000000,
        currency: "USD",
        equity_offered_pct: "10.00",
        live_demo_url: null,
        moderation_state: "pending",
        published_at: null,
        version: 1,
        created_at: now,
        updated_at: now,
        is_owner: true,
        progress_pct: 10,
        next_action: "continue_pitch",
        issuer: null,
        form_d: null,
      },
      pitch: {
        startup_id: id,
        steps: [
          { key: "problem", title: "Problem", status: "current", followups: 0, forced: false, can_force_complete: true },
          { key: "solution", title: "Solution", status: "pending", followups: 0, forced: false, can_force_complete: false },
          { key: "target_users", title: "Target users", status: "pending", followups: 0, forced: false, can_force_complete: false },
          { key: "market", title: "Market", status: "pending", followups: 0, forced: false, can_force_complete: false },
          { key: "revenue_model", title: "Revenue model", status: "pending", followups: 0, forced: false, can_force_complete: false },
          { key: "technology", title: "Technology", status: "pending", followups: 0, forced: false, can_force_complete: false },
          { key: "team", title: "Team", status: "pending", followups: 0, forced: false, can_force_complete: false },
          { key: "funding_ask", title: "Funding ask", status: "pending", followups: 0, forced: false, can_force_complete: false },
          { key: "equity_offered", title: "Equity offered", status: "pending", followups: 0, forced: false, can_force_complete: false },
        ],
        answers: {},
        transcript: [{ role: "assistant", content: `Welcome! Let's build the pitch for ${name}. What problem are you solving?`, step: "problem", ts: now }],
        progress_pct: 0,
        current_step: "problem",
        completed_at: null,
        ai_generated: true,
      },
      artifacts: {
        kinds: {
          feasibility: { latest: null, history: [] },
          deck: { latest: null, history: [] },
          proposal: { latest: null, history: [] },
          summary: { latest: null, history: [] },
        },
        context_version: 1,
        generating: false,
        all_ready: false,
      },
      poc: null,
      pocVersions: [],
      members: [{ user_id: "mock-founder", full_name: NAMES.founder, role: "owner", joined_at: now, email: "founder@demo.crowdraise.app" }],
      integrations: [],
      progress: {
        startup_id: id,
        jira: null,
        notion: null,
        indicator: "unknown",
        fetched_at: null,
        stale: false,
        connections: { jira: null, notion: null },
      },
    };
    return ok(state.startups[id].startup, 201);
  }

  const dist = handleDistributions(state.dist, state.role, m, seg, body);
  if (dist) return dist;

  if (seg[0] === "startups" && seg.length >= 2) {
    const sid = seg[1];
    const st = state.startups[sid];
    if (!st) return err(404, "not_found", "Startup not found.");

    if (seg.length === 2) {
      if (m === "GET") return ok(st.startup);
      if (m === "PATCH") {
        st.startup = {
          ...st.startup,
          name: (body.name as string) ?? st.startup.name,
          tagline: (body.tagline as string) ?? st.startup.tagline,
          industry: (body.industry as string) ?? st.startup.industry,
          stage: (body.stage as string) ?? st.startup.stage,
          version: st.startup.version + 1,
          updated_at: new Date().toISOString(),
        };
        return ok(st.startup);
      }
      if (m === "DELETE") {
        delete state.startups[sid];
        return noContent();
      }
    }

    if (seg[2] === "public" && m === "GET") {
      return ok({
        preview: false,
        startup: {
          id: st.startup.id,
          name: st.startup.name,
          slug: st.startup.slug,
          tagline: st.startup.tagline,
          industry: st.startup.industry,
          stage: st.startup.stage,
          status: st.startup.status,
          funding_ask_minor: st.startup.funding_ask_minor,
          currency: st.startup.currency,
          equity_offered_pct: st.startup.equity_offered_pct,
          published_at: st.startup.published_at,
          live_demo_url: st.startup.live_demo_url,
          owner: { id: "u1", display_name: NAMES.founder, headline: state.profile.profile.headline, links: state.profile.profile.links },
        },
        pitch: {
          steps: st.pitch.steps
            .filter((p) => st.pitch.answers[p.key])
            .map((p) => ({
              key: p.key,
              title: p.title,
              text: st.pitch.answers[p.key]?.text ?? "",
              structured: st.pitch.answers[p.key]?.structured ?? null,
            })),
        },
        documents: Object.entries(st.artifacts.kinds)
          .filter(([, v]) => v.latest)
          .map(([kind, v]) => ({
            id: v.latest!.id,
            kind,
            version: v.latest!.version,
            format: v.latest!.format,
            created_at: v.latest!.created_at,
          })),
        ai_analysis: {
          score: 86,
          verdict: "Strong technical moat with clear enterprise treasury demand.",
          highlights: [
            { type: "strength", text: "Deterministic settlement architecture with clear unit economics." },
            { type: "concern", text: "Enterprise sales cycles may extend initial milestone timelines." },
          ],
          advisory_scope: "information_only",
        },
        poc_url: st.startup.live_demo_url,
        ai_generated: true,
      });
    }

    if (seg[2] === "pitch") {
      if (m === "GET" && seg.length === 3) return ok(st.pitch);
      if (m === "POST" && seg.length === 3) {
        const step = (body.step as PitchStepKey) ?? st.pitch.current_step ?? "problem";
        const msg = String(body.message ?? "");
        const now = new Date().toISOString();
        st.pitch.transcript.push({ role: "founder", content: msg, step, ts: now, sufficient: true });
        st.pitch.answers[step] = { text: msg, structured: null };
        const idx = st.pitch.steps.findIndex((s) => s.key === step);
        if (idx >= 0) st.pitch.steps[idx].status = "completed";
        const next = st.pitch.steps.find((s) => s.status !== "completed")?.key ?? null;
        if (next) {
          const nextIdx = st.pitch.steps.findIndex((s) => s.key === next);
          st.pitch.steps[nextIdx].status = "current";
        }
        st.pitch.current_step = next;
        const done = st.pitch.steps.filter((s) => s.status === "completed").length;
        st.pitch.progress_pct = Math.round((done / st.pitch.steps.length) * 100);
        const reply = next ? `Got it! Now let's cover ${next.replace("_", " ")}.` : "Your pitch is complete! You can generate your documents now.";
        st.pitch.transcript.push({ role: "assistant", content: reply, step: next ?? step, ts: now });
        return ok({
          step,
          reply,
          step_status: "completed",
          sufficient: true,
          structured_answer: null,
          progress_pct: st.pitch.progress_pct,
          next_step: next,
          followups: 0,
          can_force_complete: false,
        });
      }
      if (seg[3] === "steps" && seg.length >= 5) {
        const key = seg[4] as PitchStepKey;
        if (m === "PATCH" && seg.length === 5) {
          st.pitch.answers[key] = {
            text: (body.text as string) ?? st.pitch.answers[key]?.text ?? "",
            structured: (body.structured as Record<string, unknown>) ?? st.pitch.answers[key]?.structured ?? null,
          };
          st.pitch.steps = st.pitch.steps.map((s) => (s.key === key ? { ...s, status: "completed" } : s));
          return ok(st.pitch);
        }
        if (m === "POST" && seg[5] === "force-complete") {
          st.pitch.steps = st.pitch.steps.map((s) => (s.key === key ? { ...s, status: "completed", forced: true } : s));
          return ok(st.pitch);
        }
      }
    }

    if (seg[2] === "artifacts") {
      if (m === "GET" && seg.length === 3) return ok(st.artifacts);
      if (m === "POST" && seg.length === 4) {
        const kind = seg[3] as ArtifactKind;
        const item = {
          id: `${sid}-${kind}-${Date.now()}`,
          version: (st.artifacts.kinds[kind]?.latest?.version ?? 0) + 1,
          status: "ready" as const,
          context_version: st.artifacts.context_version,
          format: kind === "deck" ? "pptx" : "pdf",
          stale: false,
          ai_generated: true as const,
          ai_model: "mock-llm",
          created_at: new Date().toISOString(),
          quality: { status: "passed" as const, weighted: 92, scores: { clarity: 92, completeness: 92 } },
        };
        st.artifacts.kinds[kind] = { latest: item, history: [item, ...(st.artifacts.kinds[kind]?.history ?? [])] };
        return ok({ job_id: `job-${item.id}`, artifact_id: item.id }, 202);
      }
    }

    if (seg[2] === "generate" && m === "POST") {
      (["feasibility", "deck", "proposal", "summary"] as ArtifactKind[]).forEach((kind) => {
        if (!st.artifacts.kinds[kind].latest) {
          const item = {
            id: `${sid}-${kind}-1`,
            version: 1,
            status: "ready" as const,
            context_version: st.artifacts.context_version,
            format: kind === "deck" ? "pptx" : "pdf",
            stale: false,
            ai_generated: true as const,
            ai_model: "mock-llm",
            created_at: new Date().toISOString(),
            quality: { status: "passed" as const, weighted: 90, scores: { clarity: 90, completeness: 90 } },
          };
          st.artifacts.kinds[kind] = { latest: item, history: [item] };
        }
      });
      st.artifacts.all_ready = true;
      return ok({ jobs: [] }, 202);
    }

    if (seg[2] === "publish" && m === "POST") {
      st.startup.status = "published";
      st.startup.published_at = st.startup.published_at ?? new Date().toISOString();
      return ok(st.startup);
    }
    if (seg[2] === "issuer") {
      if (m === "PATCH" && seg.length === 3) {
        st.startup.issuer = {
          legal_entity_name: (body.legal_entity_name as string) ?? st.startup.issuer?.legal_entity_name ?? null,
          entity_state: (body.entity_state as string) ?? st.startup.issuer?.entity_state ?? null,
          ein_masked: "**-***4567",
          ein_last4_set: true,
        };
        return ok(st.startup);
      }
      if (m === "GET" && seg[3] === "ein") return ok({ ein: "84-1234567" });
    }
    if (seg[2] === "form-d" && m === "POST") {
      st.startup.form_d = { due_at: day(20), reference: String(body.reference ?? "FORMD-2026"), filed_at: String(body.filed_at ?? NOW) };
      return ok(st.startup);
    }

    if (seg[2] === "poc") {
      if (m === "GET") return ok({ poc: st.poc });
      if (m === "POST") {
        const pocId = st.poc?.poc_id ?? `poc-${sid}`;
        const v1: VersionDetail = {
          version: 1,
          parent_version: null,
          edit_source: "generation",
          ai_generated: true,
          created_by_name: null,
          created_at: new Date().toISOString(),
          check_status: "pass",
          is_live: false,
          ai_model: "mock",
          ai_prompt_version: "1",
          patch: null,
          check_report: null,
          spec: {
            branding: {
              product_name: st.startup.name,
              tagline: st.startup.tagline,
              colors: { primary: "#174a80", secondary: "#2878d0", background: "#ffffff", text: "#172b45" },
            },
            pages: [{ title: "Overview" }],
          },
        };
        st.poc = {
          poc_id: pocId,
          status: "draft",
          template: "saas_dashboard",
          tier: "default",
          live_version: null,
          latest_version: 1,
          version_count: 1,
          expires_at: null,
          last_edited_at: new Date().toISOString(),
          published_at: null,
          generation_job_id: null,
          last_generation_error: null,
          check_summary: { status: "pass" },
          usage: { ai_edits_used: 0, ai_edits_limit: 20, generations_used: 1, generations_limit: 5 },
          snapshot_pending: false,
          ai_generated: true,
        };
        st.pocVersions = [v1];
        return ok({ job_id: `job-${pocId}` }, 202);
      }
    }

    if (seg[2] === "members") {
      if (m === "GET" && seg.length === 3) return ok({ results: st.members });
      if (m === "POST" && seg.length === 3) {
        const email = String(body.email ?? "teammate@demo.crowdraise.app");
        st.members.push({ user_id: `u-${Date.now()}`, full_name: email.split("@")[0], role: "editor", joined_at: new Date().toISOString(), email });
        return ok({ message: "Member invited." }, 201);
      }
      if (m === "DELETE" && seg.length === 4) {
        st.members = st.members.filter((mem) => mem.user_id !== seg[3]);
        return noContent();
      }
    }

    if (seg[2] === "progress") {
      if (m === "GET" && seg.length === 3) return ok(st.progress);
      if (m === "GET" && seg[3] === "live") return ok({ ok: true, expires_in: 300 });
    }
  }

  // PoC endpoints
  if (seg[0] === "pocs" && seg.length >= 2) {
    const pocId = seg[1];
    const st = Object.values(state.startups).find((s) => s.poc?.poc_id === pocId);
    if (!st || !st.poc) return err(404, "not_found", "PoC not found.");

    if (m === "GET" && seg[2] === "versions" && seg.length === 3) return ok(page(st.pocVersions));
    if (m === "GET" && seg[2] === "versions" && seg.length === 4) {
      const vNum = Number(seg[3]);
      const found = st.pocVersions.find((v) => v.version === vNum) ?? st.pocVersions[0];
      return found ? ok(found) : err(404, "not_found", "Version not found.");
    }
    if (m === "POST" && seg[2] === "versions" && seg[4] === "publish") {
      const vNum = Number(seg[3]);
      st.poc.status = "live";
      st.poc.live_version = vNum;
      st.poc.published_at = new Date().toISOString();
      st.poc.public_url = `https://demo.crowdraise.app/${st.startup.slug}`;
      st.pocVersions = st.pocVersions.map((v) => ({ ...v, is_live: v.version === vNum }));
      return ok({ poc_id: pocId, status: "live", live_version: vNum, public_url: st.poc.public_url, published_at: st.poc.published_at });
    }
    if (m === "DELETE" && seg[2] === "live") {
      st.poc.status = "unpublished";
      st.poc.live_version = null;
      st.pocVersions = st.pocVersions.map((v) => ({ ...v, is_live: false }));
      return ok({ status: "unpublished" });
    }
    if (m === "POST" && seg[2] === "restore") {
      st.poc.status = "draft";
      return ok(st.poc);
    }
    if (m === "POST" && seg[2] === "preview-link") {
      return ok({ url: `/startups/${st.startup.id}/view`, expires_at: day(1) });
    }
    if (m === "POST" && seg[2] === "check") {
      const vNum = Number(body.version ?? st.poc.latest_version ?? 1);
      return ok({ version: vNum, status: "pass", fix_before_publishing: [], report: {} });
    }
    if (m === "POST" && seg[2] === "undo") {
      const nextV = (st.poc.latest_version ?? 1) + 1;
      const prev = st.pocVersions[1] ?? st.pocVersions[0];
      const v: VersionDetail = {
        ...prev,
        version: nextV,
        parent_version: st.poc.latest_version,
        edit_source: "undo",
        created_at: new Date().toISOString(),
        is_live: false,
      };
      st.pocVersions.unshift(v);
      st.poc.latest_version = nextV;
      st.poc.version_count = st.pocVersions.length;
      return ok(v);
    }
    if (m === "POST" && seg[2] === "edits" && seg[3] === "visual") {
      const nextV = (st.poc.latest_version ?? 1) + 1;
      const base = st.pocVersions[0];
      const patches = (body.patch as PatchOp[]) ?? [];
      const spec = JSON.parse(JSON.stringify(base.spec)) as Record<string, unknown>;
      for (const op of patches) {
        if (op.path === "/branding/product_name" && spec.branding) {
          (spec.branding as Record<string, unknown>).product_name = op.value;
        }
        if (op.path === "/branding/tagline" && spec.branding) {
          (spec.branding as Record<string, unknown>).tagline = op.value;
        }
      }
      const v: VersionDetail = {
        ...base,
        version: nextV,
        parent_version: base.version,
        edit_source: "visual",
        ai_generated: false,
        created_by_name: NAMES[state.role],
        created_at: new Date().toISOString(),
        check_status: "pass",
        is_live: false,
        patch: patches,
        spec,
      };
      st.pocVersions.unshift(v);
      st.poc.latest_version = nextV;
      st.poc.version_count = st.pocVersions.length;
      return ok(v);
    }
    if (m === "POST" && seg[2] === "edits" && seg[3] === "chat" && seg.length === 4) {
      return ok({
        preview_id: `prev-${Date.now()}`,
        patch: [{ op: "replace", path: "/branding/tagline", value: String(body.instruction ?? "Updated via AI chat") }],
        diff: [{ path: "/branding/tagline", op: "replace", before: st.startup.tagline, after: String(body.instruction ?? "Updated via AI chat") }],
        summary: "Updated tagline based on your instruction.",
        preview_url: `/startups/${st.startup.id}/view`,
        expires_at: day(1),
        base_version: Number(body.base_version ?? st.poc.latest_version ?? 1),
        check_report: {},
      });
    }
    if (m === "POST" && seg[2] === "edits" && seg[3] === "chat" && seg[5] === "accept") {
      const nextV = (st.poc.latest_version ?? 1) + 1;
      const base = st.pocVersions[0];
      const v: VersionDetail = {
        ...base,
        version: nextV,
        parent_version: base.version,
        edit_source: "chat",
        ai_generated: true,
        created_by_name: NAMES[state.role],
        created_at: new Date().toISOString(),
        check_status: "pass",
        is_live: false,
      };
      st.pocVersions.unshift(v);
      st.poc.latest_version = nextV;
      st.poc.version_count = st.pocVersions.length;
      return ok(v);
    }
    if (m === "POST" && seg[2] === "edits" && seg[3] === "chat" && seg[5] === "reject") {
      return ok({ status: "rejected" });
    }
  }

  // Deals
  if (m === "GET" && path === "/deals") {
    const statusParam = searchParams.get("status");
    const allowed = statusParam ? new Set(statusParam.split(",")) : null;
    const items = Object.values(state.deals)
      .map((d) => d.detail)
      .filter((d) => !allowed || allowed.has(d.status));
    return ok(page(items));
  }
  if (m === "POST" && path === "/deals") {
    const sid = String(body.startup_id ?? "s1");
    const existing = Object.values(state.deals).find((d) => d.detail.startup.id === sid);
    if (existing) return ok(existing.detail);
    const id = `d-${Date.now()}`;
    const st = state.startups[sid]?.startup;
    const now = new Date().toISOString();
    state.deals[id] = {
      detail: {
        id,
        status: "open",
        version: 1,
        my_party: party,
        startup: {
          id: sid,
          name: st?.name ?? "Startup",
          industry: st?.industry ?? "fintech",
          stage: st?.stage ?? "mvp",
          funding_ask_minor: st?.funding_ask_minor ?? 500000000,
          equity_offered_pct: st?.equity_offered_pct ?? "10.00",
          currency: "USD",
        },
        counterpart: party === "founder" ? { id: "u2", full_name: NAMES.investor, party: "investor" } : { id: "u1", full_name: NAMES.founder, party: "founder" },
        founder: { id: "u1", full_name: NAMES.founder },
        investor: { id: "u2", full_name: NAMES.investor },
        last_message: null,
        unread_count: 0,
        contract_id: null,
        created_at: now,
        updated_at: now,
        abandoned_by: null,
        abandoned_reason: null,
        abandoned_at: null,
        last_message_seq: 0,
        my_last_read_seq: 0,
        has_summary: false,
      },
      messages: [],
      offers: [],
      terms: [],
      positions: [],
      agentOutputs: [],
      summary: null,
    };
    return ok(state.deals[id].detail, 201);
  }

  if (m === "GET" && seg[0] === "jobs") return ok({ id: seg[1], status: "succeeded", error: null });

  if (seg[0] === "deals" && seg.length >= 2) {
    const did = seg[1];
    const deal = state.deals[did];
    if (!deal) return err(404, "not_found", "Deal not found.");

    if (m === "GET" && seg.length === 2) return ok(deal.detail);
    if (seg[2] === "legal") {
      const own = `${did}:${state.role}`;
      if (m === "GET") {
        const report = mockLegalReports.get(own);
        return report ? ok(report) : err(404, "no_risk_report", "You have not run a legal risk analysis for this deal yet.");
      }
      if (seg[4] === "questions") {
        const row = { id: `lq-${Date.now()}`, question: String(body.question ?? ""), answer: "In demo mode every question gets this sample answer. Ask a lawyer about your own case.", created_at: new Date().toISOString() };
        mockLegalReports.get(own)?.qa.unshift(row);
        return ok({ ...row, ...MOCK_LEGAL_LABELS });
      }
      mockLegalReports.set(own, mockLegalReport(mockLegalReports.get(own)?.qa));
      return ok({ job_id: `job-legal-${did}`, status: "queued" }, 202);
    }
    if (m === "POST" && seg[2] === "abandon") {
      deal.detail.status = "abandoned";
      deal.detail.abandoned_by = party;
      deal.detail.abandoned_reason = String(body.reason ?? "Withdrawn");
      deal.detail.abandoned_at = new Date().toISOString();
      return ok(deal.detail);
    }
    if (m === "GET" && seg[2] === "messages") {
      return ok({ results: deal.messages, latest_seq: deal.detail.last_message_seq, has_more_before: false });
    }
    if (m === "POST" && seg[2] === "messages") {
      const seq = deal.detail.last_message_seq + 1;
      const msg = {
        id: `m-${Date.now()}`,
        deal_id: did,
        seq,
        sender_kind: party,
        sender_id: `mock-${state.role}`,
        body: String(body.body ?? ""),
        client_id: (body.client_id as string) ?? null,
        meta: {},
        hidden: false,
        created_at: new Date().toISOString(),
      };
      deal.messages.push(msg);
      deal.detail.last_message_seq = seq;
      deal.detail.my_last_read_seq = seq;
      deal.detail.last_message = { seq, sender_kind: party, preview: msg.body, created_at: msg.created_at };
      return ok(msg, 201);
    }
    if (m === "POST" && seg[2] === "read") {
      deal.detail.my_last_read_seq = Number(body.seq ?? deal.detail.last_message_seq);
      deal.detail.unread_count = 0;
      return noContent();
    }
    if (seg[2] === "terms") {
      if (m === "GET" && seg.length === 3) {
        return ok({ terms: deal.terms, deal_status: deal.detail.status, locked: deal.detail.status !== "open" });
      }
      if (m === "GET" && seg[3] === "allowed") {
        return ok({
          mode: "template_only",
          instrument: "safe",
          allowed_term_keys: ["instrument", "investment_amount", "valuation_cap", "discount_pct", "funding_mode", "cooling_off_days", "governing_law"],
          source: "default",
        });
      }
      if (m === "POST" && seg.length === 3) {
        const key = String(body.key);
        const existing = deal.terms.find((t) => t.key === key);
        if (existing) {
          existing.value = body.value;
          existing.version += 1;
          existing.proposed_by = party;
          existing.founder_agreed = party === "founder";
          existing.investor_agreed = party === "investor";
          existing.state = "under_discussion";
          existing.updated_at = new Date().toISOString();
          return ok(existing);
        }
        const created = {
          key,
          label: key.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()),
          value: body.value,
          state: "pending" as const,
          version: 1,
          proposed_by: party,
          founder_agreed: party === "founder",
          investor_agreed: party === "investor",
          discussion_count: 0,
          updated_at: new Date().toISOString(),
        };
        deal.terms.push(created);
        return ok(created, 201);
      }
      if (m === "DELETE" && seg.length === 4) {
        deal.terms = deal.terms.filter((t) => t.key !== seg[3]);
        return noContent();
      }
      if (m === "POST" && seg[4] === "agree" && seg.length === 5) {
        const term = deal.terms.find((t) => t.key === seg[3]);
        if (!term) return err(404, "not_found", "Term not found.");
        if (party === "founder") term.founder_agreed = true;
        else term.investor_agreed = true;
        if (term.founder_agreed && term.investor_agreed) term.state = "confirmed";
        term.updated_at = new Date().toISOString();
        return ok(term);
      }
    }
    if (seg[2] === "positions") {
      if (m === "GET") return ok({ positions: deal.positions, numeric_term_keys: ["investment_amount", "valuation_cap", "discount_pct"] });
      if (m === "PUT") {
        const list = (body.positions as Array<{ term_key: string; limit_value: string; direction: "min" | "max" }>) ?? [];
        deal.positions = list.map((p) => ({ ...p, updated_at: new Date().toISOString() }));
        return ok({ positions: deal.positions, numeric_term_keys: ["investment_amount", "valuation_cap", "discount_pct"] });
      }
    }
    if (seg[2] === "agent") {
      if (m === "POST" && seg.length === 3) {
        const runId = `run-${Date.now()}`;
        deal.agentOutputs.unshift({
          id: `ao-${Date.now()}`,
          run_id: runId,
          kind: "suggestion",
          content: { text: "Consider splitting the investment into two milestone-gated tranches.", rationale: "Reduces execution risk for both parties." },
          status: "shown",
          ai_generated: true,
          ai_model: "mock-llm",
          ai_prompt_version: "1",
          advisory_scope: "information_only",
          created_at: new Date().toISOString(),
          used_at: null,
        });
        return ok({ run_id: runId, status: "completed" });
      }
      if (m === "GET" && seg[3] === "outputs") return ok(page(deal.agentOutputs));
      if (m === "POST" && seg[3] === "outputs" && seg[5] === "use") {
        const out = deal.agentOutputs.find((o) => o.id === seg[4]);
        if (out) {
          out.status = "used";
          out.used_at = new Date().toISOString();
        }
        return ok({ id: seg[4], status: "used", text: String(out?.content.text ?? "") });
      }
      if (m === "POST" && seg[3] === "outputs" && seg[5] === "dismiss") {
        const out = deal.agentOutputs.find((o) => o.id === seg[4]);
        if (out) out.status = "dismissed";
        return ok({ id: seg[4], status: "dismissed" });
      }
    }
    if (m === "GET" && seg[2] === "termsheet") {
      return ok({
        deal_id: did,
        generated_at: new Date().toISOString(),
        currency: "USD",
        sections: [
          {
            title: "Core Terms",
            items: deal.terms.map((t) => ({
              key: t.key,
              label: t.label,
              required: true,
              state: t.state,
              value: t.value,
              value_display: String(t.value),
              version: t.version,
              founder_agreed: t.founder_agreed,
              investor_agreed: t.investor_agreed,
            })),
          },
        ],
        completeness_pct: deal.terms.length > 0 ? 75 : 0,
        open_required_keys: deal.terms.filter((t) => t.state !== "confirmed").map((t) => t.key),
      });
    }
    if (seg[2] === "summary") {
      if (m === "GET" && seg.length === 3) {
        if (!deal.summary) return err(404, "not_found", "No summary drafted yet.");
        return ok(deal.summary);
      }
      if (m === "POST" && seg.length === 3) {
        deal.summary = {
          id: `sum-${did}`,
          deal_id: did,
          version: (deal.summary?.version ?? 0) + 1,
          status: "draft",
          terms: Object.fromEntries(deal.terms.map((t) => [t.key, t.value])),
          term_sources: Object.fromEntries(deal.terms.map((t) => [t.key, t.state === "confirmed" ? "confirmed" : "extracted"])),
          unconfirmed_terms: [],
          conflicts: [],
          fees: {
            currency: "USD",
            investor_fee_pct: "1.00",
            founder_fee_pct: "2.00",
            payments: [{ seq: 1, due_date: day(7), amount_minor: 50000000, investor_fee_minor: 500000, total_minor: 50500000 }],
            releases: [{ seq: 1, title: "Initial Milestone", due_date: day(30), release_amount_minor: 50000000, founder_fee_minor: 1000000, net_minor: 49000000 }],
            totals: { investor_fee_minor: 500000, investor_total_payable_minor: 50500000, founder_fee_minor: 1000000, founder_net_total_minor: 49000000 },
          },
          fee_rates: { investor_pct: "1.00", founder_pct: "2.00" },
          founder_confirmed: false,
          investor_confirmed: false,
          my_confirmed: false,
          review_status: "complete",
          review_findings: [],
          ai_generated: true,
          ai_filled_keys: [],
          created_by_party: party,
          superseded_reason: null,
          created_at: new Date().toISOString(),
        };
        deal.detail.has_summary = true;
        deal.detail.status = "summary_pending";
        return ok(deal.summary, 201);
      }
      if (m === "POST" && seg[4] === "confirm") {
        if (!deal.summary) return err(404, "not_found", "Summary not found.");
        if (party === "founder") deal.summary.founder_confirmed = true;
        else deal.summary.investor_confirmed = true;
        deal.summary.my_confirmed = true;
        if (deal.summary.founder_confirmed && deal.summary.investor_confirmed) {
          deal.summary.status = "confirmed";
          deal.detail.status = "agreed";
        }
        return ok(deal.summary);
      }
      if (m === "POST" && seg[4] === "request-changes") {
        if (!deal.summary) return err(404, "not_found", "Summary not found.");
        deal.summary.superseded_reason = String(body.message ?? "Changes requested");
        return ok(deal.summary);
      }
    }
    if (seg[2] === "offers") {
      if (m === "GET" && seg.length === 3) {
        return ok({
          offers: deal.offers,
          startup_terms: {
            funding_ask_minor: deal.detail.startup.funding_ask_minor ?? 1000000000,
            equity_offered_pct: deal.detail.startup.equity_offered_pct ?? "10.00",
            currency: "USD",
          },
          deal_status: deal.detail.status,
          locked: deal.detail.status === "contracted" || deal.detail.status === "abandoned",
        });
      }
      if (m === "POST" && seg.length === 3) {
        const amount = Number(body.investment_amount_minor ?? 50000000);
        const eq = String(body.equity_pct ?? "5.00");
        const offer = {
          id: `off-${Date.now()}`,
          deal_id: did,
          version: deal.offers.length + 1,
          proposed_by: party,
          investment_amount_minor: amount,
          currency: "USD",
          auto_calculated_equity_pct: eq,
          equity_pct: eq,
          is_custom_equity: Boolean(body.equity_pct),
          note: String(body.note ?? ""),
          status: "pending" as const,
          responded_by: null,
          responded_at: null,
          rejection_reason: "",
          created_at: new Date().toISOString(),
        };
        deal.offers.unshift(offer);
        return ok({ offer }, 201);
      }
      if (m === "POST" && seg[4] === "respond") {
        const offer = deal.offers.find((o) => o.id === seg[3]);
        if (!offer) return err(404, "not_found", "Offer not found.");
        const action = String(body.action);
        offer.responded_by = party;
        offer.responded_at = new Date().toISOString();
        if (action === "accept") {
          offer.status = "accepted";
          deal.detail.status = "agreed";
        } else if (action === "reject") {
          offer.status = "rejected";
          offer.rejection_reason = String(body.rejection_reason ?? "");
        } else {
          offer.status = "countered";
          const counter = {
            id: `off-${Date.now()}`,
            deal_id: did,
            version: deal.offers.length + 1,
            proposed_by: party,
            investment_amount_minor: Number(body.investment_amount_minor ?? offer.investment_amount_minor),
            currency: "USD",
            auto_calculated_equity_pct: String(body.equity_pct ?? offer.equity_pct),
            equity_pct: String(body.equity_pct ?? offer.equity_pct),
            is_custom_equity: true,
            note: String(body.note ?? ""),
            status: "pending" as const,
            responded_by: null,
            responded_at: null,
            rejection_reason: "",
            created_at: new Date().toISOString(),
          };
          deal.offers.unshift(counter);
          return ok({ offer: counter });
        }
        return ok({ offer });
      }
    }
    if (m === "POST" && seg[2] === "finalize") {
      const contractId = deal.detail.contract_id ?? CID;
      deal.detail.status = "contracted";
      deal.detail.contract_id = contractId;
      return ok({
        deal_id: did,
        deal_status: "contracted",
        contract_id: contractId,
        summary: deal.summary,
        mutually_confirmed: true,
        founder_confirmed: true,
        investor_confirmed: true,
      });
    }
  }

  // Contracts & Funding & Disputes
  if (m === "POST" && path === "/disputes") {
    const cid = String(body.subject_id ?? CID);
    const c = state.contracts[cid];
    const dispute = {
      id: `disp-${Date.now()}`,
      subject_type: "contract",
      subject_id: cid,
      contract_id: cid,
      kind: (body.kind as "standard" | "fraud_report") ?? "standard",
      status: "open" as const,
      raised_by_id: `mock-${state.role}`,
      other_party_id: "u2",
      requested_outcome: (body.requested_outcome as DisputeOutcome) ?? null,
      reason: String(body.reason ?? ""),
      evidence: [],
      response: "",
      response_due_at: day(4),
      decision_due_at: day(10),
      frozen_amount_minor: 47500000,
      currency: "USD",
      outcome: "",
      outcome_amounts: {},
      resolution_reason: "",
      resolved_at: null,
      created_at: new Date().toISOString(),
    };
    if (c) {
      c.disputes.unshift(dispute);
      c.detail.status = "DISPUTED";
      c.detail.open_dispute = { id: dispute.id, kind: dispute.kind, subject_type: "contract", status: "open" };
    }
    return ok(dispute, 201);
  }

  if (m === "GET" && path === "/contracts") {
    const statusParam = searchParams.get("status");
    const allowed = statusParam ? new Set(statusParam.split(",")) : null;
    const items = Object.values(state.contracts)
      .map((c) => c.detail)
      .filter((c) => !allowed || allowed.has(c.status));
    return ok(page(items));
  }

  if (seg[0] === "contracts" && seg.length >= 2) {
    const cid = seg[1];
    const c = state.contracts[cid];
    if (!c) return err(404, "not_found", "Contract not found.");

    if (m === "GET" && seg.length === 2) return ok(c.detail);
    if (m === "GET" && seg[2] === "history") return ok(page(c.history));
    if (m === "GET" && seg[2] === "disputes") return ok(page(c.disputes));

    if (m === "POST" && seg[2] === "terminate" && seg.length === 3) {
      const term = {
        id: `term-${Date.now()}`,
        requested_by: `mock-${state.role}`,
        requested_by_role: party,
        reason: String(body.reason ?? ""),
        created_at: new Date().toISOString(),
        expires_at: day(7),
      };
      c.detail.pending_termination = term;
      return ok({ ...term, contract_id: cid }, 201);
    }
    if (m === "POST" && seg[2] === "terminate" && seg[4] === "agree") {
      c.detail.pending_termination = null;
      c.detail.status = "TERMINATED";
      c.detail.status_version += 1;
      return ok(c.detail);
    }
    if (m === "POST" && seg[2] === "withdraw") {
      const dispute = {
        id: `disp-${Date.now()}`,
        subject_type: "contract",
        subject_id: cid,
        contract_id: cid,
        kind: "cooling_off_cancellation" as const,
        status: "resolved" as const,
        raised_by_id: `mock-${state.role}`,
        other_party_id: "u1",
        requested_outcome: "refund" as const,
        reason: String(body.reason ?? "Cooling-off withdrawal"),
        evidence: [],
        response: "",
        response_due_at: null,
        decision_due_at: null,
        frozen_amount_minor: 0,
        currency: "USD",
        outcome: "refund",
        outcome_amounts: {},
        resolution_reason: "Cooling-off window withdrawal",
        resolved_at: new Date().toISOString(),
        created_at: new Date().toISOString(),
      };
      c.disputes.unshift(dispute);
      c.detail.status = "TERMINATED";
      return ok(dispute);
    }

    // Contract drafting & signing
    if (seg[2] === "draft" && seg.length === 3) {
      if (m === "GET") {
        const latest = c.drafts[0];
        return ok(latest ? { status: "ready", ...latest } : { status: "none" });
      }
      if (m === "POST") {
        const latest = c.drafts[0];
        const nextVersion = (latest?.version ?? 0) + 1;
        const nextDraft: ContractDraftVersion = {
          version: nextVersion,
          content: `${c.detail.title} — Version ${nextVersion}`,
          clauses: latest?.clauses ?? [],
          draft_source: "ai_generated",
          ai_generated: true,
          legal_review_status: "unreviewed_ai_draft",
          is_legally_reviewed: false,
          is_mutually_approved: false,
          change_summary: body.regenerate ? "Regenerated AI draft." : "Initial AI draft.",
          created_by: { id: `mock-${state.role}`, full_name: NAMES[state.role] },
          created_at: new Date().toISOString(),
          superseded_at: null,
          finalized_at: null,
          transcript_message_count: 8,
          pdf_sha256: `mocksha256000${nextVersion}`,
          scan_status: "clean",
          approvals: [],
          approval_details: [],
        };
        c.drafts.unshift(nextDraft);
        return ok({ status: "ready", ...nextDraft });
      }
    }
    if (seg[2] === "draft" && seg[3] === "clauses" && m === "PUT") {
      const latest = c.drafts[0];
      const nextVersion = (latest?.version ?? 0) + 1;
      const nextDraft: ContractDraftVersion = {
        ...latest,
        version: nextVersion,
        clauses: (body.clauses as ContractClause[]) ?? latest?.clauses ?? [],
        draft_source: "manual_edit",
        ai_generated: false,
        legal_review_status: "party_edited_draft",
        is_mutually_approved: false,
        change_summary: String(body.change_summary ?? "Updated clauses"),
        created_by: { id: `mock-${state.role}`, full_name: NAMES[state.role] },
        created_at: new Date().toISOString(),
        pdf_sha256: `mocksha256000${nextVersion}`,
        approvals: [],
        approval_details: [],
      };
      c.drafts.unshift(nextDraft);
      return ok({ status: "ready", ...nextDraft });
    }
    if (seg[2] === "draft" && seg[3] === "approve" && m === "POST") {
      const latest = c.drafts[0];
      if (!latest) return err(404, "not_found", "No draft to approve.");
      if (!latest.approvals.includes(party)) {
        latest.approvals.push(party);
        latest.approval_details.push({ party, approved_by_name: NAMES[state.role], approved_at: new Date().toISOString() });
      }
      if (latest.approvals.includes("founder") && latest.approvals.includes("investor")) {
        latest.is_mutually_approved = true;
        latest.legal_review_status = "mutually_approved";
      }
      return ok({ status: "ready", ...latest });
    }
    if (seg[2] === "draft" && seg[3] === "request-changes" && m === "POST") {
      const latest = c.drafts[0];
      if (latest) {
        latest.approvals = [];
        latest.approval_details = [];
        latest.is_mutually_approved = false;
      }
      return ok({ ok: true });
    }
    if (m === "GET" && seg[2] === "versions") return ok(page(c.drafts));
    if (m === "GET" && seg[2] === "signatures") return ok(page(c.signatures));
    if (m === "GET" && seg[2] === "briefing") return ok({ ...MOCK_BRIEFING, contract_version: c.drafts[0]?.version ?? 1 });
    if (m === "GET" && seg[2] === "record") {
      if (["DRAFT", "PENDING_SIGNATURES"].includes(c.detail.status)) return err(404, "not_found", "Not found.");
      return ok({ contract_version: c.drafts[0]?.version ?? 1, signed_pdf_sha256: "0".repeat(64), signatures: c.signatures, created_at: day(-15) });
    }
    if (m === "POST" && seg[2] === "send") {
      c.detail.status = "PENDING_SIGNATURES";
      c.detail.status_version += 1;
      return ok(c.detail);
    }
    if (m === "POST" && seg[2] === "signing-url") {
      const sig = c.signatures.find((s) => s.party === party);
      if (sig) {
        sig.status = "signed";
        sig.signed_at = new Date().toISOString();
      }
      if (c.signatures.every((s) => s.status === "signed")) {
        c.detail.status = "AWAITING_FUNDING";
        c.detail.status_version += 1;
      }
      return ok({ url: String(body.return_url ?? `/contracts/${cid}`) });
    }
    if (m === "GET" && seg[2] === "pdf") return ok({ url: `/api/v1/mock-files/contract-${cid}.pdf` });
    if (m === "GET" && seg[2] === "signed-pdf") return ok({ url: `/api/v1/mock-files/contract-${cid}-signed.pdf` });

    // Funding endpoints
    if (m === "GET" && seg[2] === "held-payment") return ok(c.held);
    if (m === "GET" && seg[2] === "phases") return ok(page(c.phases));
    if (m === "GET" && seg[2] === "fees") return ok(c.fees);
    if (m === "GET" && seg[2] === "refunds") return ok(page(c.refunds));
    if (m === "GET" && seg[2] === "milestones") return ok(page(["DRAFT", "PENDING_SIGNATURES"].includes(c.detail.status) ? [] : c.milestones));
    if (m === "GET" && seg[2] === "statement") return ok(mockStatement(c, party));
    if (m === "POST" && seg[2] === "phases" && seg[4] === "funding-instructions") {
      const seq = Number(seg[3]);
      const phase = c.phases.find((p) => p.seq === seq) ?? c.phases[0];
      if (phase) phase.status = "instructions_sent";
      return ok({
        phase_seq: seq,
        phase_amount_minor: phase?.amount_minor ?? 47500000,
        platform_fee_minor: phase?.investor_fee_minor ?? 475000,
        processing_cost_minor: phase?.processing_cost_minor ?? 2500,
        total_charged_minor: phase?.total_charged_minor ?? 47975000,
        amount_due_minor: phase?.amount_due_minor ?? 47977500,
        platform_fee_investor_pct: "1.00",
        currency: "USD",
        due_at: phase?.due_at ?? day(6),
        checkout_url: `/contracts/${cid}/funding?mock_checkout=${seq}`,
        expires_at: day(10),
        payment_methods: ["us_bank_account"],
        status: "instructions_sent",
      });
    }
  }

  // Milestones and payouts
  if (m === "GET" && path === "/admin/milestones/escalated") {
    const all = Object.values(state.contracts).flatMap((c) => c.milestones.filter((x) => x.status === "escalated").map((x) => ({ ...x, contract_id: c.detail.id, startup_name: c.detail.startup.name, escalated_at: day(-1) })));
    return ok(page(all));
  }
  const milestoneId = seg[0] === "admin" ? seg[2] : seg[1];
  if (m === "POST" && (seg[0] === "milestones" || path.startsWith("/admin/milestones/"))) {
    const c = Object.values(state.contracts).find((x) => x.milestones.some((y) => y.id === milestoneId));
    const ms = c?.milestones.find((x) => x.id === milestoneId);
    if (!c || !ms) return err(404, "not_found", "Milestone not found.");
    const action = seg[0] === "admin" ? String(body.decision) : seg[2];
    if (!(action === "submit" ? ["pending", "rejected"] : ["submitted", "escalated"]).includes(ms.status)) return err(409, "invalid_status_transition", "This milestone cannot change that way.");
    const now = new Date().toISOString();
    if (action === "submit") {
      const ids = (body.document_ids as string[] | undefined) ?? [];
      const documents = ids.map((id) => ({ id, filename: state.documents[id]?.filename ?? "evidence.pdf", size_bytes: state.documents[id]?.size ?? 1024, content_type: state.documents[id]?.mime ?? "application/pdf" }));
      Object.assign(ms, { status: "submitted", submitted_at: now, review_deadline_at: day(7), evidence: { text: String(body.text ?? ""), documents } });
    } else {
      Object.assign(ms, { status: action === "approve" ? "released" : "rejected", decided_at: now, decision_reason: String(body.reason ?? "") });
    }
    if (action === "approve") {
      ms.release = { id: `rel-${ms.id}`, gross_minor: ms.release_amount_minor, fee_minor: ms.founder_fee_minor, net_minor: ms.net_to_founder_minor, status: "paid_out", waiting_reason: "", payout_status: "paid" };
      Object.assign(ms, { released_amount_minor: ms.release_amount_minor, founder_fee_minor: 0, net_to_founder_minor: 0 });
      c.held.balance_minor -= ms.release_amount_minor;
    }
    return ok(ms);
  }
  if (m === "GET" && path === "/payouts/account") return ok({ status: "active", bank_last4: "6789", onboarded_at: day(-20), hold_until: null });
  if (m === "POST" && path === "/payouts/onboarding") return ok({ onboarding_url: "/settings/payouts?result=return", status: "active" });
  if (m === "GET" && path === "/payouts") return ok(page([]));
  if (m === "GET" && seg[0] === "files" && seg[2] === "download") return ok({ url: `/api/v1/mock-files/${seg[1]}`, expires_at: day(1) });

  return err(404, "not_mocked", `Mock mode has no data for ${m} ${path}.`);
}
