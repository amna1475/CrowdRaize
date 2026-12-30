import type { ReactNode } from "react";
import { Alert } from "@/components/ui/Alert";
import { distributionMessage } from "../errors";

export function Badge({ look }: { look: { label: string; tone: string } }) {
  // Not `cn`: it takes `text-label-sm` for a colour and drops it when a text colour follows.
  return <span className={`whitespace-nowrap rounded-full px-2 py-0.5 font-label text-label-sm ${look.tone}`}>{look.label}</span>;
}

export function DidNotLoad({ error, onRetry }: { error: unknown; onRetry: () => unknown }) {
  return (
    <Alert>
      {distributionMessage(error)}{" "}
      <button type="button" onClick={() => void onRetry()} className="font-label text-label-lg underline">Try again</button>
    </Alert>
  );
}

export function Panel({ title, note, children }: { title: string; note?: ReactNode; children: ReactNode }) {
  return (
    <section aria-label={title} className="flex flex-col gap-gutter-md rounded-md border border-outline-variant bg-surface-card p-gutter-lg">
      <div>
        <h2 className="font-title text-title-md">{title}</h2>
        {note && <p className="max-w-[72ch] text-body-sm text-on-surface-muted">{note}</p>}
      </div>
      {children}
    </section>
  );
}
