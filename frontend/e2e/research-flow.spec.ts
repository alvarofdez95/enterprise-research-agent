import { expect, test } from "@playwright/test";

test.describe("Enterprise Research Agent E2E (mock API)", () => {
  test("login -> live research query -> view citation -> upload and delete document", async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (err) => {
      pageErrors.push(err.message);
    });

    // 1. Login against the live FastAPI mock server and verify in-memory session hygiene.
    await page.goto("/");
    await expect(page).toHaveURL(/\/login$/);
    await expect(page.getByTestId("api-health-pill")).toContainText(/API v/i);

    // Exercise ES/EN i18n and dark mode toggles right on login.
    await page.getByTestId("login-locale-toggle").click();
    await expect(page.locator("html")).toHaveAttribute("lang", "es");
    await expect(page.getByRole("heading", { name: /Iniciar sesión/i })).toBeVisible();
    await page.getByTestId("login-locale-toggle").click();
    await expect(page.locator("html")).toHaveAttribute("lang", "en");

    await page.getByLabel(/API Key or JWT/i).fill("era_e2e_acme_key");
    await page.getByRole("button", { name: /^Sign in$/i }).click();
    await expect(page.getByRole("heading", { name: /Research Console/i })).toBeVisible();

    const storageCounts = await page.evaluate(() => ({
      local: window.localStorage.length,
      session: window.sessionStorage.length,
    }));
    expect(storageCounts).toEqual({ local: 0, session: 0 });

    // Exercise light/dark toggle in the authenticated shell.
    await page.getByTestId("theme-toggle").click();
    await expect(page.locator("html")).toHaveClass(/\bdark\b/);
    await page.getByTestId("theme-toggle").click();
    await expect(page.locator("html")).not.toHaveClass(/\bdark\b/);

    // 2. Navigate to Live Research and execute a real SSE query against LLM_PROVIDER=mock.
    await page.getByRole("link", { name: /^Research$/i }).click();
    await expect(page.getByRole("heading", { name: /Live Research/i })).toBeVisible();

    await page
      .getByLabel(/Research question/i)
      .fill("Compare Q4 Enterprise Cloud sales revenue with internal policies");
    await page.getByRole("button", { name: /Run research/i }).click();

    await expect(page.getByTestId("research-result-summary")).toBeVisible();
    await expect(page.getByTestId("art50-notice")).toBeVisible();
    await expect(page.getByTestId("citation-validation-badge")).toContainText(
      /Citations verified/i,
    );

    // 3. Click an inline verifiable citation [E1] and inspect the EvidenceDrawer.
    await page.getByTestId("citation-link-E1").first().click();
    const drawer = page.getByTestId("evidence-drawer");
    await expect(drawer).toBeVisible();
    await expect(drawer).toContainText("E1");
    await page.keyboard.press("Escape");
    await expect(drawer).not.toBeVisible();

    // 4. Navigate to Documents & GDPR, upload a tenant document, wait for ingestion, and delete it.
    await page.getByRole("link", { name: /^Documents$/i }).click();
    await expect(page.getByRole("heading", { name: /Documents & GDPR/i })).toBeVisible();

    await page.locator("#document-file-input").setInputFiles({
      name: "e2e_acme_note.md",
      mimeType: "text/markdown",
      buffer: Buffer.from(
        "# ACME E2E Note\n\nTemporary compliance memo used for Playwright E2E deletion test.\n",
      ),
    });
    await page.getByLabel(/Title \(optional\)/i).fill("ACME E2E Temporary Memo");
    await page.getByLabel(/Data Subject ID \(GDPR/i).fill("subject-e2e-demo");
    await page.getByLabel(/Document ID \(optional\)/i).fill("e2e-temp-doc");
    await page.getByRole("button", { name: /Upload & ingest/i }).click();

    const docRow = page.getByTestId("document-row-e2e-temp-doc");
    await expect(docRow).toBeVisible();
    await expect(docRow).toContainText("ACME E2E Temporary Memo");

    await page.getByRole("button", { name: /Delete document e2e-temp-doc/i }).click();
    await page.getByRole("button", { name: /^Confirm$/i }).click();

    await expect(page.getByTestId("documents-status-banner")).toContainText(
      /Deleted document e2e-temp-doc/i,
    );
    await expect(docRow).not.toBeVisible();

    expect(pageErrors).toEqual([]);
  });
});
