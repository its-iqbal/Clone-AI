import { env } from "../config/env";
import type {
  ApiResult,
  DatabaseHealthResponse,
  LivenessResponse,
} from "../types/api";

const API_V1_PREFIX = "/api/v1";
const DEFAULT_TIMEOUT_MS = 5000;

async function requestJson<T>(
  path: string,
  timeoutMs: number = DEFAULT_TIMEOUT_MS
): Promise<ApiResult<T>> {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const url = `${env.apiBaseUrl}${API_V1_PREFIX}${normalizedPath}`;
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);

  try {
    const response = await fetch(url, {
      method: "GET",
      headers: {
        Accept: "application/json",
      },
      signal: controller.signal,
    });

    const correlationId = response.headers.get("X-Correlation-ID");

    let parsedBody: T | null = null;
    try {
      parsedBody = (await response.json()) as T;
    } catch {
      parsedBody = null;
    }

    if (!response.ok) {
      return {
        ok: false,
        statusCode: response.status,
        data: parsedBody,
        correlationId,
        errorMessage: `Backend responded with HTTP ${response.status}.`,
      };
    }

    return {
      ok: true,
      statusCode: response.status,
      data: parsedBody,
      correlationId,
      errorMessage: null,
    };
  } catch (error) {
    const isTimeout =
      error instanceof DOMException && error.name === "AbortError";
    return {
      ok: false,
      statusCode: null,
      data: null,
      correlationId: null,
      errorMessage: isTimeout
        ? "Request timed out while contacting the backend API."
        : "Unable to reach the backend API. Verify the FastAPI server is running.",
    };
  } finally {
    window.clearTimeout(timer);
  }
}

export const apiClient = {
  getHealth(): Promise<ApiResult<LivenessResponse>> {
    return requestJson<LivenessResponse>("/health");
  },

  getDatabaseHealth(): Promise<ApiResult<DatabaseHealthResponse>> {
    return requestJson<DatabaseHealthResponse>("/health/db");
  },
};
