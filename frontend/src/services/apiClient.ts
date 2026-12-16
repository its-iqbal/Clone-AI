import { env } from "../config/env";
import type {
  ActivePersonalityResponse,
  ApiResult,
  AuditLogListResponse,
  AuditLogQueryParams,
  ChatRequestPayload,
  ChatResponse,
  ConfirmDocumentPayload,
  ConversationListResponse,
  CreateManualNotePayload,
  CreatePersonalityVersionPayload,
  DatabaseHealthResponse,
  DocumentChunkListResponse,
  DocumentDeleteResponse,
  DocumentListResponse,
  DocumentQueryParams,
  DocumentRecord,
  LivenessResponse,
  MessageListResponse,
  PersonalityProfileResponse,
  PersonalityVersionListResponse,
  ProvisionUserPayload,
  UpdateDocumentPayload,
  UpdateUserProfilePayload,
  UpdateUserRolePayload,
  UpdateUserStatusPayload,
  UploadDocumentPayload,
  UserListResponse,
  UserProfile,
} from "../types/api";

const API_V1_PREFIX = "/api/v1";
const DEFAULT_TIMEOUT_MS = 5000;
const CHAT_TIMEOUT_MS = 35000;
const KNOWLEDGE_MUTATION_TIMEOUT_MS = 60000;

interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  token?: string;
  body?: unknown | FormData;
  timeoutMs?: number;
}

