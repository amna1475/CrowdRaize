import type { AdminVerificationDetail, AdminVerificationListItem } from "@/features/admin/verifications/types";
import type { ContractDetail, ContractDraftVersion, Dispute, Transition } from "@/features/contracts/types";
import type { AgentOutput, DealDetail, DealOffer, Message, Position, Summary, Term } from "@/features/deals/types";
import type { KnowledgeDoc } from "@/features/admin/kb/types";
import type { ActionItem, MentorMessage } from "@/features/mentor/types";
import type { FeeBreakdown, HeldPayment, Phase, Refund } from "@/features/funding/types";
import type { Integration, StartupProgress } from "@/features/integrations/types";
import type { CvExtraction, DocumentInfo, Eligibility, ProfileView, VerificationCase, WizardState } from "@/features/onboarding/types";
import type { Milestone } from "@/features/milestones/types";
import { makeDistState, type MockDistState } from "./distributions";
import type { Notification, PreferenceRow } from "@/features/platform/types";
import type { Member, PocSite, VersionDetail } from "@/features/poc/types";
import type { ArtifactsView, PitchSession, Startup } from "@/features/startups/types";
import type { Me } from "@/stores/auth";

export const ROLES = ["founder", "investor", "admin", "engineer"] as const;
export type MockRole = (typeof ROLES)[number];

export const NAMES: Record<MockRole, string> = {
  founder: "Elena Rostova",
  investor: "Marcus Vance",
  admin: "Ops Admin",
  engineer: "Sam Rivera",
};

export const meFor = (role: MockRole): Me => ({
  id: `mock-${role}`,
  email: `${role}@demo.crowdraise.app`,
  full_name: NAMES[role],
  role,
  status: "active",
  country: "US",
  email_verified_at: "2026-12-01T00:00:00Z",
  next_step: null,
  has_password: true,
  ...(role === "admin" ? { admin: { is_super_admin: true, permissions: [], mfa_enrolled: true } } : {}),
});

export const NOW = "2026-12-08T10:00:00Z";
export const day = (n: number) => new Date(Date.parse(NOW) + n * 86_400_000).toISOString();
export const page = <T,>(results: T[]) => ({ results, next_cursor: null });

export const CID = "c1aaaaaa-0000-4000-8000-000000000001";
export const CID2 = "c2bbbbbb-0000-4000-8000-000000000002";
export const CID3 = "c3cccccc-0000-4000-8000-000000000003";

export const MOCK_IMAGE_DATA_URL =
  "data:image/svg+xml;utf8," +
  encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="200" viewBox="0 0 320 200"><rect width="320" height="200" rx="12" fill="#EDF1FB"/><rect x="20" y="20" width="280" height="160" rx="8" fill="#FFFFFF" stroke="#DFE2ED"/><circle cx="72" cy="84" r="24" fill="#174A80" opacity="0.16"/><rect x="112" y="64" width="160" height="12" rx="4" fill="#0B2850"/><rect x="112" y="88" width="110" height="10" rx="4" fill="#2878D0" opacity="0.5"/><rect x="36" y="132" width="248" height="24" rx="4" fill="#F5F7FB"/></svg>',
  );

export interface MockDealState {
  detail: DealDetail;
  messages: Message[];
  offers: DealOffer[];
  terms: Term[];
  positions: Position[];
  agentOutputs: AgentOutput[];
  summary: Summary | null;
}

export interface MockContractState {
  detail: ContractDetail;
  history: Transition[];
  disputes: Dispute[];
  drafts: ContractDraftVersion[];
  signatures: Array<{ party: "founder" | "investor"; status: string; signed_at: string | null }>;
  held: HeldPayment;
  phases: Phase[];
  fees: FeeBreakdown;
  refunds: Refund[];
  milestones: Milestone[];
}

export interface MockStartupState {
  startup: Startup;
  pitch: PitchSession;
  artifacts: ArtifactsView;
  poc: PocSite | null;
  pocVersions: VersionDetail[];
  members: Member[];
  integrations: Integration[];
  progress: StartupProgress;
}

export interface MockState {
  role: MockRole;
  notifications: Notification[];
  notificationPreferences: PreferenceRow[];
  matchingPreferences: {
    industries: string[];
    stages: string[];
    ticket_min_minor: number | null;
    ticket_max_minor: number | null;
    currency: string;
    risk_appetite: string;
    profile_completeness_pct: number;
    profile_complete: boolean;
    missing_fields: string[];
  };
  wizard: WizardState;
  profile: ProfileView;
  eligibility: Eligibility;
  documents: Record<string, DocumentInfo>;
  cvExtractions: Record<string, CvExtraction>;
  verificationCase: VerificationCase;
  adminVerifications: Record<string, { list: AdminVerificationListItem; detail: AdminVerificationDetail }>;
  startups: Record<string, MockStartupState>;
  deals: Record<string, MockDealState>;
  contracts: Record<string, MockContractState>;
  /** Per startup, newest first. */
  mentor: Record<string, { messages: MentorMessage[]; items: ActionItem[] }>;
  knowledge: KnowledgeDoc[];
  dist: MockDistState;
}

