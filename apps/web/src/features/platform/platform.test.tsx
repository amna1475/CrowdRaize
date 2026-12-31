import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { CONFIG, err, me, mockApi, renderApp, resetApp, tokens } from "@/test/utils";
import type { Role } from "@/stores/auth";
import { badgeCount, formatWhen } from "./format";

beforeEach(() => {
  vi.unstubAllGlobals();
  resetApp();
});

const signedIn = (role: Role = "founder") => ({ "POST /auth/token/refresh": { body: tokens(me({ role })) } });

const note = (id: string, over: Record<string, unknown> = {}) => ({
  id,
  type: "contract.signature_requested",
  payload: {},
  title: `Title ${id}`,
  body: `Body ${id}`,
  path: "/contracts",
  read_at: null,
  created_at: new Date().toISOString(),
  ...over,
});

describe("format helpers", () => {
  it("caps the badge at 99+", () => {
    expect(badgeCount(5)).toBe("5");
    expect(badgeCount(99)).toBe("99");
    expect(badgeCount(100)).toBe("99+");
  });
  it("formats time today, Yesterday and older dates", () => {
    const now = new Date(2026, 11, 6, 15, 0);
    expect(formatWhen(new Date(2026, 11, 6, 12, 4).toISOString(), now)).toMatch(/12:04\s?PM/);
    expect(formatWhen(new Date(2026, 11, 5, 9, 0).toISOString(), now)).toBe("Yesterday");
    expect(formatWhen(new Date(2026, 10, 20, 9, 0).toISOString(), now)).toBe("Nov 20");
  });
});

