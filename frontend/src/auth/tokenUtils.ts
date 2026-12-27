export type AuthMethod = "api_key" | "jwt";

export interface SessionInfo {
  authMethod: AuthMethod;
  subject: string | null;
  tenantId: string | null;
  role: "admin" | "user" | null;
  tokenPreview: string;
}

function decodeBase64Url(segment: string): string | null {
  try {
    const normalized = segment.replace(/-/g, "+").replace(/_/g, "/");
    const padded = normalized.padEnd(Math.ceil(normalized.length / 4) * 4, "=");
    const binary = atob(padded);
    const bytes = Uint8Array.from(binary, (char) => char.charCodeAt(0));
    return new TextDecoder().decode(bytes);
  } catch {
    return null;
  }
}

export function maskTokenPreview(token: string): string {
  const trimmed = token.trim();
  if (trimmed.length <= 10) {
    return "••••••••";
  }
  return `${trimmed.slice(0, 6)}••••${trimmed.slice(-4)}`;
}

/**
 * Inspect a Bearer credential strictly for UI display metadata (never trusted for authorization).
 * The FastAPI backend always verifies signatures/hashes and derives the authoritative tenant.
 */
export function parseSessionMetadata(token: string): SessionInfo {
  const trimmed = token.trim();
  const parts = trimmed.split(".");
  if (parts.length === 3 && parts[1]) {
    const decoded = decodeBase64Url(parts[1]);
    if (decoded) {
      try {
        const parsed: unknown = JSON.parse(decoded);
        if (parsed && typeof parsed === "object") {
          const claims = parsed as Record<string, unknown>;
          const sub =
            typeof claims.sub === "string" && claims.sub.trim() ? claims.sub.trim() : null;
          const tenantId =
            typeof claims.tenant_id === "string" && claims.tenant_id.trim()
              ? claims.tenant_id.trim()
              : null;
          const role = claims.role === "admin" || claims.role === "user" ? claims.role : null;
          return {
            authMethod: "jwt",
            subject: sub,
            tenantId,
            role,
            tokenPreview: maskTokenPreview(trimmed),
          };
        }
      } catch {
        // Fall through to opaque API key metadata.
      }
    }
  }

  return {
    authMethod: "api_key",
    subject: null,
    tenantId: null,
    role: null,
    tokenPreview: maskTokenPreview(trimmed),
  };
}