const makePitch = (startupId: string, name: string, tagline: string): PitchSession => ({
  startup_id: startupId,
  steps: [
    { key: "problem", title: "Problem", status: "completed", followups: 0, forced: false, can_force_complete: false },
    { key: "solution", title: "Solution", status: "completed", followups: 0, forced: false, can_force_complete: false },
    { key: "target_users", title: "Target users", status: "completed", followups: 0, forced: false, can_force_complete: false },
    { key: "market", title: "Market", status: "completed", followups: 0, forced: false, can_force_complete: false },
    { key: "revenue_model", title: "Revenue model", status: "completed", followups: 0, forced: false, can_force_complete: false },
    { key: "technology", title: "Technology", status: "completed", followups: 0, forced: false, can_force_complete: false },
    { key: "team", title: "Team", status: "completed", followups: 0, forced: false, can_force_complete: false },
    { key: "funding_ask", title: "Funding ask", status: "completed", followups: 0, forced: false, can_force_complete: false },
    { key: "equity_offered", title: "Equity offered", status: "current", followups: 1, forced: false, can_force_complete: true },
  ],
  answers: {
    problem: { text: `${name} eliminates manual bottlenecks in enterprise workflows.`, structured: { summary: tagline } },
    solution: { text: `Automated platform with real-time verification and audit trails.`, structured: { summary: "Real-time orchestration" } },
    target_users: { text: "Mid-market finance and operations teams.", structured: null },
    market: { text: "$18B addressable B2B workflow market growing 22% YoY.", structured: null },
    revenue_model: { text: "Annual SaaS subscriptions plus usage-based settlement fees.", structured: null },
    technology: { text: "Event-driven ledger core with deterministic reconciliation.", structured: null },
    team: { text: "Ex-Stripe and Plaid engineering and risk leaders.", structured: null },
    funding_ask: { text: "$8,000,000", structured: { amount_minor: 800000000 } },
  },
  transcript: [
    { role: "assistant", content: `Let's refine the pitch for ${name}. Tell me about the core problem you solve.`, step: "problem", ts: day(-5) },
    { role: "founder", content: `${name} eliminates manual bottlenecks in enterprise workflows.`, step: "problem", ts: day(-5), sufficient: true },
    { role: "assistant", content: "Great. Confirm the equity percentage you are offering for this round.", step: "equity_offered", ts: day(-1) },
  ],
  progress_pct: 89,
  current_step: "equity_offered",
  completed_at: null,
  ai_generated: true,
});

const makeArtifacts = (startupId: string): ArtifactsView => {
  const mk = (kind: string, id: string) => ({
    id: `${startupId}-${kind}-${id}`,
    version: 1,
    status: "ready" as const,
    context_version: 2,
    format: kind === "deck" ? "pptx" : "pdf",
    stale: false,
    ai_generated: true as const,
    ai_model: "mock-llm",
    created_at: day(-2),
    quality: { status: "passed" as const, weighted: 91, scores: { clarity: 92, completeness: 90 } },
  });
  return {
    kinds: {
      feasibility: { latest: mk("feasibility", "1"), history: [mk("feasibility", "1")] },
      deck: { latest: mk("deck", "1"), history: [mk("deck", "1")] },
      proposal: { latest: mk("proposal", "1"), history: [mk("proposal", "1")] },
      summary: { latest: mk("summary", "1"), history: [mk("summary", "1")] },
    },
    context_version: 2,
    generating: false,
    all_ready: true,
  };
};

