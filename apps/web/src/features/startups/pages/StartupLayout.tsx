import { Check, Copy } from "lucide-react";
import { useState } from "react";
import { Link, NavLink, Navigate, Outlet, useParams } from "react-router";
import { cn } from "@/lib/cn";
import { StatusBadge } from "../components/StatusBadge";
import { LoadError, Loading } from "../components/LoadState";
import { useStartup } from "../hooks";

/** Pitch Studio frame (Stitch v2_08): name, status, the Editor / Documents / Details / Live preview tabs. */
export function StartupLayout() {
  const { id = "" } = useParams();
  const q = useStartup(id);
  const [copied, setCopied] = useState(false);

  if (q.isPending) return <Loading label="Loading startup..." />;
  if (q.isError) return <LoadError error={q.error} onRetry={() => q.refetch()} what="This startup" />;
  const s = q.data;
  const link = `${window.location.origin}/pitch/${s.id}`;
  const tab = ({ isActive }: { isActive: boolean }) => cn("rounded px-3 py-1.5 font-label text-label-md", isActive ? "bg-surface-card text-on-surface shadow-card" : "text-on-surface-muted hover:text-on-surface");

  return (
    <div className="mx-auto flex w-full max-w-[1080px] flex-col gap-gutter-lg">
      <div className="flex flex-wrap items-center justify-between gap-gutter-md">
        <div className="min-w-0">
          <Link to="/startups" className="font-label text-label-md text-primary hover:underline">
            ← Your startups
          </Link>
          <h1 className="mt-1 flex flex-wrap items-center gap-gutter-sm font-headline text-headline-md">
            <span className="truncate">{s.name}</span>
            <StatusBadge status={s.status} />
          </h1>
        </div>
        <nav aria-label="Startup sections" className="flex flex-wrap gap-1 rounded bg-surface-muted p-1">
          <NavLink to={`/startups/${id}/pitch`} className={tab}>
            Pitch builder
          </NavLink>
          <NavLink to={`/startups/${id}/documents`} className={tab}>
            Documents
          </NavLink>
          <NavLink to={`/startups/${id}/details`} className={tab}>
            Details
          </NavLink>
          <NavLink to={`/startups/${id}/demo`} className={tab}>
            Demo studio
          </NavLink>
          <NavLink to={`/startups/${id}/integrations`} className={tab}>
            Workspace Integrations
          </NavLink>
          <NavLink to={`/startups/${id}/pnl`} className={tab}>
            Profit reports
          </NavLink>
          <NavLink to={`/startups/${id}/view`} className={tab}>
            {["published", "funded", "closed"].includes(s.status) ? "Live preview" : "Review & publish"}
          </NavLink>
          <NavLink to={`/mentor/${id}`} className={tab}>
            AI mentor
          </NavLink>
        </nav>
      </div>
      {s.status === "published" && (
        <div className="flex flex-wrap items-center justify-between gap-gutter-sm rounded bg-success-container p-gutter-md text-on-success-container">
          <span className="font-label text-label-md">Published profile is live. Shareable link: {link}</span>
          <button
            type="button"
            onClick={() => navigator.clipboard?.writeText(link).then(() => setCopied(true))}
            className="inline-flex items-center gap-1.5 rounded bg-surface-card px-3 py-1 font-label text-label-sm text-on-surface"
          >
            {copied ? <Check className="h-3.5 w-3.5" aria-hidden="true" /> : <Copy className="h-3.5 w-3.5" aria-hidden="true" />} {copied ? "Copied" : "Copy link"}
          </button>
        </div>
      )}
      <Outlet context={s} />
    </div>
  );
}

/** `/startups/:id` opens wherever the backend says the founder should continue. */
export function StartupIndex() {
  const { id = "" } = useParams();
  const q = useStartup(id);
  if (q.isPending) return <Loading />;
  if (q.isError) return null;
  const to = { continue_pitch: "pitch", review_documents: "documents", view_pitch_page: "view" }[q.data.next_action];
  return <Navigate to={`/startups/${id}/${to}`} replace />;
}
