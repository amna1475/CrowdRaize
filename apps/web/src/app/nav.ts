import { Bell, BookOpen, Bot, ClipboardCheck, Compass, Banknote, Calculator, ChartPie, FileText, FilePenLine, Flag, Handshake, Scale, LayoutDashboard, Landmark, Lightbulb, Siren, ShieldAlert, UserCheck, Wallet, type LucideIcon } from "lucide-react";
import type { Role } from "@/stores/auth";

export type NavItem = { label: string; to: string; icon: LucideIcon; roles: Role[] };

// Labels follow the Stitch sidebars (v2_03 founder, v2_04 investor, v2_05 admin). Engineer has no Stitch screen yet.
const home = (label: string, roles: Role[]): NavItem => ({ label, to: "/app", icon: LayoutDashboard, roles });

export const NAV: NavItem[] = [
  home("Home", ["founder", "investor"]),
  home("Engineer home", ["engineer"]),
  home("Operations", ["admin"]),
  { label: "Pitch Studio", to: "/startups", icon: FilePenLine, roles: ["founder"] },
  { label: "AI mentor", to: "/mentor", icon: Lightbulb, roles: ["founder"] },
  { label: "Discover startups", to: "/discover", icon: Compass, roles: ["investor"] },
  { label: "Deals", to: "/deals", icon: Handshake, roles: ["founder", "investor"] },
  { label: "Contracts", to: "/contracts", icon: FileText, roles: ["founder", "investor"] },
  { label: "Funding", to: "/funding", icon: Landmark, roles: ["investor"] },
  { label: "Milestones", to: "/milestones", icon: Flag, roles: ["founder"] },
  { label: "Milestone reviews", to: "/milestones", icon: ClipboardCheck, roles: ["investor"] },
  { label: "Distributions", to: "/distributions", icon: ChartPie, roles: ["founder", "investor"] },
  { label: "Payout account", to: "/settings/payouts", icon: Banknote, roles: ["founder", "investor"] },
  { label: "Equity calculator", to: "/tools/equity-calculator", icon: Calculator, roles: ["founder", "investor"] },
  { label: "Identity reviews", to: "/admin/verifications", icon: UserCheck, roles: ["admin"] },
  { label: "Escalated milestones", to: "/admin/milestones", icon: ClipboardCheck, roles: ["admin"] },
  { label: "Compliance holds", to: "/admin/compliance", icon: ShieldAlert, roles: ["admin"] },
  { label: "Payments and refunds", to: "/admin/payments", icon: Wallet, roles: ["admin"] },
  { label: "Reconciliation", to: "/admin/reconciliation", icon: Scale, roles: ["admin"] },
  { label: "Knowledge base", to: "/admin/kb", icon: BookOpen, roles: ["admin"] },
  { label: "System alerts", to: "/admin/alerts", icon: Siren, roles: ["admin"] },
  { label: "Notifications", to: "/notifications", icon: Bell, roles: ["founder", "investor", "engineer", "admin"] },
  // Last, so it stays visible: it is a core part of the product.
  { label: "Agent marketplace", to: "/marketplace", icon: Bot, roles: ["founder", "investor", "engineer"] },
];

export const navFor = (role: Role) => NAV.filter((i) => i.roles.includes(role));

/** Paths that are in the navigation but not built yet; they render the "coming soon" page, limited to their roles. */
export const PLACEHOLDER_PATHS = [...new Set(NAV.map((i) => i.to))].filter((p) => !["/app", "/notifications", "/startups", "/deals", "/contracts", "/funding", "/milestones", "/settings/payouts", "/distributions", "/tools/equity-calculator", "/admin/reconciliation", "/admin/milestones", "/discover", "/mentor", "/admin/kb", "/admin/verifications"].includes(p));
export const rolesForPath = (path: string) => [...new Set(NAV.filter((i) => i.to === path).flatMap((i) => i.roles))];
export const titleForPath = (path: string) => NAV.find((i) => i.to === path)?.label ?? "Workspace";

export const ROLE_LABEL: Record<Role, string> = { founder: "Founder", investor: "Investor", engineer: "Engineer", admin: "Admin", unassigned: "New account" };
