import { Navigate, createBrowserRouter } from "react-router";
import { AdminMfaPage } from "@/features/auth/pages/AdminMfaPage";
import { AdminSignInPage } from "@/features/auth/pages/AdminSignInPage";
import { ChooseRolePage } from "@/features/auth/pages/ChooseRolePage";
import { ForgotPasswordPage } from "@/features/auth/pages/ForgotPasswordPage";
import { FakeOAuthPage } from "@/features/auth/pages/FakeOAuthPage";
import { ResetPasswordPage } from "@/features/auth/pages/ResetPasswordPage";
import { SignInPage } from "@/features/auth/pages/SignInPage";
import { SignUpPage } from "@/features/auth/pages/SignUpPage";
import { SocialCallbackPage } from "@/features/auth/pages/SocialCallbackPage";
import { VerifyEmailPage } from "@/features/auth/pages/VerifyEmailPage";
import { DiscoverPage } from "@/features/discovery/pages/DiscoverPage";
import { FounderProfilePage } from "@/features/discovery/pages/FounderProfilePage";
import { PocStudioPage } from "@/features/poc/pages/PocStudioPage";
import { FundingHubPage } from "@/features/funding/pages/FundingHubPage";
import { FundingPage } from "@/features/funding/pages/FundingPage";
import { ContractPage } from "@/features/contracts/pages/ContractPage";
import { ContractsPage } from "@/features/contracts/pages/ContractsPage";
import { DealRoomPage } from "@/features/deals/pages/DealRoomPage";
import { DealsPage } from "@/features/deals/pages/DealsPage";
import { KnowledgeBasePage } from "@/features/admin/kb/pages/KnowledgeBasePage";
import { VerificationDetailPage } from "@/features/admin/verifications/pages/VerificationDetailPage";
import { VerificationQueuePage } from "@/features/admin/verifications/pages/VerificationQueuePage";
import { ComingSoonPage } from "@/features/platform/pages/ComingSoonPage";
import { CrashPage, ForbiddenPage, NotFoundPage } from "@/features/platform/pages/ErrorPages";
import { BriefingPage } from "@/features/legal/pages/BriefingPage";
import { DraftPage } from "@/features/legal/pages/DraftPage";
import { SigningCompletePage } from "@/features/legal/pages/SigningCompletePage";
import { DistributionPage } from "@/features/distributions/pages/DistributionPage";
import { DistributionsPage } from "@/features/distributions/pages/DistributionsPage";
import { EquityCalculatorPage } from "@/features/distributions/pages/EquityCalculatorPage";
import { PnLPage } from "@/features/distributions/pages/PnLPage";
import { ReconciliationPage } from "@/features/distributions/pages/ReconciliationPage";
import { EscalatedMilestonesPage } from "@/features/milestones/pages/EscalatedMilestonesPage";
import { MilestonesPage } from "@/features/milestones/pages/MilestonesPage";
import { PayoutsPage } from "@/features/milestones/pages/PayoutsPage";
import { MentorHomePage } from "@/features/mentor/pages/MentorHomePage";
import { MentorPage } from "@/features/mentor/pages/MentorPage";
import { NotificationsPage } from "@/features/platform/pages/NotificationsPage";
import { PreferencesPage } from "@/features/platform/pages/PreferencesPage";
import { ProfilePage } from "@/features/platform/pages/ProfilePage";
import { IntegrationCallbackRedirect, IntegrationsPage } from "@/features/integrations/pages/IntegrationsPage";
import { StartupProgressPage } from "@/features/integrations/pages/StartupProgressPage";
import { DetailsPage } from "@/features/startups/pages/DetailsPage";
import { DocumentsPage } from "@/features/startups/pages/DocumentsPage";
import { NewStartupPage } from "@/features/startups/pages/NewStartupPage";
import { PitchBuilderPage } from "@/features/startups/pages/PitchBuilderPage";
import { StartupsPage } from "@/features/startups/pages/StartupsPage";
import { StartupIndex, StartupLayout } from "@/features/startups/pages/StartupLayout";
import { PreviewTab, PublicPitchPage } from "@/features/startups/pages/ViewPages";
import { OnboardingLayout } from "@/features/onboarding/components/OnboardingLayout";
import { BackgroundPage } from "@/features/onboarding/pages/BackgroundPage";
import { BasicsPage } from "@/features/onboarding/pages/BasicsPage";
import { HistoryPage } from "@/features/onboarding/pages/HistoryPage";
import { IdentityPage } from "@/features/onboarding/pages/IdentityPage";
import { InvestorPreferencesPage } from "@/features/onboarding/pages/InvestorPreferencesPage";
import { OnboardingIndex } from "@/features/onboarding/pages/OnboardingIndex";
import { StatusPage } from "@/features/onboarding/pages/StatusPage";
import { AppShell } from "./AppShell";
import { GuestOnly, RequireAuth, RequireRole, SessionGate } from "./guards";
import { HomePage } from "./HomePage";
import { PLACEHOLDER_PATHS, rolesForPath } from "./nav";
import { Providers } from "./Providers";

function Crash(): never {
  throw new Error("Test crash from /__crash");
}

