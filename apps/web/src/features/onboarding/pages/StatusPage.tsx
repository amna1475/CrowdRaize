import { ArrowRight, CheckCircle2, XCircle } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { formatDate } from "@/features/platform/format";
import { LoadError, Loading } from "@/features/startups/components/LoadState";
import { ApiError } from "@/lib/api";
import { reloadMe, routeForUser } from "@/lib/session";
import { useAuthStore } from "@/stores/auth";
import { StepFrame } from "../components/Bits";
import { continueVerification } from "../api";
import { useEligibility, useVerification } from "../hooks";

/** Shown after document submission. The workspace opens only when an admin has approved the case; `useVerification` polls until then. */
export function StatusPage() {
  const q = useVerification();
  const elig = useEligibility();
  const navigate = useNavigate();
  const me = useAuthStore((s) => s.me);
  const role = me?.role;
  const [opening, setOpening] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const noCase = q.isError && q.error instanceof ApiError && q.error.status === 404;

  if (q.isPending) return <Loading label="Checking your verification..." />;
  if (noCase) {
    return (
      <StepFrame title="Verification" intro="You have not submitted your documents yet.">
        <Link to="/onboarding/identity" className="w-fit rounded bg-primary px-gutter-lg py-2.5 font-label text-label-lg text-on-primary">
          Verify your identity
        </Link>
      </StepFrame>
    );
  }
  if (q.isError) return <LoadError error={q.error} onRetry={() => q.refetch()} what="Your verification status" />;
  const c = q.data;
  const inReview = ["submitted", "auto_passed", "needs_review"].includes(c.status);
  const ctaLabel = role === "founder" ? "Let's fund your startup" : "Go to your dashboard";

  async function goDashboard() {
    setOpening(true);
    setError(null);
    try {
      if (role === "founder" && me?.status === "pending_verification") await continueVerification();
      const current = await reloadMe();
      if (current.status !== "active" || routeForUser(current) !== "/app") {
        setError("Your workspace is not ready yet. Check your verification status and try again.");
        return;
      }
      navigate("/app", { replace: true });
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not open your workspace. Try again.");
    } finally {
      setOpening(false);
    }
  }

  return (
    <StepFrame title="Identity verification" intro={`Attempt ${c.attempt}, submitted ${formatDate(c.submitted_at)}.`}>
      {inReview && (
        <Alert tone="info" title="Your documents are in review">
          We'll let you know when the review is done. Your workspace opens once your identity is approved.
        </Alert>
      )}
      {c.status === "approved" && (
        <Alert tone="success" title="You are all set">
          <span className="flex items-center gap-1.5">
            <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
            {role === "founder"
              ? "Your identity is verified and your founder workspace is ready."
              : "Your identity is verified and your workspace is ready."}
          </span>
          <Button type="button" className="mt-3 w-auto" loading={opening} loadingLabel="Opening your workspace…" onClick={() => void goDashboard()}>
            <span className="inline-flex items-center gap-2">
              {ctaLabel} <ArrowRight className="h-4 w-4" aria-hidden="true" />
            </span>
          </Button>
        </Alert>
      )}
      {error && <Alert>{error}</Alert>}
      {c.status === "document_requested" && (
        <Alert tone="warning" title="We need more from you">
          {c.reason}{" "}
          <Link to="/onboarding/identity" className="font-label text-label-lg underline">
            Upload the requested documents
          </Link>
        </Alert>
      )}
      {c.status === "rejected" && (
        <Alert title="Verification was not approved">
          <span className="flex items-start gap-1.5">
            <XCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            {c.reason || "We could not verify your identity from these documents."}
          </span>{" "}
          <Link to="/onboarding/identity" className="font-label text-label-lg underline">
            Submit new documents
          </Link>
        </Alert>
      )}
      {elig.data && !elig.data.eligible && elig.data.message && (
        <Alert tone="warning" title="Availability">
          {elig.data.message}
        </Alert>
      )}
    </StepFrame>
  );
}
