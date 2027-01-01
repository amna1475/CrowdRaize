import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { err, me, mockApi, renderApp, resetApp, tokens } from "@/test/utils";
import type { Me } from "@/stores/auth";
import { routeForUser } from "@/lib/session";
import { checkFile } from "./upload";

const createLandmarker = vi.hoisted(() => vi.fn());
vi.mock("@mediapipe/tasks-vision", () => ({
  FilesetResolver: { isSimdSupported: async () => true },
  FaceLandmarker: { createFromOptions: createLandmarker },
}));

beforeEach(() => {
  vi.unstubAllGlobals();
  createLandmarker.mockReset();
  resetApp();
});

const user = (over: Partial<Me> = {}) => me({ role: "founder", status: "pending_onboarding", next_step: "basics", ...over });
const signedIn = (u: Me) => ({ "POST /auth/token/refresh": { body: tokens(u) } });
const wizard = (over: Record<string, unknown> = {}) => ({
  steps: [{ key: "basics", status: "pending" }, { key: "background", status: "pending" }, { key: "startup_history", status: "pending" }, { key: "cv", status: "pending" }, { key: "identity", status: "pending" }],
  current_step: "basics", progress_pct: 0, next_step: "basics", ...over,
});
const profile = (role: string, p: Record<string, unknown> = {}) => ({ role, profile: { full_name: "Elena Rostova", country: null, state: "", phone: null, date_of_birth: null, ...p }, completeness_pct: 10, missing_fields: [] });
const elig = { eligible: true, reason: null, country: "US", state: "CA", supported_countries: ["US"], message: null };

