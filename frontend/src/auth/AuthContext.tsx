import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo, useRef, useState, type ReactNode } from "react";

import { createApiClient, getApiBaseUrl } from "../api/client";
import { parseSessionMetadata } from "./tokenUtils";
import { AuthContext, type AuthContextValue } from "./useAuth";

interface AuthProviderProps {
  children: ReactNode;
  apiBaseUrlOverride?: string;
}

/**
 * Holds Bearer credentials strictly in browser memory (React state + ref).
 * Never persists tokens to localStorage, sessionStorage, or cookies.
 */
export function AuthProvider({ children, apiBaseUrlOverride }: AuthProviderProps) {
  const queryClient = useQueryClient();
  const [token, setToken] = useState<string | null>(null);
  const tokenRef = useRef<string | null>(null);

  const apiBaseUrl = useMemo(() => getApiBaseUrl(apiBaseUrlOverride), [apiBaseUrlOverride]);

  const apiClient = useMemo(
    () => createApiClient(() => tokenRef.current, apiBaseUrl),
    [apiBaseUrl],
  );

  const login = useCallback(
    async (rawToken: string) => {
      const trimmed = rawToken.trim();
      await apiClient.verifyToken(trimmed);
      tokenRef.current = trimmed;
      setToken(trimmed);
    },
    [apiClient],
  );

  const logout = useCallback(() => {
    tokenRef.current = null;
    setToken(null);
    queryClient.clear();
  }, [queryClient]);

  const session = useMemo(() => (token ? parseSessionMetadata(token) : null), [token]);

  const value = useMemo<AuthContextValue>(
    () => ({
      token,
      session,
      isAuthenticated: token !== null,
      apiBaseUrl,
      apiClient,
      login,
      logout,
    }),
    [token, session, apiBaseUrl, apiClient, login, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
