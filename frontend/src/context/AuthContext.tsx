import {
  createContext,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import type { User } from "firebase/auth";
import { apiClient } from "../services/apiClient";
import {
  signInWithEmail,
  signOutUser,
  subscribeAuthState,
} from "../services/firebase";
import type { UserProfile } from "../types/api";
import { clearAllChatSessionStorage } from "../utils/chatStorage";

export type AuthStatus =
  | "loading"
  | "unauthenticated"
  | "authenticated"
  | "unauthorized"
  | "error";

export interface AuthContextValue {
  status: AuthStatus;
  user: UserProfile | null;
  errorMessage: string | null;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  getAccessToken: (forceRefresh?: boolean) => Promise<string | null>;
  refreshProfile: () => Promise<void>;
}

export const AuthContext = createContext<AuthContextValue | null>(null);

function formatFirebaseLoginError(error: unknown): string {
  if (error && typeof error === "object" && "code" in error) {
    const code = String((error as { code: unknown }).code);
    if (
      code === "auth/invalid-credential" ||
      code === "auth/wrong-password" ||
      code === "auth/user-not-found" ||
      code === "auth/invalid-email"
    ) {
      return "Invalid email or password.";
    }
    if (code === "auth/user-disabled") {
      return "This account has been disabled.";
    }
    if (code === "auth/too-many-requests") {
      return "Too many login attempts. Please wait and try again.";
    }
    if (code === "auth/network-request-failed") {
      return "Unable to reach the authentication service.";
    }
  }
  return "Authentication failed. Please try again.";
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [user, setUser] = useState<UserProfile | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const firebaseUserRef = useRef<User | null>(null);
  const profileSeqRef = useRef(0);

  const loadBackendProfile = useCallback(async (fbUser: User | null) => {
    const seq = ++profileSeqRef.current;

    if (!fbUser) {
      setUser(null);
      setStatus("unauthenticated");
      setErrorMessage(null);
      return;
    }

    setStatus("loading");
    try {
      const token = await fbUser.getIdToken();
      if (seq !== profileSeqRef.current) return;

      let result = await apiClient.getCurrentUser(token);
      if (seq !== profileSeqRef.current) return;

      // Retry once with forced refresh on initial 401 before dropping session.
      if (result.statusCode === 401) {
        const refreshedToken = await fbUser.getIdToken(true);
        if (seq !== profileSeqRef.current) return;
        result = await apiClient.getCurrentUser(refreshedToken);
        if (seq !== profileSeqRef.current) return;
      }

      if (result.ok && result.data) {
        setUser(result.data);
        setStatus("authenticated");
        setErrorMessage(null);
        return;
      }

      setUser(null);
      if (result.statusCode === 403) {
        setStatus("unauthorized");
        setErrorMessage(
          result.errorMessage ??
            "Your account is not provisioned or active for IQBAL AI."
        );
        return;
      }

      if (result.statusCode === 401) {
        setStatus("unauthenticated");
        setErrorMessage("Your session expired. Please sign in again.");
        return;
      }

      setStatus("error");
      setErrorMessage(
        result.errorMessage ?? "Unable to verify your session with the backend."
      );
    } catch {
      if (seq !== profileSeqRef.current) return;
      setUser(null);
      setStatus("error");
      setErrorMessage("Unable to retrieve authentication token.");
    }
  }, []);

  useEffect(() => {
    const unsubscribe = subscribeAuthState((fbUser) => {
      firebaseUserRef.current = fbUser;
      void loadBackendProfile(fbUser);
    });
    return unsubscribe;
  }, [loadBackendProfile]);

  const login = useCallback(async (email: string, password: string) => {
    setErrorMessage(null);
    try {
      await signInWithEmail(email.trim(), password);
    } catch (error) {
      const message = formatFirebaseLoginError(error);
      setErrorMessage(message);
      throw new Error(message);
    }
  }, []);

  const logout = useCallback(async () => {
    profileSeqRef.current += 1;
    firebaseUserRef.current = null;
    setErrorMessage(null);
    clearAllChatSessionStorage();
    try {
      await signOutUser();
    } finally {
      firebaseUserRef.current = null;
      setUser(null);
      setStatus("unauthenticated");
    }
  }, []);

  const getAccessToken = useCallback(
    async (forceRefresh = false): Promise<string | null> => {
      const fbUser = firebaseUserRef.current;
      if (!fbUser) {
        return null;
      }
      try {
        return await fbUser.getIdToken(forceRefresh);
      } catch {
        return null;
      }
    },
    []
  );

  const refreshProfile = useCallback(async () => {
    await loadBackendProfile(firebaseUserRef.current);
  }, [loadBackendProfile]);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      errorMessage,
      login,
      logout,
      getAccessToken,
      refreshProfile,
    }),
    [status, user, errorMessage, login, logout, getAccessToken, refreshProfile]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
