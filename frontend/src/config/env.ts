/**
 * Centralized frontend environment configuration.
 * Only public non-secret configuration (VITE_*) is permitted here.
 */

const DEFAULT_API_BASE_URL = "http://127.0.0.1:8000";
const DEFAULT_EMULATOR_URL = "http://127.0.0.1:9099";
const LOCAL_PLACEHOLDER_PROJECT_ID = "iqbal-ai-local";
const LOCAL_PLACEHOLDER_API_KEY = "demo-emulator-api-key";

export interface RawFrontendEnv {
  DEV?: boolean;
  PROD?: boolean;
  VITE_API_BASE_URL?: string;
  VITE_FIREBASE_API_KEY?: string;
  VITE_FIREBASE_AUTH_DOMAIN?: string;
  VITE_FIREBASE_PROJECT_ID?: string;
  VITE_USE_FIREBASE_EMULATOR?: string;
  VITE_FIREBASE_AUTH_EMULATOR_URL?: string;
}

function normalizeBaseUrl(rawUrl: string | undefined, fallback: string): string {
  const trimmed = rawUrl?.trim();
  if (!trimmed) {
    return fallback;
  }
  return trimmed.replace(/\/+$/, "");
}

export function buildEnvConfig(rawEnv: RawFrontendEnv) {
  const isProd = Boolean(rawEnv.PROD);
  const isDev = Boolean(rawEnv.DEV) && !isProd;

  const projectId =
    rawEnv.VITE_FIREBASE_PROJECT_ID?.trim() ||
    (isProd ? "" : LOCAL_PLACEHOLDER_PROJECT_ID);
  const apiKey =
    rawEnv.VITE_FIREBASE_API_KEY?.trim() ||
    (isProd ? "" : LOCAL_PLACEHOLDER_API_KEY);
  const authDomain =
    rawEnv.VITE_FIREBASE_AUTH_DOMAIN?.trim() ||
    (isProd ? "" : `${LOCAL_PLACEHOLDER_PROJECT_ID}.firebaseapp.com`);

  if (isProd) {
    if (!projectId || projectId === LOCAL_PLACEHOLDER_PROJECT_ID) {
      throw new Error(
        "VITE_FIREBASE_PROJECT_ID must be explicitly configured (cannot be empty or 'iqbal-ai-local') in production."
      );
    }
    if (!apiKey || apiKey === LOCAL_PLACEHOLDER_API_KEY) {
      throw new Error(
        "VITE_FIREBASE_API_KEY must be explicitly configured (cannot be empty or placeholder) in production."
      );
    }
  }

  // Emulator is strictly restricted to development mode with explicit opt-in.
  const useEmulator =
    isDev &&
    String(rawEnv.VITE_USE_FIREBASE_EMULATOR ?? "")
      .trim()
      .toLowerCase() === "true";

  return {
    apiBaseUrl: normalizeBaseUrl(
      rawEnv.VITE_API_BASE_URL,
      DEFAULT_API_BASE_URL
    ),
    firebase: {
      apiKey,
      authDomain,
      projectId,
      useEmulator,
      authEmulatorUrl: normalizeBaseUrl(
        rawEnv.VITE_FIREBASE_AUTH_EMULATOR_URL,
        DEFAULT_EMULATOR_URL
      ),
    },
  } as const;
}

export const env = buildEnvConfig(import.meta.env as RawFrontendEnv);
