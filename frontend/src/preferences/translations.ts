export type Locale = "en" | "es";

export interface TranslationDictionary {
  brandTitle: string;
  skipToMain: string;
  navWorkspace: string;
  navResearch: string;
  navRuns: string;
  navDocuments: string;
  navAdmin: string;
  signOut: string;
  openMenu: string;
  closeMenu: string;
  themeLight: string;
  themeDark: string;
  switchToDark: string;
  switchToLight: string;
  languageLabel: string;
  loginTitle: string;
  loginSubtitlePrefix: string;
  loginTokenLabel: string;
  loginTokenPlaceholder: string;
  loginShow: string;
  loginHide: string;
  loginSubmit: string;
  loginSubmitting: string;
  loginSecurityTitle: string;
  loginSecurityBody: string;
  loginApiUnreachable: string;
  loginCheckingApi: string;
  workspaceTitle: string;
  workspaceNewResearch: string;
  workspaceDocumentsGdpr: string;
  workspaceAdminConsole: string;
  workspaceRecentRuns: string;
  workspaceViewAllRuns: string;
  researchTitle: string;
  researchSubtitle: string;
  runsTitle: string;
  runsSubtitle: string;
  documentsTitle: string;
  documentsSubtitle: string;
  adminTitle: string;
  adminSubtitle: string;
}

export const TRANSLATIONS: Record<Locale, TranslationDictionary> = {
  en: {
    brandTitle: "Enterprise Research Agent",
    skipToMain: "Skip to main content",
    navWorkspace: "Workspace",
    navResearch: "Research",
    navRuns: "Runs",
    navDocuments: "Documents",
    navAdmin: "Admin",
    signOut: "Sign out",
    openMenu: "Open navigation menu",
    closeMenu: "Close navigation menu",
    themeLight: "Light",
    themeDark: "Dark",
    switchToDark: "Switch to dark mode",
    switchToLight: "Switch to light mode",
    languageLabel: "Switch language",
    loginTitle: "Sign in with Bearer token",
    loginSubtitlePrefix:
      "Authenticate with a tenant API key or HS256 JWT. Your tenant scope and role are derived strictly by the backend at",
    loginTokenLabel: "API Key or JWT",
    loginTokenPlaceholder: "Paste your Bearer API key or JWT",
    loginShow: "Show",
    loginHide: "Hide",
    loginSubmit: "Sign in",
    loginSubmitting: "Verifying credential...",
    loginSecurityTitle: "In-memory session security",
    loginSecurityBody:
      "Credentials remain strictly in browser memory and are never saved to localStorage or sessionStorage. Refreshing the tab clears your session automatically.",
    loginApiUnreachable: "API unreachable",
    loginCheckingApi: "Checking API",
    workspaceTitle: "Research Console",
    workspaceNewResearch: "New live research",
    workspaceDocumentsGdpr: "Documents & GDPR",
    workspaceAdminConsole: "Admin console",
    workspaceRecentRuns: "Recent Runs",
    workspaceViewAllRuns: "View all runs",
    researchTitle: "Live Research",
    researchSubtitle:
      "Query enterprise SQL, tenant RAG documents, web context, Confluence, and MCP tools with real-time progress and verifiable citations.",
    runsTitle: "Run History",
    runsSubtitle:
      "Search, inspect, delete, and compare persisted multi-source research runs scoped to your tenant.",
    documentsTitle: "Documents & GDPR",
    documentsSubtitle:
      "Upload tenant-scoped RAG documents, inspect indexed chunks and trust levels, filter by data subject, and execute verifiable GDPR Art. 17 erasure.",
    adminTitle: "Admin Console",
    adminSubtitle:
      "Redacted runtime configuration, dependency health probes, per-tenant budget utilization, and live Prometheus telemetry.",
  },
  es: {
    brandTitle: "Agente de Investigación Empresarial",
    skipToMain: "Saltar al contenido principal",
    navWorkspace: "Panel",
    navResearch: "Investigación",
    navRuns: "Historial",
    navDocuments: "Documentos",
    navAdmin: "Admin",
    signOut: "Cerrar sesión",
    openMenu: "Abrir menú de navegación",
    closeMenu: "Cerrar menú de navegación",
    themeLight: "Claro",
    themeDark: "Oscuro",
    switchToDark: "Cambiar a modo oscuro",
    switchToLight: "Cambiar a modo claro",
    languageLabel: "Cambiar idioma",
    loginTitle: "Iniciar sesión con token Bearer",
    loginSubtitlePrefix:
      "Autentícate con una API key de tenant o un JWT HS256. Tu tenant y rol los deriva estrictamente el backend en",
    loginTokenLabel: "API Key o JWT",
    loginTokenPlaceholder: "Pega tu API key Bearer o JWT",
    loginShow: "Mostrar",
    loginHide: "Ocultar",
    loginSubmit: "Entrar",
    loginSubmitting: "Verificando credencial...",
    loginSecurityTitle: "Seguridad de sesión en memoria",
    loginSecurityBody:
      "Las credenciales permanecen estrictamente en memoria del navegador y nunca se guardan en localStorage ni sessionStorage. Al recargar la pestaña la sesión se borra automáticamente.",
    loginApiUnreachable: "API inaccesible",
    loginCheckingApi: "Comprobando API",
    workspaceTitle: "Consola de Investigación",
    workspaceNewResearch: "Nueva investigación en vivo",
    workspaceDocumentsGdpr: "Documentos y RGPD",
    workspaceAdminConsole: "Consola admin",
    workspaceRecentRuns: "Ejecuciones recientes",
    workspaceViewAllRuns: "Ver todo el historial",
    researchTitle: "Investigación en vivo",
    researchSubtitle:
      "Consulta SQL corporativo, documentos RAG por tenant, contexto web, Confluence y herramientas MCP con progreso en vivo y citas verificables.",
    runsTitle: "Historial de ejecuciones",
    runsSubtitle:
      "Busca, inspecciona, borra y compara ejecuciones multifuente persistidas dentro de tu tenant.",
    documentsTitle: "Documentos y RGPD",
    documentsSubtitle:
      "Sube documentos RAG por tenant, revisa fragmentos y niveles de confianza, filtra por titular y ejecuta borrados verificables RGPD Art. 17.",
    adminTitle: "Consola de administración",
    adminSubtitle:
      "Configuración efectiva redactada, sondas de salud/disponibilidad, consumo de presupuesto por tenant y telemetría Prometheus en vivo.",
  },
};