describe("routing by next_step", () => {
  it.each([["basics", "/onboarding"], ["identity", "/onboarding"], ["await_verification", "/onboarding"], ["verify_email", "/verify-email"], ["choose_role", "/choose-role"], [null, "/app"]])("%s -> %s", (step, to) => {
    expect(routeForUser(me({ next_step: step }))).toBe(to);
  });

  it("opens the screen for the current step", async () => {
    mockApi({ ...signedIn(user({ next_step: "background" })), "GET /onboarding/state": { body: wizard() }, "GET /onboarding/profile": { body: profile("founder") } });
    renderApp("/onboarding");
    expect(await screen.findByRole("heading", { name: /your background/i })).toBeInTheDocument();
  });

  it("waiting accounts land on the status page", async () => {
    mockApi({ ...signedIn(user({ status: "pending_verification", next_step: "await_verification" })), "GET /onboarding/state": { body: wizard() }, "GET /onboarding/verification": { body: { id: "c1", status: "needs_review", attempt: 1, id_document_type: "passport", reason: "", requested_documents: [], submitted_at: "2026-12-06T10:00:00Z", decided_at: null, pending_notice_sent: false } }, "GET /onboarding/eligibility": { body: elig } });
    renderApp("/onboarding");
    expect(await screen.findByText(/documents are in review/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /let's fund your startup/i })).not.toBeInTheDocument();
  });

  it("active users do not see onboarding", async () => {
    mockApi({ ...signedIn(me({ status: "active" })) });
    renderApp("/onboarding/basics");
    expect(await screen.findByRole("heading", { name: /fundraising command center/i })).toBeInTheDocument();
  });
});

describe("basics", () => {
  const base = () => ({ ...signedIn(user()), "GET /onboarding/state": { body: wizard() }, "GET /onboarding/profile": { body: profile("founder") }, "GET /onboarding/eligibility": { body: elig } });

  it("validates before sending", async () => {
    const u = userEvent.setup();
    const api = mockApi(base());
    renderApp("/onboarding/basics");
    await u.click(await screen.findByRole("button", { name: /save and continue/i }));
    expect(await screen.findByText(/choose your country/i)).toBeInTheDocument();
    expect(screen.getByText(/enter your date of birth/i)).toBeInTheDocument();
    expect(api.find("PATCH", "/onboarding/profile")).toHaveLength(0);
  });

  it("saves, completes the step and moves on", async () => {
    const u = userEvent.setup();
    let patch: Record<string, unknown> = {};
    const next = user({ next_step: "background" });
    const api = mockApi({
      ...base(),
      "PATCH /onboarding/profile": (r) => ((patch = r.body), { body: profile("founder") }),
      "POST /onboarding/steps/basics/complete": { body: wizard({ next_step: "background" }) },
      "GET /auth/me": { body: next },
      "GET /onboarding/profile": { body: profile("founder") },
    });
    renderApp("/onboarding/basics");
    await u.selectOptions(await screen.findByLabelText(/^country/i), "US");
    await u.selectOptions(await screen.findByLabelText(/^state/i), "CA");
    await u.type(screen.getByLabelText(/date of birth/i), "1990-04-12");
    await u.click(screen.getByRole("button", { name: /save and continue/i }));
    await waitFor(() => expect(patch).toEqual({ full_name: "Elena Rostova", country: "US", state: "CA", phone: null, date_of_birth: "1990-04-12" }));
    expect(await screen.findByRole("heading", { name: /your background/i })).toBeInTheDocument();
    expect(api.find("POST", "/onboarding/steps/basics/complete")).toHaveLength(1);
  });

  it("shows server field errors, such as under-age", async () => {
    const u = userEvent.setup();
    mockApi({ ...base(), "PATCH /onboarding/profile": err(400, "validation_error", "Invalid input.", { fields: { date_of_birth: ["You must be at least 18 to use CrowdRaise."] } }) });
    renderApp("/onboarding/basics");
    await u.selectOptions(await screen.findByLabelText(/^country/i), "GB");
    await u.type(screen.getByLabelText(/date of birth/i), "2015-01-01");
    await u.click(screen.getByRole("button", { name: /save and continue/i }));
    expect(await screen.findByText(/at least 18/i)).toBeInTheDocument();
  });

  it("explains US-only availability for other countries without blocking", async () => {
    const u = userEvent.setup();
    mockApi({ ...base(), "GET /onboarding/eligibility": { body: { ...elig, eligible: false, reason: "country_not_supported", message: "Investing and fundraising on CrowdRaise are currently available to US residents only." } } });
    renderApp("/onboarding/basics");
    await u.selectOptions(await screen.findByLabelText(/^country/i), "GB");
    expect(await screen.findByText(/us residents only for now/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /save and continue/i })).toBeEnabled();
  });
});

describe("role-specific steps", () => {
  it("applies the chosen CV suggestions without clearing unsaved background fields", async () => {
    const u = userEvent.setup();
    let saved = profile("founder");
    const cv = {
      id: "cv1", status: "extracted", truncated: false,
      diff: { background: { current: null, suggested: "Built inventory software." } },
    };
    const requests = mockApi({
      ...signedIn(user({ next_step: "background" })),
      "GET /onboarding/state": { body: wizard() },
      "GET /onboarding/profile": () => ({ body: saved }),
      "POST /onboarding/documents": { status: 201, body: { document_id: "d1", upload_url: "https://s3.test/bucket", fields: {} } },
      "POST /bucket": { status: 204 },
      "POST /onboarding/documents/d1/complete": { body: { id: "d1", scan_status: "pending" } },
      "GET /files/d1": { body: { id: "d1", scan_status: "clean" } },
      "POST /onboarding/documents/d1/cv-map": { status: 202, body: { cv_extraction_id: "cv1", status: "pending" } },
      "GET /onboarding/cv/cv1": { body: cv },
      "POST /onboarding/cv/cv1/apply": () => {
        saved = profile("founder", { background: "Built inventory software." });
        return { body: saved };
      },
    });
    renderApp("/onboarding/background");
    await u.type(await screen.findByLabelText("Headline"), "My unfinished headline");
    await u.upload(screen.getByLabelText("CV", { exact: true }), new File(["sample CV"], "cv.pdf", { type: "application/pdf" }));
    await u.click(await screen.findByRole("button", { name: "Use selected" }));
    await waitFor(() => expect(screen.getByLabelText("About you")).toHaveValue("Built inventory software."));
    expect(screen.getByLabelText("Headline")).toHaveValue("My unfinished headline");
    expect(requests.find("POST", "/onboarding/cv/cv1/apply")[0]?.body).toEqual({ accepted: { background: "Built inventory software." } });
  });

  it("investor background asks for type, not skills", async () => {
    mockApi({ ...signedIn(user({ role: "investor", next_step: "background" })), "GET /onboarding/state": { body: wizard() }, "GET /onboarding/profile": { body: profile("investor") } });
    renderApp("/onboarding/background");
    expect(await screen.findByLabelText(/investor type/i)).toBeInTheDocument();
    expect(screen.queryByLabelText(/skills/i)).not.toBeInTheDocument();
  });

  it("engineers get no CV import", async () => {
    mockApi({ ...signedIn(user({ role: "engineer", next_step: "background" })), "GET /onboarding/state": { body: wizard() }, "GET /onboarding/profile": { body: profile("engineer") } });
    renderApp("/onboarding/background");
    await screen.findByLabelText(/headline/i);
    expect(screen.queryByText(/from your cv/i)).not.toBeInTheDocument();
  });

  it("sends skills as a de-duplicated list", async () => {
    const u = userEvent.setup();
    let patch: Record<string, unknown> = {};
    mockApi({
      ...signedIn(user({ next_step: "background" })), "GET /onboarding/state": { body: wizard() }, "GET /onboarding/profile": { body: profile("founder") },
      "PATCH /onboarding/profile": (r) => ((patch = r.body), { body: profile("founder") }),
      "POST /onboarding/steps/background/complete": { body: wizard() }, "GET /auth/me": { body: user({ next_step: "startup_history" }) },
    });
    renderApp("/onboarding/background");
    await u.type(await screen.findByLabelText(/headline/i), "Ex-Stripe");
    await u.type(screen.getByLabelText(/about you/i), "Ten years in treasury.");
    await u.type(screen.getByLabelText(/^skills/i), "Python, Sales, Python, ");
    await u.click(screen.getByRole("button", { name: /save and continue/i }));
    await waitFor(() => expect(patch).toMatchObject({ headline: "Ex-Stripe", skills: ["Python", "Sales"], links: {}, education: [] }));
  });

  it("founder history distinguishes 'none' ([]) from unanswered", async () => {
    const u = userEvent.setup();
    let patch: Record<string, unknown> = {};
    mockApi({
      ...signedIn(user({ next_step: "startup_history" })), "GET /onboarding/state": { body: wizard() }, "GET /onboarding/profile": { body: profile("founder", { startup_history: null }) },
      "PATCH /onboarding/profile": (r) => ((patch = r.body), { body: profile("founder") }),
      "POST /onboarding/steps/startup_history/complete": { body: wizard() }, "GET /auth/me": { body: user({ status: "pending_verification", next_step: "identity" }) },
    });
    renderApp("/onboarding/history");
    await u.click(await screen.findByRole("button", { name: /save and continue/i }));
    expect(await screen.findByText(/choose whether you have founded/i)).toBeInTheDocument();
    await u.click(screen.getByLabelText(/no, this is my first/i));
    await u.click(screen.getByRole("button", { name: /save and continue/i }));
    await waitFor(() => expect(patch).toEqual({ startup_history: [] }));
  });

  it("investor preferences send USD as integer cents", async () => {
    const u = userEvent.setup();
    let patch: Record<string, unknown> = {};
    mockApi({
      ...signedIn(user({ role: "investor", next_step: "preferences" })), "GET /onboarding/state": { body: wizard() }, "GET /onboarding/profile": { body: profile("investor") },
      "PATCH /onboarding/profile": (r) => ((patch = r.body), { body: profile("investor") }),
      "POST /onboarding/steps/preferences/complete": { body: wizard() }, "GET /auth/me": { body: user({ role: "investor", next_step: "identity", status: "pending_verification" }) },
    });
    renderApp("/onboarding/preferences");
    await u.click(await screen.findByRole("button", { name: "Fintech" }));
    await u.click(screen.getByRole("button", { name: "MVP" }));
    await u.type(screen.getByLabelText(/smallest cheque/i), "25,000");
    await u.type(screen.getByLabelText(/largest cheque/i), "250000.50");
    await u.selectOptions(screen.getByLabelText(/risk appetite/i), "medium");
    await u.click(screen.getByRole("button", { name: /save and continue/i }));
    await waitFor(() => expect(patch).toEqual({ industries: ["fintech"], stages: ["mvp"], ticket_min_minor: 2500000, ticket_max_minor: 25000050, currency: "USD", risk_appetite: "medium" }));
  });

  it("rejects a maximum below the minimum before sending", async () => {
    const u = userEvent.setup();
    const api = mockApi({ ...signedIn(user({ role: "investor", next_step: "preferences" })), "GET /onboarding/state": { body: wizard() }, "GET /onboarding/profile": { body: profile("investor") } });
    renderApp("/onboarding/preferences");
    await u.click(await screen.findByRole("button", { name: "Fintech" }));
    await u.click(screen.getByRole("button", { name: "MVP" }));
    await u.type(screen.getByLabelText(/smallest cheque/i), "100000");
    await u.type(screen.getByLabelText(/largest cheque/i), "5000");
    await u.selectOptions(screen.getByLabelText(/risk appetite/i), "low");
    await u.click(screen.getByRole("button", { name: /save and continue/i }));
    expect(await screen.findByText(/maximum must be at least the minimum/i)).toBeInTheDocument();
    expect(api.find("PATCH", "/onboarding/profile")).toHaveLength(0);
  });
});

describe("identity", () => {
  const png = (name: string) => new File([new Uint8Array([137, 80, 78, 71])], name, { type: "image/png" });
  const waiting = user({ status: "pending_verification", next_step: "identity" });

  function mockLiveCamera(opts: { denied?: boolean; sidewaysOnly?: boolean } = {}) {
    const stop = vi.fn();
    const getUserMedia = opts.denied
      ? vi.fn().mockRejectedValue(new DOMException("Denied", "NotAllowedError"))
      : vi.fn().mockResolvedValue({ getTracks: () => [{ stop }] });
    vi.stubGlobal("navigator", { ...navigator, mediaDevices: { getUserMedia } });

    Object.defineProperty(HTMLMediaElement.prototype, "readyState", { configurable: true, get: () => 4 });
    Object.defineProperty(HTMLVideoElement.prototype, "videoWidth", { configurable: true, get: () => 640 });
    Object.defineProperty(HTMLVideoElement.prototype, "videoHeight", { configurable: true, get: () => 480 });
    vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);

    let videoTime = 0;
    vi.spyOn(HTMLMediaElement.prototype, "currentTime", "get").mockImplementation(() => ++videoTime / 30);

    let tick = 0;
    const positions = [0, 0, 0, 0, 0, 0.19, 0.19, 0.19, -0.19, -0.19, -0.19, 0, 0, 0];
    const detectForVideo = vi.fn(() => {
      const offset = positions[Math.min(tick++, positions.length - 1)]!;
      // The raw camera uses the reverse of the mirror preview. A turn leaves the
      // eye midpoint fixed here, while a sideways translation moves all three points.
      const center = opts.sidewaysOnly ? 0.5 + offset : 0.5;
      const nose = opts.sidewaysOnly ? center : center + offset * 0.25;
      const face = Array.from({ length: 264 }, () => ({ x: 0, y: 0, z: 0 }));
      face[1] = { x: nose, y: 0.55, z: 0 };
      face[33] = { x: center - 0.125, y: 0.42, z: 0 };
      face[263] = { x: center + 0.125, y: 0.42, z: 0 };
      return { faceLandmarks: [face] };
    });
    createLandmarker.mockResolvedValue({ detectForVideo, close: vi.fn() });

    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation((() => ({
      save: vi.fn(),
      restore: vi.fn(),
      translate: vi.fn(),
      scale: vi.fn(),
      drawImage: vi.fn(),
    })) as unknown as typeof HTMLCanvasElement.prototype.getContext);

    vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation((cb) => {
      cb(new Blob([new Uint8Array([137, 80, 78, 71])], { type: "image/png" }));
    });
    URL.createObjectURL = vi.fn(() => "blob:selfie");
    URL.revokeObjectURL = vi.fn();

    return { stop, getUserMedia, detectForVideo };
  }

  it("checks file type and size before uploading", () => {
    expect(checkFile("id_front", new File(["x"], "a.pdf", { type: "application/pdf" }))).toMatch(/JPG or PNG/);
    expect(checkFile("id_front", png("a.png"))).toBeNull();
    expect(checkFile("cv", new File(["x"], "cv.pdf", { type: "application/pdf" }))).toBeNull();
    expect(checkFile("selfie", new File([new Uint8Array(9 * 1048576)], "big.png", { type: "image/png" }))).toMatch(/too large/);
  });

  it.each(["founder", "investor"] as const)("completes the head-turn check and submits all three images for the %s role", async (role) => {
    const u = userEvent.setup();
    const { stop } = mockLiveCamera();
    const roleWizard = wizard({ next_step: "identity" });
    if (role === "investor") {
      roleWizard.steps = roleWizard.steps.map((step) => step.key === "startup_history" ? { ...step, key: "preferences" } : step);
    }
    let submitted: Record<string, unknown> = {};
    const n = { id_front: 0, id_back: 0, selfie: 0 } as Record<string, number>;
    let kind = "";
    let sent = false;
    const caseBody = { id: "c1", status: "submitted", attempt: 1, id_document_type: "passport", reason: "", requested_documents: [], submitted_at: "2026-12-07T10:00:00Z", decided_at: null, pending_notice_sent: false };
    const api = mockApi({
      ...signedIn({ ...waiting, role }), "GET /onboarding/state": { body: roleWizard }, "GET /onboarding/verification": () => (sent ? { body: caseBody } : err(404, "not_found", "Not found.")),
      "POST /onboarding/documents": (r) => { kind = String(r.body.kind); n[kind]!++; return { status: 201, body: { document_id: `d-${kind}`, upload_url: "https://s3.test/bucket", fields: { key: `k-${kind}`, policy: "p" }, expires_at: "2026-12-07T10:00:00Z" } }; },
      "POST /bucket": { status: 204 },
      "POST /onboarding/documents/d-id_front/complete": { body: { id: "d-id_front", kind: "id_front", scan_status: "pending" } },
      "POST /onboarding/documents/d-id_back/complete": { body: { id: "d-id_back", kind: "id_back", scan_status: "pending" } },
      "POST /onboarding/documents/d-selfie/complete": { body: { id: "d-selfie", kind: "selfie", scan_status: "pending" } },
      "GET /files/d-id_front": { body: { id: "d-id_front", scan_status: "clean" } }, "GET /files/d-id_back": { body: { id: "d-id_back", scan_status: "clean" } }, "GET /files/d-selfie": { body: { id: "d-selfie", scan_status: "clean" } },
      "POST /onboarding/verification": (r) => ((submitted = r.body), (sent = true), { status: 201, body: caseBody }),
      "GET /auth/me": { body: user({ role, status: "pending_verification", next_step: "await_verification" }) }, "GET /onboarding/eligibility": { body: elig },
    });
    renderApp("/onboarding/identity");
    const submit = await screen.findByRole("button", { name: /submit for verification/i });
    expect(submit).toBeDisabled();
    expect(screen.getByRole("button", { name: /take selfie/i })).toBeDisabled();
    await u.selectOptions(screen.getByLabelText(/id type/i), "passport");
    await u.upload(screen.getByLabelText(/^ID, front/), png("front.png"));
    await u.upload(screen.getByLabelText(/^ID, back/), png("back.png"));

    await waitFor(() => expect(screen.getByText(/left movement verified/i)).toBeInTheDocument(), { timeout: 5000 });
    await waitFor(() => expect(screen.getByText(/right movement verified/i)).toBeInTheDocument(), { timeout: 5000 });
    const takeSelfie = screen.getByRole("button", { name: /take selfie/i });
    await waitFor(() => expect(takeSelfie).toBeEnabled(), { timeout: 5000 });
    await u.click(takeSelfie);

    await waitFor(() => expect(submit).toBeEnabled(), { timeout: 8000 });
    expect(stop).toHaveBeenCalled();
    const direct = api.calls.filter((c) => c.path === "/bucket");
    expect(direct).toHaveLength(3);
    expect(direct[0]!.init.credentials).toBeUndefined();
    expect(new Headers(direct[0]!.init.headers).has("Authorization")).toBe(false);
    await u.click(submit);
    await waitFor(() => expect(submitted).toEqual({ id_document_type: "passport", id_front: "d-id_front", id_back: "d-id_back", selfie: "d-selfie" }));
    expect(await screen.findByText(/documents are in review/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /let's fund your startup|go to your dashboard/i })).not.toBeInTheDocument();
  }, 20000);

  it("keeps the selfie locked when the face moves sideways without turning", async () => {
    const { detectForVideo } = mockLiveCamera({ sidewaysOnly: true });
    mockApi({
      ...signedIn(waiting),
      "GET /onboarding/state": { body: wizard({ next_step: "identity" }) },
      "GET /onboarding/verification": err(404, "not_found", "Not found."),
    });
    renderApp("/onboarding/identity");
    await waitFor(() => expect(detectForVideo.mock.calls.length).toBeGreaterThanOrEqual(14), { timeout: 3000 });
    expect(screen.queryByText(/left movement verified/i)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /take selfie/i })).toBeDisabled();
  });

  it("shows camera permission error and retry button when camera access is denied", async () => {
    mockLiveCamera({ denied: true });
    mockApi({
      ...signedIn(waiting),
      "GET /onboarding/state": { body: wizard({ next_step: "identity" }) },
      "GET /onboarding/verification": err(404, "not_found", "Not found."),
    });
    renderApp("/onboarding/identity");
    expect(await screen.findByText(/camera access was denied/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /retry camera/i })).toBeInTheDocument();
  });

  it("only asks for the requested documents after a document request", async () => {
    mockLiveCamera();
    mockApi({
      ...signedIn(waiting), "GET /onboarding/state": { body: wizard({ next_step: "identity" }) },
      "GET /onboarding/verification": { body: { id: "c1", status: "document_requested", attempt: 1, id_document_type: "passport", reason: "The selfie is blurry.", requested_documents: ["selfie"], submitted_at: "2026-12-06T10:00:00Z", decided_at: null, pending_notice_sent: false } },
    });
    renderApp("/onboarding/identity");
    expect(await screen.findByText(/the selfie is blurry/i)).toBeInTheDocument();
    expect(screen.getByText(/^selfie holding your id$/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /take selfie/i })).toBeInTheDocument();
    expect(screen.queryByLabelText(/^ID, front/)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/id type/i)).not.toBeInTheDocument();
  });

  it("surfaces a blocked scan on that file", async () => {
    const u = userEvent.setup();
    mockLiveCamera();
    mockApi({
      ...signedIn(waiting), "GET /onboarding/state": { body: wizard({ next_step: "identity" }) }, "GET /onboarding/verification": err(404, "not_found", "Not found."),
      "POST /onboarding/documents": { status: 201, body: { document_id: "d1", upload_url: "https://s3.test/bucket", fields: {}, expires_at: "x" } }, "POST /bucket": { status: 204 },
      "POST /onboarding/documents/d1/complete": { body: { id: "d1", scan_status: "pending" } }, "GET /files/d1": { body: { id: "d1", scan_status: "infected" } },
    });
    renderApp("/onboarding/identity");
    await u.upload(await screen.findByLabelText(/^ID, front/), png("front.png"));
    expect(await screen.findByText(/blocked by the security scan/i)).toBeInTheDocument();
  });

  it("goes to the status page when a case is already open", async () => {
    mockApi({
      ...signedIn(waiting), "GET /onboarding/state": { body: wizard() }, "GET /onboarding/eligibility": { body: elig },
      "GET /onboarding/verification": { body: { id: "c1", status: "submitted", attempt: 1, id_document_type: "passport", reason: "", requested_documents: [], submitted_at: "2026-12-06T10:00:00Z", decided_at: null, pending_notice_sent: false } },
    });
    renderApp("/onboarding/identity");
    expect(await screen.findByText(/documents are in review/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /let's fund your startup/i })).not.toBeInTheDocument();
  });
});