function extractErrorDetail(parsedBody: unknown, status: number): string {
  if (parsedBody && typeof parsedBody === "object" && "detail" in parsedBody) {
    const detail = (parsedBody as { detail: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) {
      return detail;
    }
    if (Array.isArray(detail)) {
      const messages = detail
        .map((item) => {
          if (item && typeof item === "object" && "msg" in item) {
            const msg = (item as { msg: unknown }).msg;
            return typeof msg === "string" ? msg.trim() : "";
          }
          return "";
        })
        .filter((msg) => msg.length > 0);
      if (messages.length > 0) {
        return messages.join("; ");
      }
    }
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
  const isFormData =
    typeof FormData !== "undefined" && body instanceof FormData;
  if (body !== undefined && !isFormData) {
    headers["Content-Type"] = "application/json";
  }

  try {
    const requestBody =
      body === undefined
        ? undefined
        : isFormData
          ? (body as FormData)
          : JSON.stringify(body);
    const response = await fetch(url, {
      method,
      headers,
      body: requestBody,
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

  uploadDocument(
    token: string,
    payload: UploadDocumentPayload
  ): Promise<ApiResult<DocumentRecord>> {
    const formData = new FormData();
    formData.append("file", payload.file);
    const trimmedTitle = payload.title?.trim();
    if (trimmedTitle) {
      formData.append("title", trimmedTitle);
    }
    if (payload.visibility_scope) {
      formData.append("visibility_scope", payload.visibility_scope);
    }
    const trimmedOrigin = payload.source_origin?.trim();
    if (trimmedOrigin) {
      formData.append("source_origin", trimmedOrigin);
    }
    if (payload.tags) {
      for (const rawTag of payload.tags) {
        const trimmedTag = rawTag.trim();
        if (trimmedTag) {
          formData.append("tags", trimmedTag);
        }
      }
    }
    return requestJson<DocumentRecord>("/documents/upload", {
      method: "POST",
      token,
      body: formData,
      timeoutMs: KNOWLEDGE_MUTATION_TIMEOUT_MS,
    });
  },

  createManualNote(
    token: string,
    payload: CreateManualNotePayload
  ): Promise<ApiResult<DocumentRecord>> {
    return requestJson<DocumentRecord>("/documents/notes", {
      method: "POST",
      token,
      body: payload,
      timeoutMs: KNOWLEDGE_MUTATION_TIMEOUT_MS,
    });
  },

  listDocuments(
    token: string,
    params: DocumentQueryParams = {}
  ): Promise<ApiResult<DocumentListResponse>> {
    const search = new URLSearchParams();
    if (params.limit !== undefined) {
      search.set("limit", String(params.limit));
    }
    if (params.skip !== undefined) {
      search.set("skip", String(params.skip));
    }
    if (params.visibility_scope) {
      search.set("visibility_scope", params.visibility_scope);
    }
    if (params.ingestion_status) {
      search.set("ingestion_status", params.ingestion_status);
    }
    if (params.verification_status) {
      search.set("verification_status", params.verification_status);
    }
    if (params.source_type) {
      search.set("source_type", params.source_type);
    }
    if (params.tag?.trim()) {
      search.set("tag", params.tag.trim());
    }
    const qs = search.toString();
    return requestJson<DocumentListResponse>(
      qs ? `/documents?${qs}` : "/documents",
      { token }
    );
  },

  getDocument(
    token: string,
    documentId: string
  ): Promise<ApiResult<DocumentRecord>> {
    return requestJson<DocumentRecord>(
      `/documents/${encodeURIComponent(documentId)}`,
      { token }
    );
  },

  updateDocument(
    token: string,
    documentId: string,
    payload: UpdateDocumentPayload
  ): Promise<ApiResult<DocumentRecord>> {
    return requestJson<DocumentRecord>(
      `/documents/${encodeURIComponent(documentId)}`,
      {
        method: "PATCH",
        token,
        body: payload,
      }
    );
  },

  confirmDocument(
    token: string,
    documentId: string,
    payload: ConfirmDocumentPayload
  ): Promise<ApiResult<DocumentRecord>> {
    return requestJson<DocumentRecord>(
      `/documents/${encodeURIComponent(documentId)}/confirm`,
      {
        method: "POST",
        token,
        body: payload,
      }
    );
  },

  reindexDocument(
    token: string,
    documentId: string
  ): Promise<ApiResult<DocumentRecord>> {
    return requestJson<DocumentRecord>(
      `/documents/${encodeURIComponent(documentId)}/reindex`,
      {
        method: "POST",
        token,
        timeoutMs: KNOWLEDGE_MUTATION_TIMEOUT_MS,
      }
    );
  },

  deleteDocument(
    token: string,
    documentId: string
  ): Promise<ApiResult<DocumentDeleteResponse>> {
    return requestJson<DocumentDeleteResponse>(
      `/documents/${encodeURIComponent(documentId)}`,
      {
        method: "DELETE",
        token,
      }
    );
  },

  listDocumentChunks(
    token: string,
    documentId: string,
    params: { limit?: number; skip?: number } = {}
  ): Promise<ApiResult<DocumentChunkListResponse>> {
    const search = new URLSearchParams();
    if (params.limit !== undefined) {
      search.set("limit", String(params.limit));
    }
    if (params.skip !== undefined) {
      search.set("skip", String(params.skip));
    }
    const qs = search.toString();
    const basePath = `/documents/${encodeURIComponent(documentId)}/chunks`;
    return requestJson<DocumentChunkListResponse>(
      qs ? `${basePath}?${qs}` : basePath,
      { token }
    );
  },

  getActivePersonality(
    token: string
  ): Promise<ApiResult<ActivePersonalityResponse>> {
    return requestJson<ActivePersonalityResponse>("/personality/active", {
      token,
    });
  },

  listPersonalityVersions(
    token: string,
    params: { limit?: number; skip?: number } = {}
  ): Promise<ApiResult<PersonalityVersionListResponse>> {
    const search = new URLSearchParams();
    if (params.limit !== undefined) {
      search.set("limit", String(params.limit));
    }
    if (params.skip !== undefined) {
      search.set("skip", String(params.skip));
    }
    const qs = search.toString();
    return requestJson<PersonalityVersionListResponse>(
      qs ? `/personality/versions?${qs}` : "/personality/versions",
      { token }
    );
  },

  createPersonalityVersion(
    token: string,
    payload: CreatePersonalityVersionPayload
  ): Promise<ApiResult<PersonalityProfileResponse>> {
    return requestJson<PersonalityProfileResponse>("/personality/versions", {
      method: "POST",
      token,
      body: payload,
    });
  },

  activatePersonalityVersion(
    token: string,
    version: number
  ): Promise<ApiResult<PersonalityProfileResponse>> {
    return requestJson<PersonalityProfileResponse>(
      `/personality/versions/${encodeURIComponent(String(version))}/activate`,
      {
        method: "POST",
        token,
      }
    );
  },
};
