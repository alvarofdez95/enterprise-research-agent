import { describe, expect, it } from "vitest";

import type { GDPRErasureResponse } from "../api/client";
import {
  buildErasureReceiptDownload,
  formatFileSize,
  getIngestionProgressPercent,
  validateDocumentFile,
} from "./documents";

describe("documents helpers", () => {
  it("validates allowed extensions, non-empty content, and max byte size", () => {
    const validMd = new File(["# Policy\nRetention 90d"], "policy.md", { type: "text/markdown" });
    expect(validateDocumentFile(validMd)).toBeNull();

    const validPdf = new File(["%PDF-1.4\n%%EOF"], "REPORT.PDF", { type: "application/pdf" });
    expect(validateDocumentFile(validPdf)).toBeNull();

    const badExt = new File(["console.log(1)"], "script.js", { type: "text/javascript" });
    expect(validateDocumentFile(badExt)).toMatch(/Unsupported file type/i);

    const emptyFile = new File([], "empty.txt", { type: "text/plain" });
    expect(validateDocumentFile(emptyFile)).toMatch(/empty/i);

    const oversized = new File(["a".repeat(2048)], "big.txt", { type: "text/plain" });
    expect(validateDocumentFile(oversized, 1024)).toMatch(/exceeds maximum/i);
  });

  it("formats file sizes and maps ingestion job statuses to progress percentages", () => {
    expect(formatFileSize(512)).toBe("512 B");
    expect(formatFileSize(2048)).toBe("2.0 KB");
    expect(formatFileSize(5 * 1024 * 1024)).toBe("5.00 MB");

    expect(getIngestionProgressPercent("uploading")).toBe(30);
    expect(getIngestionProgressPercent("pending")).toBe(55);
    expect(getIngestionProgressPercent("processing")).toBe(80);
    expect(getIngestionProgressPercent("completed")).toBe(100);
    expect(getIngestionProgressPercent("failed")).toBe(100);
  });

  it("creates a sanitized downloadable JSON ErasureRecord receipt", () => {
    const receipt: GDPRErasureResponse = {
      data_subject_id: "subject/maria@example.com",
      tenant_id: "acme",
      deleted_chunk_ids: ["chunk-1", "chunk-2"],
      index_compacted: true,
      verified_absent: true,
      erased_at: "2026-12-29T00:10:00Z",
      deleted_run_ids: ["run-99"],
      runs_verified_absent: true,
    };

    const download = buildErasureReceiptDownload(receipt);
    expect(download.filename).toBe("gdpr-erasure-receipt-subject_maria_example.com.json");
    expect(download.blob.type).toBe("application/json;charset=utf-8");
    expect(download.blob.size).toBeGreaterThan(80);
  });
});
