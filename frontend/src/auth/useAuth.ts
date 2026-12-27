import { createContext, useContext } from "react";

import type { EnterpriseApiClient } from "../api/client";
import type { SessionInfo } from "./tokenUtils";

export interface AuthContextValue {
  token: string | null;
  session: SessionInfo | null;
  isAuthenticated: boolean;
  apiBaseUrl: string;
  apiClient: EnterpriseApiClient;
  login: (rawToken: string) => Promise<void>;
  logout: () => void;
}

export const AuthContext = createContext<AuthContextValue | null>(null);

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside an AuthProvider.");
  }
  return ctx;
}

export function useApiClient(): EnterpriseApiClient {
  return useAuth().apiClient;
}