const makeStartupState = (
  id: string,
  name: string,
  slug: string,
  tagline: string,
  industry: string,
  stage: string,
  fundingAskMinor: number,
  equityPct: string,
  withPoc = true,
): MockStartupState => {
  const pocId = `poc-${id}`;
  const v1: VersionDetail = {
    version: 1,
    parent_version: null,
    edit_source: "generation",
    ai_generated: true,
    created_by_name: null,
    created_at: day(-2),
    check_status: "pass",
    is_live: false,
    ai_model: "mock",
    ai_prompt_version: "1",
    patch: null,
    check_report: null,
    spec: {
      branding: {
        product_name: name,
        tagline,
        colors: { primary: "#174a80", secondary: "#2878d0", background: "#ffffff", text: "#172b45" },
      },
      pages: [{ title: "Overview" }, { title: "Metrics" }],
    },
  };
  const v2: VersionDetail = {
    version: 2,
    parent_version: 1,
    edit_source: "visual",
    ai_generated: false,
    created_by_name: "Elena Rostova",
    created_at: day(-1),
    check_status: "soft_fail",
    is_live: false,
    ai_model: "mock",
    ai_prompt_version: "1",
    patch: null,
    check_report: null,
    spec: {
      branding: {
        product_name: name,
        tagline,
        colors: { primary: "#174a80", secondary: "#2878d0", background: "#ffffff", text: "#172b45" },
      },
      pages: [{ title: "Overview" }, { title: "Live Treasury" }, { title: "Settlement Audit Trail" }],
    },
  };
  return {
    startup: {
      id,
      name,
      slug,
      tagline,
      industry,
      stage,
      status: "published",
      funding_ask_minor: fundingAskMinor,
      currency: "USD",
      equity_offered_pct: equityPct,
      live_demo_url: withPoc ? `https://demo.crowdraise.app/${slug}` : null,
      moderation_state: "approved",
      published_at: day(-9),
      version: 3,
      created_at: day(-30),
      updated_at: day(-1),
      is_owner: true,
      progress_pct: 100,
      next_action: "view_pitch_page",
      issuer: { legal_entity_name: `${name} Inc.`, entity_state: "DE", ein_masked: "**-***4567", ein_last4_set: true },
      form_d: { due_at: day(20), reference: null, filed_at: null },
    },
    pitch: makePitch(id, name, tagline),
    artifacts: makeArtifacts(id),
    poc: withPoc
      ? {
          poc_id: pocId,
          status: "draft",
          template: "saas_dashboard",
          tier: "default",
          live_version: null,
          latest_version: 2,
          version_count: 2,
          expires_at: null,
          last_edited_at: day(-1),
          published_at: null,
          generation_job_id: null,
          last_generation_error: null,
          check_summary: { status: "soft_fail" },
          usage: { ai_edits_used: 3, ai_edits_limit: 20, generations_used: 1, generations_limit: 5 },
          snapshot_pending: false,
          ai_generated: true,
        }
      : null,
    pocVersions: [v2, v1],
    members: [
      { user_id: "mock-founder", full_name: "Elena Rostova", role: "owner", joined_at: day(-30), email: "founder@demo.crowdraise.app" },
      { user_id: "u7", full_name: "Sam Editor", role: "editor", joined_at: day(-10), email: "sam@demo.crowdraise.app" },
    ],
    integrations: [
      {
        id: `int-${id}-jira`,
        startup_id: id,
        provider: "jira",
        status: "connected",
        account_name: `${name} Engineering`,
        account_ref: "jira-cloud-01",
        scopes: ["read:jira-work"],
        resources: [{ id: "proj-1", name: "Core Platform", type: "project" }],
        last_synced_at: day(-1),
        last_error: "",
        created_at: day(-14),
        updated_at: day(-1),
      },
    ],
    progress: {
      startup_id: id,
      jira: {
        sprint_name: "Sprint 24 — Settlement v2",
        sprint_start: day(-10),
        sprint_end: day(4),
        completion_pct: "78",
        completion_basis: "story_points",
        velocity: [
          { sprint: "S21", points: 34 },
          { sprint: "S22", points: 38 },
          { sprint: "S23", points: 41 },
          { sprint: "S24", points: 32 },
        ],
        open_issues: 6,
        blockers: [],
        recent_issues: [
          { key: "ENG-412", summary: "Idempotent ACH webhook processor", status: "Done", assignee_name: "Sam Rivera", updated_at: day(-1), url: null },
          { key: "ENG-418", summary: "SOC 2 evidence export bundle", status: "In Progress", assignee_name: "Elena Rostova", updated_at: day(0), url: null },
        ],
      },
      notion: null,
      indicator: "on_track",
      fetched_at: day(0),
      stale: false,
      connections: { jira: `int-${id}-jira`, notion: null },
    },
  };
};

