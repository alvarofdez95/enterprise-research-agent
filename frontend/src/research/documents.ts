import type { DocumentIngestionJob, GDPRErasureResponse } from "../api/client";

export const ALLOWED_DOCUMENT_EXTENSIONS = [".md", ".txt", ".pdf"] as const;
export const DEFAULT_MAX_UPLOAD_BYTES = 5 * 1024 * 1024;

export function hasAllowedDocumentExtension(filename: string): boolean {
  const lower = filename.trim().toLowerCase();
  return ALLOWED_DOCUMENT_EXTENSIONS.some((ext) => lower.endsWith(ext));
}

/**
 * Validates file type and byte size client-side before submitting multipart upload to POST /documents.
 */
export function validateDocumentFile(
  file: File,
  maxBytes = DEFAULT_MAX_UPLOAD_BYTES,
): string | null {
  if (!file.name.trim() || !hasAllowedDocumentExtension(file.name)) {
    return `Unsupported file type. Allowed formats: ${ALLOWED_DOCUMENT_EXTENSIONS.join(", ")}.`;
  }
  if (file.size === 0) {
    return "Document file is empty.";
  }
  if (file.size > maxBytes) {
    return `File exceeds maximum allowed size (${formatFileSize(maxBytes)}).`;
  }
  return null;
}

export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) {
    return "0 B";
  }
  if (bytes < 1024) {
    return `${Math.round(bytes)} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function getIngestionProgressPercent(
  status: DocumentIngestionJob["status"] | "uploading",
): number {
  switch (status) {
    case "uploading":
      return 30;
    case "pending":
      return 55;
    case "processing":
      return 80;
    case "completed":
    case "failed":
      return 100;
  }
}

export interface ErasureReceiptDownload {
  blob: Blob;
  filename: string;
}

/**
 * Builds an auditable JSON ErasureRecord artifact suitable for offline download and compliance filing.
 */
export function buildErasureReceiptDownload(receipt: GDPRErasureResponse): ErasureReceiptDownload {
  const safeSubject =
    receipt.data_subject_id
      .trim()
      .replace(/[^A-Za-z0-9._-]+/g, "_")
      .replace(/^_+|_+$/g, "") || "subject";
  const filename = `gdpr-erasure-receipt-${safeSubject}.json`;
  const payload = JSON.stringify(receipt, null, 2);
  const blob = new Blob([payload], { type: "application/json;charset=utf-8" });
  return { blob, filename };
}