describe("status page", () => {
  const caseBody = (over: Record<string, unknown>) => ({ id: "c1", status: "rejected", attempt: 2, id_document_type: "passport", reason: "", requested_documents: [], submitted_at: "2026-12-06T10:00:00Z", decided_at: "2026-12-06T12:00:00Z", pending_notice_sent: true, ...over });
  const waiting = user({ status: "pending_verification", next_step: "await_verification" });

  it("opens the founder dashboard once the case is approved", async () => {
    const m = mockApi({
      ...signedIn(waiting),
      "GET /onboarding/state": { body: wizard() },
      "GET /onboarding/eligibility": { body: elig },
      "GET /onboarding/verification": { body: caseBody({ status: "approved" }) },
      "POST /onboarding/verification/continue": { status: 204 },
      "GET /auth/me": { body: user({ status: "active", next_step: null }) },
    });
    const { router } = renderApp("/onboarding/status");
    await userEvent.click(await screen.findByRole("button", { name: /let's fund your startup/i }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/app"));
    expect(m.find("POST", "/onboarding/verification/continue")).toHaveLength(1);
  });

  it("shows the reviewer's reason and a way to resubmit after rejection", async () => {
    mockApi({ ...signedIn(user({ status: "rejected", next_step: "identity" })), "GET /onboarding/state": { body: wizard() }, "GET /onboarding/eligibility": { body: elig }, "GET /onboarding/verification": { body: caseBody({ reason: "The photo did not match." }) } });
    renderApp("/onboarding/status");
    expect(await screen.findByText(/photo did not match/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /submit new documents/i })).toHaveAttribute("href", "/onboarding/identity");
  });

  it("offers to start when nothing was submitted", async () => {
    mockApi({ ...signedIn(waiting), "GET /onboarding/state": { body: wizard() }, "GET /onboarding/eligibility": { body: elig }, "GET /onboarding/verification": err(404, "not_found", "Not found.") });
    renderApp("/onboarding/status");
    expect(await screen.findByRole("link", { name: /verify your identity/i })).toBeInTheDocument();
  });
});

describe("stepper", () => {
  it("lists profile steps then identity, with a signed-out escape", async () => {
    mockApi({ ...signedIn(user()), "GET /onboarding/state": { body: wizard() }, "GET /onboarding/profile": { body: profile("founder") }, "GET /onboarding/eligibility": { body: elig } });
    renderApp("/onboarding/basics");
    const nav = await screen.findByRole("navigation", { name: /onboarding steps/i });
    await waitFor(() => expect(within(nav).getAllByRole("link").map((a) => a.textContent?.replace(/^\d+/, ""))).toEqual(["Basics", "Background", "Startup history", "Verify identity"]));
    expect(screen.getByRole("button", { name: /sign out/i })).toBeInTheDocument();
  });
});