/** Paths for e-mailed links are fixed by the backend (auth/mail.py): /verify-email, /reset-password, /admin/accept-invite. */
export const routes = [
  {
    element: <Providers />,
    errorElement: <CrashPage />,
    children: [
      {
        element: <SessionGate />,
        children: [
          { path: "/", element: <Navigate to="/app" replace /> },
          {
            element: <GuestOnly />,
            children: [
              { path: "/login", element: <SignInPage /> },
              { path: "/register", element: <SignUpPage /> },
              { path: "/admin/login", element: <AdminSignInPage /> },
            ],
          },
          { path: "/admin/mfa", element: <AdminMfaPage /> },
          { path: "/auth/callback/:provider", element: <SocialCallbackPage /> },
          { path: "/fake-provider/oauth/:provider", element: <FakeOAuthPage /> },
          { path: "/verify-email", element: <VerifyEmailPage /> },
          { path: "/forgot-password", element: <ForgotPasswordPage /> },
          { path: "/reset-password", element: <ResetPasswordPage /> },
          {
            element: <RequireAuth />,
            children: [
              { path: "/choose-role", element: <ChooseRolePage /> },
              { path: "/forbidden", element: <ForbiddenPage /> },
              {
                path: "/onboarding",
                element: <OnboardingLayout />,
                children: [
                  { index: true, element: <OnboardingIndex /> },
                  { path: "basics", element: <BasicsPage /> },
                  { path: "background", element: <BackgroundPage /> },
                  { element: <RequireRole roles={["founder"]} />, children: [{ path: "history", element: <HistoryPage /> }] },
                  { element: <RequireRole roles={["investor"]} />, children: [{ path: "preferences", element: <InvestorPreferencesPage /> }] },
                  { path: "identity", element: <IdentityPage /> },
                  { path: "status", element: <StatusPage /> },
                ],
              },
              {
                element: <AppShell />,
                children: [
                  { path: "/app", element: <HomePage /> },
                  { path: "/profile", element: <ProfilePage /> },
                  { path: "/founders/:userId", element: <FounderProfilePage /> },
                  { path: "/dashboard", element: <Navigate to="/app" replace /> },
                  { path: "/notifications", element: <NotificationsPage /> },
                  { path: "/notifications/preferences", element: <PreferencesPage /> },
                  {
                    element: <RequireRole roles={["founder"]} />,
                    children: [
                      { path: "/startups", element: <StartupsPage /> },
                      { path: "/startups/new", element: <NewStartupPage /> },
                      { path: "/mentor", element: <MentorHomePage /> },
                      { path: "/mentor/:startupId", element: <MentorPage /> },
                      {
                        path: "/startups/:id",
                        element: <StartupLayout />,
                        children: [
                          { index: true, element: <StartupIndex /> },
                          { path: "pitch", element: <PitchBuilderPage /> },
                          { path: "documents", element: <DocumentsPage /> },
                          { path: "details", element: <DetailsPage /> },
                          { path: "demo", element: <PocStudioPage /> },
                          { path: "integrations", element: <IntegrationsPage /> },
                          { path: "integrations/callback", element: <IntegrationCallbackRedirect /> },
                          { path: "pnl", element: <PnLPage /> },
                          { path: "view", element: <PreviewTab /> },
                        ],
                      },
                    ],
                  },
                  {
                    element: <RequireRole roles={["founder", "investor", "admin"]} />,
                    children: [
                      { path: "/contracts", element: <ContractsPage /> },
                      { path: "/contracts/:id", element: <ContractPage /> },
                      { path: "/distributions", element: <DistributionsPage /> },
                      { path: "/distributions/:id", element: <DistributionPage /> },
                      { path: "/tools/equity-calculator", element: <EquityCalculatorPage /> },
                    ],
                  },
                  {
                    element: <RequireRole roles={["founder", "investor"]} />,
                    children: [
                      { path: "/deals", element: <DealsPage /> },
                      { path: "/deals/:id", element: <DealRoomPage /> },
                      { path: "/contracts/:id/draft", element: <DraftPage /> },
                      { path: "/contracts/:id/briefing", element: <BriefingPage /> },
                      { path: "/contracts/:id/signing-complete", element: <SigningCompletePage /> },
                      { path: "/contracts/:id/funding", element: <FundingHubPage /> },
                      { path: "/milestones", element: <MilestonesPage /> },
                      { path: "/settings/payouts", element: <PayoutsPage /> },
                      { path: "/funding", element: <FundingPage /> },
                      { path: "/startups/:id/progress", element: <StartupProgressPage /> },
                      { element: <RequireRole roles={["investor"]} />, children: [{ path: "/discover", element: <DiscoverPage /> }] },
                    ],
                  },
                  {
                    element: <RequireRole roles={["admin"]} />,
                    children: [
                      { path: "/admin/reconciliation", element: <ReconciliationPage /> },
                      { path: "/admin/kb", element: <KnowledgeBasePage /> },
                      { path: "/admin/milestones", element: <EscalatedMilestonesPage /> },
                      { path: "/admin/milestones/escalated", element: <EscalatedMilestonesPage /> },
                      { path: "/admin/verifications", element: <VerificationQueuePage /> },
                      { path: "/admin/verifications/:caseId", element: <VerificationDetailPage /> },
                    ],
                  },
                  // Investors, admins and founders open a pitch page by link; the API decides who may see it (404 otherwise).
                  { path: "/pitch/:id", element: <PublicPitchPage /> },
                  // Navigation targets for modules that are built later, limited to the roles that see them in the nav.
                  ...PLACEHOLDER_PATHS.map((path) => ({ element: <RequireRole roles={rolesForPath(path)} />, children: [{ path, element: <ComingSoonPage /> }] })),
                ],
              },
            ],
          },
          ...(import.meta.env.DEV ? [{ path: "/__crash", element: <Crash /> }] : []),
          { path: "*", element: <NotFoundPage /> },
        ],
      },
    ],
  },
];

export const router = () => createBrowserRouter(routes);