describe("app shell", () => {
  it.each([
    ["founder", ["Home", "Pitch Studio", "AI mentor", "Deals", "Contracts", "Milestones", "Distributions", "Payout account", "Equity calculator", "Notifications", "Agent marketplace"]],
    ["investor", ["Home", "Discover startups", "Deals", "Contracts", "Funding", "Milestone reviews", "Distributions", "Payout account", "Equity calculator", "Notifications", "Agent marketplace"]],
    ["admin", ["Operations", "Identity reviews", "Escalated milestones", "Compliance holds", "Payments and refunds", "Reconciliation", "Knowledge base", "System alerts", "Notifications"]],
  ] as const)("shows the %s navigation", async (role, labels) => {
    mockApi(signedIn(role));
    renderApp("/app");
    const nav = await screen.findByRole("navigation", { name: /navigation$/i });
    expect(within(nav).getAllByRole("link").map((a) => a.textContent)).toEqual(labels);
  });

  it("shows the exact AI information disclaimer from /config in the footer", async () => {
    mockApi(signedIn());
    renderApp("/app");
    expect(await screen.findByText(CONFIG.texts.ai_info_disclaimer)).toBeInTheDocument();
  });

  it("shows the AI budget banner with the pause date when AI is limited", async () => {
    mockApi({ ...signedIn(), "GET /config": { body: { ...CONFIG, features: { ai_budget_level: "essential_only", ai_paused_until: "2027-01-01T00:00:00Z" } } } });
    renderApp("/app");
    expect(await screen.findByText(/AI features are paused/i)).toBeInTheDocument();
    expect(screen.getByText(/until (December 31, 2026|January 1, 2027)/i)).toBeInTheDocument();
  });

  it("shows no AI banner at the normal level", async () => {
    mockApi(signedIn());
    renderApp("/app");
    await screen.findByRole("heading", { name: /fundraising command center/i });
    expect(screen.queryByText(/AI features are/i)).toBeNull();
  });

  it("offers a retry when /config cannot be loaded", async () => {
    let fail = true;
    mockApi({ ...signedIn(), "GET /config": () => (fail ? err(503, "provider_unavailable", "down") : { body: CONFIG }) });
    const user = userEvent.setup();
    renderApp("/app");
    expect(await screen.findByRole("heading", { name: /couldn't load crowdraise settings/i })).toBeInTheDocument();
    fail = false;
    await user.click(screen.getByRole("button", { name: /try again/i }));
    expect(await screen.findByRole("heading", { name: /fundraising command center/i })).toBeInTheDocument();
  });

  it("signs out from the account menu", async () => {
    const m = mockApi({ ...signedIn(), "POST /auth/logout": { status: 204 } });
    const user = userEvent.setup();
    const { router } = renderApp("/app");
    await user.click(await screen.findByRole("button", { name: /account menu/i }));
    await user.click(screen.getByRole("menuitem", { name: /sign out/i }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
    expect(m.find("POST", "/auth/logout")).toHaveLength(1);
  });
});

describe("notification bell", () => {
  it("shows the unread count, capped at 99+", async () => {
    mockApi({ ...signedIn(), "GET /notifications/unread-count": { body: { count: 140 } } });
    renderApp("/app");
    expect(await screen.findByRole("button", { name: "Notifications, 99+ unread" })).toBeInTheDocument();
  });

  it("opens the latest notifications, marks one read and follows its path", async () => {
    const m = mockApi({
      ...signedIn(),
      "GET /notifications/unread-count": { body: { count: 1 } },
      "GET /notifications": { body: { results: [note("a")], next_cursor: null } },
      "POST /notifications/a/read": { body: note("a", { read_at: new Date().toISOString() }) },
    });
    const user = userEvent.setup();
    const { router } = renderApp("/app");
    await user.click(await screen.findByRole("button", { name: /notifications, 1 unread/i }));
    const dialog = await screen.findByRole("dialog", { name: "Notifications" });
    await user.click(await within(dialog).findByRole("link", { name: /title a/i }));
    await waitFor(() => expect(m.find("POST", "/notifications/a/read")).toHaveLength(1));
    await waitFor(() => expect(router.state.location.pathname).toBe("/contracts"));
    expect(m.find("GET", "/notifications")[0].search.get("limit")).toBe("10");
  });

  it("closes on Escape and shows an empty state", async () => {
    mockApi({ ...signedIn(), "GET /notifications": { body: { results: [], next_cursor: null } } });
    const user = userEvent.setup();
    renderApp("/app");
    await user.click(await screen.findByRole("button", { name: "Notifications" }));
    expect(await screen.findByText(/all caught up/i)).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Notifications" })).toBeNull();
  });
});

describe("notifications page", () => {
  it("loads more with the cursor and filters to unread with ?unread=true", async () => {
    const m = mockApi({
      ...signedIn(),
      "GET /notifications": ({ body }) => ({ body: { results: [note("1")], next_cursor: Object.keys(body).length ? null : "cur-2" } }),
    });
    const user = userEvent.setup();
    renderApp("/notifications");
    expect(await screen.findByText("Title 1")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /load more/i }));
    await waitFor(() => expect(m.find("GET", "/notifications").some((c) => c.search.get("cursor") === "cur-2")).toBe(true));
    await user.click(screen.getByRole("button", { name: "Unread" }));
    await waitFor(() => expect(m.find("GET", "/notifications").some((c) => c.search.get("unread") === "true")).toBe(true));
  });

  it("marks everything read", async () => {
    const m = mockApi({
      ...signedIn(),
      "GET /notifications/unread-count": { body: { count: 2 } },
      "GET /notifications": { body: { results: [note("1"), note("2")], next_cursor: null } },
      "POST /notifications/read-all": { body: { updated: 2 } },
    });
    const user = userEvent.setup();
    renderApp("/notifications");
    await screen.findByText("Title 1");
    await user.click(screen.getByRole("button", { name: /^mark all as read$/i }));
    await waitFor(() => expect(m.find("POST", "/notifications/read-all")).toHaveLength(1));
  });

  it("shows an empty state when there is nothing", async () => {
    mockApi({ ...signedIn(), "GET /notifications": { body: { results: [], next_cursor: null } } });
    renderApp("/notifications");
    expect(await screen.findByRole("heading", { name: /no notifications yet/i })).toBeInTheDocument();
  });

  it("shows an error with retry when loading fails", async () => {
    mockApi({ ...signedIn(), "GET /notifications": err(500, "internal_error", "boom") });
    renderApp("/notifications");
    expect(await screen.findByText(/notifications did not load/i)).toBeInTheDocument();
  });
});

const PREFS = [
  { event_type: "contract.signature_requested", title: "Contract signature requested", category: "contracts_payments", category_title: "Contracts & payments", channels: ["in_app", "email"], mandatory: false, in_app: true, email: true, push: false },
  { event_type: "form_d.reminder", title: "Form D reminder", category: "pitch_poc", category_title: "Pitch & PoC", channels: ["in_app", "email"], mandatory: true, in_app: true, email: true, push: false },
];

describe("notification preferences", () => {
  it("groups by category and locks mandatory notifications on", async () => {
    mockApi({ ...signedIn(), "GET /notifications/preferences": { body: { preferences: PREFS } } });
    renderApp("/notifications/preferences");
    expect(await screen.findByText("Contracts & payments")).toBeInTheDocument();
    expect(screen.getByText("Pitch & PoC")).toBeInTheDocument();
    const locked = screen.getByRole("checkbox", { name: "Form D reminder: Email" });
    expect(locked).toBeChecked();
    expect(locked).toBeDisabled();
    expect(screen.getByText(/required: always delivered/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /save preferences/i })).toBeDisabled();
  });

  it("saves only what changed", async () => {
    const m = mockApi({
      ...signedIn(),
      "GET /notifications/preferences": { body: { preferences: PREFS } },
      "PUT /notifications/preferences": () => ({ body: { preferences: [{ ...PREFS[0], email: false }, PREFS[1]] } }),
    });
    const user = userEvent.setup();
    renderApp("/notifications/preferences");
    await user.click(await screen.findByRole("checkbox", { name: "Contract signature requested: Email" }));
    await user.click(screen.getByRole("button", { name: /save preferences/i }));
    expect(await screen.findByText(/preferences saved/i)).toBeInTheDocument();
    expect(m.find("PUT", "/notifications/preferences")[0].body).toEqual({ preferences: [{ event_type: "contract.signature_requested", in_app: true, email: false, push: false }] });
  });

  it("turning a box back to its saved value disables Save again", async () => {
    mockApi({ ...signedIn(), "GET /notifications/preferences": { body: { preferences: PREFS } } });
    const user = userEvent.setup();
    renderApp("/notifications/preferences");
    const box = await screen.findByRole("checkbox", { name: "Contract signature requested: In-app" });
    await user.click(box);
    expect(screen.getByRole("button", { name: /save preferences/i })).toBeEnabled();
    await user.click(box);
    expect(screen.getByRole("button", { name: /save preferences/i })).toBeDisabled();
  });
});

describe("error pages and role guards", () => {
  it("shows the 404 page for an unknown path", async () => {
    mockApi({});
    renderApp("/no-such-page");
    expect(await screen.findByRole("heading", { name: /page not found/i })).toBeInTheDocument();
  });

  it("shows 403 when a role opens another role's area", async () => {
    mockApi(signedIn("founder"));
    renderApp("/discover");
    expect(await screen.findByRole("heading", { name: /don't have access/i })).toBeInTheDocument();
  });

  it("opens a placeholder module page for the right role", async () => {
    mockApi(signedIn("admin"));
    renderApp("/admin/compliance");
    expect(await screen.findByRole("heading", { name: /compliance holds/i })).toBeInTheDocument();
  });

  it("shows the 500 page with a reference when rendering crashes", async () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => undefined);
    mockApi({});
    renderApp("/__crash");
    expect(await screen.findByRole("heading", { name: /something went wrong/i })).toBeInTheDocument();
    spy.mockRestore();
  });
});