const makeContractState = (
  id: string,
  dealId: string,
  startupId: string,
  startupName: string,
  status: ContractDetail["status"],
  over: Partial<ContractDetail> = {},
): MockContractState => {
  const detail: ContractDetail = {
    id,
    deal_id: dealId,
    title: `${startupName} investment agreement`,
    status,
    status_version: 3,
    on_hold: false,
    hold_source: null,
    funding_mode: "phased",
    currency: "USD",
    amount_minor: 95000000,
    startup: { id: startupId, name: startupName },
    counterpart: { id: "u2", full_name: "Marcus Vance", role: "investor" },
    // The same ids as `meFor`, so the demo user is a party to the contract.
    founder: { id: "mock-founder", full_name: "Elena Rostova" },
    investor: { id: "mock-investor", full_name: "Marcus Vance" },
    summary_version: 2,
    version: 1,
    terms_snapshot: {
      instrument: "safe",
      investment_amount: 95000000,
      valuation_cap: 1000000000,
      cooling_off_days: 14,
      fees: { investor_pct: "1.00", founder_pct: "2.00" },
    },
    template_key: "yc_safe_post_money",
    template_version: 1,
    term_end_date: day(365),
    cooling_off_days: 14,
    cooling_off_started_at: status === "COOLING_OFF" ? day(-2) : null,
    esign_envelope_id: status === "DRAFT" ? "" : `env_${id.slice(0, 8)}`,
    created_at: day(-20),
    updated_at: day(-1),
    countdowns: { cooling_off_ends_at: status === "COOLING_OFF" ? day(12) : null, cooling_off_started_at: status === "COOLING_OFF" ? day(-2) : null, cooling_off_days: 14 },
    pending_termination: null,
    open_dispute: status === "DISPUTED" ? { id: `disp-${id}`, kind: "standard", subject_type: "contract", status: "open" } : null,
    ...over,
  };

  const draftV1: ContractDraftVersion = {
    version: 1,
    content: `${startupName} Investment Agreement — Version 1`,
    clauses: [
      { id: "cl-1", title: "Investment Amount & Instrument", category: "investment", body: "Investor commits $950,000 USD under a Post-Money SAFE with a $10,000,000 valuation cap." },
      { id: "cl-2", title: "Phased Funding & Milestones", category: "milestones", body: "Funds release in two equal tranches upon completion of SOC 2 Type II audit and enterprise pilot." },
      { id: "cl-3", title: "Cooling-Off & Governing Law", category: "cooling_off", body: "14-day cooling-off window governed by the laws of the State of Delaware." },
    ],
    draft_source: "ai_generated",
    ai_generated: true,
    legal_review_status: status === "DRAFT" ? "unreviewed_ai_draft" : "legally_reviewed_final",
    is_legally_reviewed: status !== "DRAFT",
    is_mutually_approved: status !== "DRAFT",
    change_summary: "Initial draft generated from mutually confirmed deal terms.",
    created_by: { id: "u1", full_name: "Elena Rostova" },
    created_at: day(-18),
    superseded_at: null,
    finalized_at: status === "DRAFT" ? null : day(-15),
    transcript_message_count: 8,
    pdf_sha256: "mocksha2560001",
    scan_status: "clean",
    approvals: status === "DRAFT" ? [] : ["founder", "investor"],
    approval_details:
      status === "DRAFT"
        ? []
        : [
            { party: "founder", approved_by_name: "Elena Rostova", approved_at: day(-16) },
            { party: "investor", approved_by_name: "Marcus Vance", approved_at: day(-15) },
          ],
  };

  const phases: Phase[] = [
    {
      seq: 1,
      amount_minor: 47500000,
      investor_fee_minor: 475000,
      processing_cost_minor: 2500,
      total_charged_minor: 47975000,
      amount_due_minor: 47977500,
      currency: "USD",
      due_at: day(-10),
      opens_at: day(-17),
      grace_ends_at: day(-3),
      status: "paid",
      payment_started_at: day(-12),
      paid_at: day(-9),
      failure_reason: null,
      failure_kind: null,
      blocked_reason: null,
      refunded_minor: 0,
    },
    {
      seq: 2,
      amount_minor: 47500000,
      investor_fee_minor: 475000,
      processing_cost_minor: 2500,
      total_charged_minor: 47975000,
      amount_due_minor: 47977500,
      currency: "USD",
      due_at: day(6),
      opens_at: day(-1),
      grace_ends_at: day(13),
      status: "scheduled",
      payment_started_at: null,
      paid_at: null,
      failure_reason: null,
      failure_kind: null,
      blocked_reason: null,
      refunded_minor: 0,
    },
  ];

  const disputes: Dispute[] =
    status === "DISPUTED"
      ? [
          {
            id: `disp-${id}`,
            subject_type: "contract",
            subject_id: id,
            contract_id: id,
            kind: "standard",
            status: "open",
            raised_by_id: "u2",
            other_party_id: "u1",
            requested_outcome: "partial_release",
            reason: "Milestone 2 evidence requires additional SOC 2 auditor sign-off.",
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
            created_at: day(-2),
          },
        ]
      : [];

  return {
    detail,
    history: [
      { id: `tr-${id}-1`, from_status: null, to_status: "DRAFT", event: "contract.created", label: "Contract drafted", actor_kind: "system", actor_id: null, reason: "Deal finalized", status_version: 1, created_at: day(-20) },
      { id: `tr-${id}-2`, from_status: "DRAFT", to_status: "PENDING_SIGNATURES", event: "contract.sent", label: "Sent for e-signature", actor_kind: "user", actor_id: "u1", reason: "Both parties approved draft", status_version: 2, created_at: day(-15) },
      { id: `tr-${id}-3`, from_status: "PENDING_SIGNATURES", to_status: status, event: "contract.signed", label: `Status updated to ${status}`, actor_kind: "webhook", actor_id: null, reason: "Signatures completed", status_version: 3, created_at: day(-12) },
    ],
    disputes,
    drafts: [draftV1],
    signatures: [
      { party: "founder", status: status === "DRAFT" ? "pending" : "signed", signed_at: status === "DRAFT" ? null : day(-14) },
      { party: "investor", status: status === "DRAFT" || status === "PENDING_SIGNATURES" ? "pending" : "signed", signed_at: status === "DRAFT" || status === "PENDING_SIGNATURES" ? null : day(-12) },
    ],
    held: { contract_id: id, balance_minor: 47500000, currency: "USD", status: "open", ready: true },
    phases,
    fees: {
      contract_id: id,
      frozen: true,
      currency: "USD",
      platform_fee_investor_pct: "1.00",
      platform_fee_founder_pct: "2.00",
      investor_fees_minor: 950000,
      founder_fees_minor: 1900000,
      investor_fees_paid_minor: 475000,
      investor_fees_refunded_minor: 0,
      founder_fees_taken_minor: 0,
      per_phase: [
        { seq: 1, amount_minor: 47500000, fee_minor: 475000, status: "paid" },
        { seq: 2, amount_minor: 47500000, fee_minor: 475000, status: "scheduled" },
      ],
      per_milestone: [
        { seq: 1, release_amount_minor: 47500000, fee_minor: 950000, net_to_founder_minor: 46550000 },
        { seq: 2, release_amount_minor: 47500000, fee_minor: 950000, net_to_founder_minor: 46550000 },
      ],
    },
    refunds: [],
    milestones: [
      mockMilestone(id, 1, "SOC 2 audit", day(-1), ["ACTIVE", "DISPUTED"].includes(status)),
      mockMilestone(id, 2, "First 20 paying customers", day(60), false),
    ],
  };
};

