import { env } from "../config/env";
import type {
  ApiResult,
  AuditLogListResponse,
  AuditLogQueryParams,
  ChatRequestPayload,
  ChatResponse,
  ConversationListResponse,
  DatabaseHealthResponse,
  LivenessResponse,
  MessageListResponse,
  ProvisionUserPayload,
  UpdateUserProfilePayload,
  UpdateUserRolePayload,
  UpdateUserStatusPayload,
  UserListResponse,
  UserProfile,
} from "../types/api";

const API_V1_PREFIX = "/api/v1";
const DEFAULT_TIMEOUT_MS = 5000;
const CHAT_TIMEOUT_MS = 35000;

interface RequestOptions {
  method?: "GET" | "POST" | "PATCH";
  token?: string;
  body?: unknown;
  timeoutMs?: number;
}

function extractErrorDetail(parsedBody: unknown, status: number): string {
  if (
    parsedBody &&
    typeof parsedBody === "object" &&
    "detail" in parsedBody &&
    typeof (parsedBody as { detail: unknown }).detail === "string"
  ) {
    return (parsedBody as { detail: string }).detail;
  }
  return `Backend responded with HTTP ${status}.`;
}

function parseRetryAfter(headerValue: string | null): number | null {
  if (!headerValue) {
    return null;
  }
  const parsed = Number.parseInt(headerValue.trim(), 10);
  if (Number.isFinite(parsed) && parsed > 0) {
    return parsed;
  }
  return null;
}

async function requestJson<T>(
  path: string,
  options: RequestOptions = {}
): Promise<ApiResult<T>> {
  const {
    method = "GET",
    token,
    body,
    timeoutMs = DEFAULT_TIMEOUT_MS,
  } = options;
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const url = `${env.apiBaseUrl}${API_V1_PREFIX}${normalizedPath}`;
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);

  const headers: Record<string, string> = {
    Accept: "application/json",
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  try {
    const response = await fetch(url, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    });

    const correlationId = response.headers.get("X-Correlation-ID");
    const retryAfterSeconds = parseRetryAfter(
      response.headers.get("Retry-After")
    );

    let parsedBody: unknown = null;
    try {
      parsedBody = await response.json();
    } catch {
      parsedBody = null;
    }

    if (!response.ok) {
      return {
        ok: false,
        statusCode: response.status,
        data: (parsedBody as T | null) ?? null,
        correlationId,
        retryAfterSeconds,
        errorMessage: extractErrorDetail(parsedBody, response.status),
      };
    }

    if (parsedBody === null || typeof parsedBody !== "object") {
      return {
        ok: false,
        statusCode: response.status,
        data: null,
        correlationId,
        retryAfterSeconds,
        errorMessage:
          "Received an empty or invalid response from the backend API.",
      };
    }

    return {
      ok: true,
      statusCode: response.status,
      data: parsedBody as T,
      correlationId,
      retryAfterSeconds,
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
      retryAfterSeconds: null,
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

  getCurrentUser(token: string): Promise<ApiResult<UserProfile>> {
    return requestJson<UserProfile>("/auth/me", { token });
  },

  listUsers(
    token: string,
    params: { limit?: number; skip?: number } = {}
  ): Promise<ApiResult<UserListResponse>> {
    const search = new URLSearchParams();
    if (params.limit !== undefined) {
      search.set("limit", String(params.limit));
    }
    if (params.skip !== undefined) {
      search.set("skip", String(params.skip));
    }
    const qs = search.toString();
    return requestJson<UserListResponse>(qs ? `/users?${qs}` : "/users", {
      token,
    });
  },

  getUser(token: string, userId: string): Promise<ApiResult<UserProfile>> {
    return requestJson<UserProfile>(`/users/${encodeURIComponent(userId)}`, {
      token,
    });
  },

  provisionUser(
    token: string,
    payload: ProvisionUserPayload
  ): Promise<ApiResult<UserProfile>> {
    return requestJson<UserProfile>("/users", {
      method: "POST",
      token,
      body: payload,
    });
  },

  updateUserProfile(
    token: string,
    userId: string,
    payload: UpdateUserProfilePayload
  ): Promise<ApiResult<UserProfile>> {
    return requestJson<UserProfile>(`/users/${encodeURIComponent(userId)}`, {
      method: "PATCH",
      token,
      body: payload,
    });
  },

  updateUserStatus(
    token: string,
    userId: string,
    payload: UpdateUserStatusPayload
  ): Promise<ApiResult<UserProfile>> {
    return requestJson<UserProfile>(
      `/users/${encodeURIComponent(userId)}/status`,
      {
        method: "PATCH",
        token,
        body: payload,
      }
    );
  },

  updateUserRole(
    token: string,
    userId: string,
    payload: UpdateUserRolePayload
  ): Promise<ApiResult<UserProfile>> {
    return requestJson<UserProfile>(
      `/users/${encodeURIComponent(userId)}/role`,
      {
        method: "PATCH",
        token,
        body: payload,
      }
    );
  },

  listAuditLogs(
    token: string,
    params: AuditLogQueryParams = {}
  ): Promise<ApiResult<AuditLogListResponse>> {
    const search = new URLSearchParams();
    if (params.limit !== undefined) {
      search.set("limit", String(params.limit));
    }
    if (params.skip !== undefined) {
      search.set("skip", String(params.skip));
    }
    if (params.action?.trim()) {
      search.set("action", params.action.trim());
    }
    if (params.outcome) {
      search.set("outcome", params.outcome);
    }
    if (params.resource_type?.trim()) {
      search.set("resource_type", params.resource_type.trim());
    }
    const qs = search.toString();
    return requestJson<AuditLogListResponse>(
      qs ? `/audit/logs?${qs}` : "/audit/logs",
      { token }
    );
  },

  sendChatMessage(
    token: string,
    payload: ChatRequestPayload
  ): Promise<ApiResult<ChatResponse>> {
    return requestJson<ChatResponse>("/chat", {
      method: "POST",
      token,
      body: payload,
      timeoutMs: CHAT_TIMEOUT_MS,
    });
  },

  listConversations(
    token: string,
    params: { limit?: number; skip?: number } = {}
  ): Promise<ApiResult<ConversationListResponse>> {
    const search = new URLSearchParams();
    if (params.limit !== undefined) {
      search.set("limit", String(params.limit));
    }
    if (params.skip !== undefined) {
      search.set("skip", String(params.skip));
    }
    const qs = search.toString();
    return requestJson<ConversationListResponse>(
      qs ? `/conversations?${qs}` : "/conversations",
      { token }
    );
  },

  listConversationMessages(
    token: string,
    conversationId: string,
    params: { limit?: number; skip?: number } = {}
  ): Promise<ApiResult<MessageListResponse>> {
    const search = new URLSearchParams();
    if (params.limit !== undefined) {
      search.set("limit", String(params.limit));
    }
    if (params.skip !== undefined) {
      search.set("skip", String(params.skip));
    }
    const qs = search.toString();
    const basePath = `/conversations/${encodeURIComponent(conversationId)}/messages`;
    return requestJson<MessageListResponse>(qs ? `${basePath}?${qs}` : basePath, {
      token,
    });
  },
};
