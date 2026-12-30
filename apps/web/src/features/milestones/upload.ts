import type { DocumentInfo, Presign } from "@/features/onboarding/types";
import { postToStorage, waitForClean } from "@/features/onboarding/upload";
import { api } from "@/lib/api";

/** Matches `milestone_evidence` and `pnl_attachment` in files/policy.py. Windows reports CSV files as Excel or as nothing, so the name decides. */
const MIMES: Record<string, string> = {
  pdf: "application/pdf",
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  csv: "text/csv",
};
export const ACCEPT = Object.keys(MIMES).map((ext) => `.${ext}`).join(",");
export const MAX_FILES = 10;

const mimeOf = (file: File) => MIMES[file.name.split(".").pop()?.toLowerCase() ?? ""];

export function checkFile(file: File): string | null {
  if (!mimeOf(file)) return "Use a PDF, PNG, JPG, Excel or CSV file.";
  if (file.size > 10 * 1048576) return "This file is larger than 10 MB.";
  if (file.size === 0) return "This file is empty.";
  return null;
}

/** Uploads one file and waits for the security scan. Resolves with its document id. */
export async function uploadEvidence(file: File, kind: "milestone_evidence" | "pnl_attachment" = "milestone_evidence"): Promise<string> {
  const signed = await api<Presign>("/files/presign", { method: "POST", body: { kind, filename: file.name, size: file.size, mime: mimeOf(file) } });
  await postToStorage(signed, file);
  const uploaded = await api<DocumentInfo>(`/files/${signed.document_id}/complete`, { method: "POST" });
  if (uploaded.scan_status !== "clean") await waitForClean(signed.document_id);
  return signed.document_id;
}