/** Two equal releases of 47.5M cents with the contract's 2% founder fee. */
const mockMilestone = (contractId: string, seq: number, title: string, due: string, sent: boolean): Milestone => ({
  id: `ms-${contractId}-${seq}`,
  seq,
  title,
  description: seq === 1 ? "An independent auditor issues the SOC 2 Type II report." : "Twenty customers have paid at least one invoice.",
  status: sent ? "submitted" : "pending",
  currency: "USD",
  release_amount_minor: 47500000,
  released_amount_minor: 0,
  founder_fee_minor: 950000,
  net_to_founder_minor: 46550000,
  due_at: due,
  submitted_at: sent ? day(-2) : null,
  review_deadline_at: sent ? day(5) : null,
  decided_at: null,
  decision_reason: "",
  evidence: sent ? { text: "The audit is complete. The auditor's report is attached.", documents: [{ id: `doc-${contractId}`, filename: "soc2-report.pdf", size_bytes: 248133, content_type: "application/pdf" }] } : null,
  is_overdue: false,
  release: null,
  payout_hold_until: null,
});

const makeDealState = (
  id: string,
  status: DealDetail["status"],
  startupId: string,
  startupName: string,
  role: MockRole,
  hasSummary: boolean,
): MockDealState => {
  const myParty = role === "founder" ? "founder" : "investor";
  const detail: DealDetail = {
    id,
    status,
    version: 2,
    my_party: myParty,
    startup: {
      id: startupId,
      name: startupName,
      industry: "fintech",
      stage: "mvp",
      funding_ask_minor: 1000000000,
      equity_offered_pct: "10.00",
      currency: "USD",
    },
    counterpart: myParty === "founder" ? { id: "u2", full_name: "Marcus Vance", party: "investor" } : { id: "u1", full_name: "Elena Rostova", party: "founder" },
    founder: { id: "u1", full_name: "Elena Rostova" },
    investor: { id: "u2", full_name: "Marcus Vance" },
    last_message: { seq: 2, sender_kind: "investor", preview: "Can we move the valuation cap to $8M?", created_at: day(-1) },
    unread_count: 1,
    contract_id: null,
    created_at: day(-9),
    updated_at: day(-1),
    abandoned_by: null,
    abandoned_reason: null,
    abandoned_at: null,
    last_message_seq: 2,
    my_last_read_seq: 1,
    has_summary: hasSummary,
  };

  const terms: Term[] = [
    { key: "instrument", label: "Instrument", value: "safe", state: "confirmed", version: 1, proposed_by: "founder", founder_agreed: true, investor_agreed: true, discussion_count: 1, updated_at: day(-3) },
    { key: "investment_amount", label: "Investment amount", value: 50000000, state: "under_discussion", version: 2, proposed_by: "investor", founder_agreed: false, investor_agreed: true, discussion_count: 2, updated_at: day(-1) },
    { key: "valuation_cap", label: "Valuation cap", value: 800000000, state: "pending", version: 1, proposed_by: "investor", founder_agreed: false, investor_agreed: true, discussion_count: 0, updated_at: day(-1) },
  ];

  const summary: Summary | null = hasSummary
    ? {
        id: `sum-${id}`,
        deal_id: id,
        version: 1,
        status: "draft",
        terms: { instrument: "safe", investment_amount: 50000000, valuation_cap: 800000000, funding_mode: "phased", cooling_off_days: 14 },
        term_sources: { instrument: "confirmed", investment_amount: "extracted", valuation_cap: "extracted" },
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
        ai_filled_keys: ["cooling_off_days"],
        created_by_party: myParty,
        superseded_reason: null,
        created_at: day(-1),
      }
    : null;

  return {
    detail,
    messages: [
      { id: `${id}-m1`, deal_id: id, seq: 1, sender_kind: "founder", sender_id: "u1", body: `Welcome! Happy to discuss ${startupName} and our round terms.`, client_id: null, meta: {}, hidden: false, created_at: day(-2) },
      { id: `${id}-m2`, deal_id: id, seq: 2, sender_kind: "investor", sender_id: "u2", body: "Can we move the valuation cap to $8M?", client_id: null, meta: {}, hidden: false, created_at: day(-1) },
    ],
    offers: [
      {
        id: `off-${id}-1`,
        deal_id: id,
        version: 1,
        proposed_by: "investor",
        investment_amount_minor: 50000000,
        currency: "USD",
        auto_calculated_equity_pct: "5.00",
        equity_pct: "5.00",
        is_custom_equity: false,
        note: "Initial term offer for seed tranche.",
        status: "pending",
        responded_by: null,
        responded_at: null,
        rejection_reason: "",
        created_at: day(-1),
      },
    ],
    terms,
    positions: [],
    agentOutputs: [
      {
        id: `ao-${id}-1`,
        run_id: `run-${id}-1`,
        kind: "analysis",
        content: { text: "Valuation cap of $8M aligns with comparable Series A/Seed fintech rounds at 10% equity." },
        status: "shown",
        ai_generated: true,
        ai_model: "mock-llm",
        ai_prompt_version: "1",
        advisory_scope: "information_only",
        created_at: day(-1),
        used_at: null,
      },
    ],
    summary,
  };
};

