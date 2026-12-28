/**
 * Triggers a browser file download from an in-memory Blob and revokes the temporary object URL.
 */
export function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.rel = "noopener";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  // Defer revocation slightly so Safari/Firefox can initiate the download safely.
  setTimeout(() => {
    URL.revokeObjectURL(url);
  }, 0);
}

/**
 * Extracts a safe attachment filename from a Content-Disposition header or returns fallback.
 */
export function parseContentDispositionFilename(
  headerValue: string | null,
  fallback: string,
): string {
  if (!headerValue) {
    return fallback;
  }
  const match = /filename\*?=(?:UTF-8''|"([^"]+)"|([^;\s]+))/i.exec(headerValue);
  const raw = match?.[1] ?? match?.[2];
  if (!raw) {
    return fallback;
  }
  const cleaned = raw
    .replace(/[/\\]+/g, "_")
    .replace(/[^A-Za-z0-9._-]/g, "_")
    .trim();
  return cleaned || fallback;
}