const makeKnowledge = (id: string, title: string, over: Partial<KnowledgeDoc> = {}): KnowledgeDoc => ({
  id,
  title,
  source: "CrowdRaise curated summary",
  topic: "fundraising",
  status: "indexed",
  failure_code: null,
  chunk_count: 4,
  curated: true,
  created_by: null,
  created_at: day(-20),
  indexed_at: day(-20),
  ...over,
});

const makeMentor = (): MockState["mentor"][string] => ({
  messages: [
    {
      id: "mm2",
      role: "assistant",
      content: "Ask about what people did last month, not about what they might do. Keep each call to 30 minutes and write down exact words.",
      steps: [
        { text: "Interview 10 finance leads", measurable_outcome: "10 interviews logged by Friday", item_id: "mi1", linked_existing: false },
        { text: "Rank the problems you heard", measurable_outcome: "Top 3 problems with a count for each", item_id: "mi2", linked_existing: false },
      ],
      route: "kb",
      confidence: 0.81,
      citations: [{ type: "chunk", ref: "kb_doc:kb2#1", title: "Customer discovery interviews", snippet: "Ask about past behaviour. Opinions about the future are weak evidence." }],
      ai_generated: true,
      ai_model: "mock",
      ai_prompt_version: "mentor_answer@v3",
      advisory_scope: "information_only",
      created_at: day(-9),
    },
    { id: "mm1", role: "user", content: "How do I run customer discovery interviews?", steps: [], route: null, confidence: null, citations: [], ai_generated: false, ai_model: "", ai_prompt_version: "", advisory_scope: null, created_at: day(-9) },
  ],
  items: [
    { id: "mi2", text: "Rank the problems you heard", measurable_outcome: "Top 3 problems with a count for each", status: "done", source_message: "mm2", completed_at: day(-2), created_at: day(-9), status_changed_at: day(-2), age_days: null },
    { id: "mi1", text: "Interview 10 finance leads", measurable_outcome: "10 interviews logged by Friday", status: "open", source_message: "mm2", completed_at: null, created_at: day(-9), status_changed_at: null, age_days: 9 },
  ],
});

export function createMockState(role: MockRole): MockState {
  const active = makeContractState(CID2, "d2", "s2", "Helios Robotics", "ACTIVE", { title: "Helios Robotics investment agreement" });
  // The administrator sees the same milestone after the investor missed the review deadline.
  if (role === "admin") Object.assign(active.milestones[0]!, { status: "escalated", review_deadline_at: day(-1) });
  const s1 = makeStartupState("s1", "LedgerMesh AI", "ledgermesh-ai", "Ledger automation", "fintech", "series_a", 800000000, "10.00", true);
  const s2 = makeStartupState("s2", "Helios Robotics", "helios-robotics", "Vision-guided picking cells for cold-chain logistics", "cleantech", "growth", 350000000, "8.00", true);
  const s3 = makeStartupState("s3", "Veridian BioCompute", "veridian-biocompute", "Deterministic protein-folding pipelines for biotech R&D", "healthtech", "idea", 150000000, "12.00", false);

  const k1List: AdminVerificationListItem = {
    id: "k1",
    user: { id: "u7", full_name: "Meridian Institutional", role: "investor", country: "US", state: "NY" },
    status: "needs_review",
    attempt: 1,
    id_document_type: "passport",
    check_mode: "auto",
    confidence: "0.78",
    checks_summary: { pass: 3, fail: 0, uncertain: 1 },
    queued_at: day(-6),
    created_at: day(-6),
    business_days_waiting: 4,
  };
  const k1Detail: AdminVerificationDetail = {
    id: "k1",
    status: "needs_review",
    attempt: 1,
    id_document_type: "passport",
    check_mode: "auto",
    checks: {
      document_authenticity: { result: "pass", detail: "Passport MRZ checksum verified." },
      face_match: { result: "uncertain", detail: "Lighting glare on selfie requires manual review." },
      liveness: { result: "pass", detail: "Head-turn liveness passed." },
    },
    confidence: "0.78",
    threshold: "0.85",
    reason: "",
    requested_documents: [],
    reviewer: null,
    decided_at: null,
    queued_at: day(-6),
    pending_notice_sent_at: null,
    images_deleted_at: null,
    documents: {
      id_front: { id: "doc-k1-front", available: true },
      id_back: { id: "doc-k1-back", available: true },
      selfie: { id: "doc-k1-selfie", available: true },
    },
    applicant: {
      id: "u7",
      full_name: "Meridian Institutional",
      role: "investor",
      status: "pending_verification",
      country: "US",
      state: "NY",
      date_of_birth: "1988-04-12",
      profile: { headline: "Managing Partner at Meridian Ventures", investor_type: "institutional" },
    },
    cv: { latest_extraction_status: "applied", applied_fields: ["headline", "background"] },
    history: [{ id: "k1", attempt: 1, status: "needs_review", reason: "Queued for manual review", decided_at: null }],
  };

  return {
    role,
    notifications: [
      {
        id: "n1",
        type: "contract.state",
        payload: { contract_id: CID },
        title: "Contract status updated",
        body: "LedgerMesh AI investment agreement is awaiting funding.",
        path: `/contracts/${CID}`,
        read_at: null,
        created_at: day(-1),
      },
      {
        id: "n2",
        type: "deal.message",
        payload: { deal_id: "d1" },
        title: "New message in PayGrid deal room",
        body: "Marcus Vance asked about the valuation cap.",
        path: "/deals/d1",
        read_at: null,
        created_at: day(-2),
      },
      {
        id: "n3",
        type: "milestone.submitted",
        payload: { contract_id: CID },
        title: "Milestone 2 submitted",
        body: "SOC 2 audit evidence is ready for review.",
        path: `/contracts/${CID}`,
        read_at: day(-3),
        created_at: day(-3),
      },
    ],
    notificationPreferences: [
      { event_type: "deal.message", title: "New deal room message", category: "deals", category_title: "Deals", channels: ["in_app", "email", "push"], mandatory: false, in_app: true, email: true, push: false },
      { event_type: "contract.state", title: "Contract status changes", category: "contracts", category_title: "Contracts", channels: ["in_app", "email", "push"], mandatory: true, in_app: true, email: true, push: true },
      { event_type: "funding.phase_due", title: "Payment phase reminders", category: "funding", category_title: "Funding", channels: ["in_app", "email"], mandatory: true, in_app: true, email: true, push: false },
    ],
    matchingPreferences: {
      industries: ["fintech", "cleantech"],
      stages: ["mvp", "growth"],
      ticket_min_minor: 2500000,
      ticket_max_minor: 25000000,
      currency: "USD",
      risk_appetite: "medium",
      profile_completeness_pct: 85,
      profile_complete: false,
      missing_fields: [],
    },
    wizard: {
      steps: [
        { key: "basics", status: "completed" },
        { key: "background", status: "completed" },
        ...(role === "founder" ? [{ key: "startup_history" as const, status: "completed" as const }] : []),
        ...(role === "investor" ? [{ key: "preferences" as const, status: "completed" as const }] : []),
        { key: "cv", status: "completed" },
        { key: "identity", status: "completed" },
      ],
      current_step: "identity",
      progress_pct: 100,
      next_step: null,
    },
    profile: {
      role: role === "admin" ? "founder" : role,
      profile: {
        full_name: NAMES[role],
        country: "US",
        state: "CA",
        phone: "+1-415-555-0142",
        date_of_birth: "1990-05-14",
        headline: role === "investor" ? "General Partner, Seed & Series A Fintech" : "Founder & CEO at LedgerMesh AI",
        background: "10+ years building institutional financial infrastructure and compliance systems.",
        skills: ["Fintech", "Payments", "Distributed Systems"],
        education: [{ institution: "Stanford University", degree: "MS Computer Science", year: 2014 }],
        startup_history: role === "founder" ? [{ name: "ClearLedger", role: "CTO", years: 4, outcome: "Acquired" }] : null,
        links: { linkedin: "https://linkedin.com/in/demo", website: "https://crowdraise.app", github: "https://github.com/crowdraise" },
        investor_type: "accredited",
        industries: ["fintech", "cleantech"],
        stages: ["mvp", "series_a"],
        ticket_min_minor: 2500000,
        ticket_max_minor: 25000000,
        currency: "USD",
        risk_appetite: "medium",
      },
      completeness_pct: 100,
      missing_fields: [],
    },
    eligibility: {
      eligible: true,
      reason: null,
      country: "US",
      state: "CA",
      supported_countries: ["US", "CA", "GB"],
      message: null,
    },
    documents: {},
    cvExtractions: {},
    verificationCase: {
      id: "vc-mock-1",
      status: "approved",
      attempt: 1,
      id_document_type: "passport",
      reason: "",
      requested_documents: [],
      submitted_at: day(-10),
      decided_at: day(-9),
      pending_notice_sent: false,
    },
    adminVerifications: { k1: { list: k1List, detail: k1Detail } },
    startups: { s1, s2, s3 },
    mentor: { s1: makeMentor() },
    dist: makeDistState(),
    knowledge: [
      makeKnowledge("kb3", "Hiring first engineers", { source: "Team note", topic: "other", status: "pending", chunk_count: 0, curated: false, created_by: { id: "mock-admin", full_name: NAMES.admin }, created_at: day(0), indexed_at: null }),
      makeKnowledge("kb4", "Scanned term sheet", { source: "Upload", topic: "legal_us", status: "failed", failure_code: "empty_text", chunk_count: 0, curated: false, created_by: { id: "mock-admin", full_name: NAMES.admin }, created_at: day(-1), indexed_at: null }),
      makeKnowledge("kb2", "Customer discovery interviews", { topic: "pmf" }),
      makeKnowledge("kb1", "SAFE basics", { topic: "legal_us", chunk_count: 5 }),
    ],
    deals: {
      d1: makeDealState("d1", "open", "s1", "LedgerMesh AI", role, false),
      d2: makeDealState("d2", "summary_pending", "s2", "Helios Robotics", role, true),
    },
    contracts: {
      [CID]: makeContractState(CID, "d1", "s1", "LedgerMesh AI", "AWAITING_FUNDING", { on_hold: true, hold_source: "admin" }),
      [CID2]: active,
      [CID3]: makeContractState(CID3, "d3", "s3", "Veridian BioCompute", "DISPUTED", { title: "Veridian BioCompute investment agreement" }),
    },
  };
}
