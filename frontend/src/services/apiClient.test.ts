import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./apiClient";

describe("apiClient", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("calls /api/v1/health and extracts X-Correlation-ID", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({ status: "ok", app: "IQBAL AI", env: "development" }),
        {
          status: 200,
          headers: {
            "Content-Type": "application/json",
            "X-Correlation-ID": "cid-abc-1234",
          },
        }
      )
    );
    vi.stubGlobal("fetch", fetchMock);

    const res = await apiClient.getHealth();
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/v1/health",
      expect.objectContaining({ method: "GET" })
    );
    expect(res.ok).toBe(true);
    expect(res.statusCode).toBe(200);
    expect(res.data?.app).toBe("IQBAL AI");
    expect(res.correlationId).toBe("cid-abc-1234");
  });

  it("handles HTTP 503 degraded database response gracefully", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({ status: "degraded", database: "disconnected" }),
          {
            status: 503,
            headers: {
              "Content-Type": "application/json",
              "X-Correlation-ID": "cid-db-503",
            },
          }
        )
      )
    );

    const res = await apiClient.getDatabaseHealth();
    expect(res.ok).toBe(false);
    expect(res.statusCode).toBe(503);
    expect(res.data?.database).toBe("disconnected");
    expect(res.correlationId).toBe("cid-db-503");
  });

  it("handles network failures without throwing", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockRejectedValue(new TypeError("Failed to fetch"))
    );

    const res = await apiClient.getHealth();
    expect(res.ok).toBe(false);
    expect(res.statusCode).toBeNull();
    expect(res.errorMessage).toContain("Unable to reach the backend API");
  });

  it("attaches Authorization Bearer token on authenticated endpoints", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          id: "u1",
          email: "iqbal@example.com",
          display_name: "Iqbal",
          role: "OWNER",
          allowed_scopes: ["PUBLIC", "TRUSTED", "PRIVATE", "CONFIDENTIAL"],
          can_access_cloned_voice: true,
          can_access_avatar: true,
          is_active: true,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );
    vi.stubGlobal("fetch", fetchMock);

    const res = await apiClient.getCurrentUser("jwt-secret-token");
    expect(res.ok).toBe(true);
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/v1/auth/me",
      expect.objectContaining({
        method: "GET",
        headers: expect.objectContaining({
          Authorization: "Bearer jwt-secret-token",
        }),
      })
    );
  });

  it("sends JSON body + Bearer token on provisionUser and parses 409 detail", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({ detail: "A user with this identity already exists." }),
        { status: 409, headers: { "Content-Type": "application/json" } }
      )
    );
    vi.stubGlobal("fetch", fetchMock);

    const res = await apiClient.provisionUser("owner-token", {
      firebase_uid: "fb-1",
      email: "a@example.com",
      display_name: "Alice",
      role: "TRUSTED",
    });

    expect(res.ok).toBe(false);
    expect(res.statusCode).toBe(409);
    expect(res.errorMessage).toBe("A user with this identity already exists.");
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/v1/users",
      expect.objectContaining({
        method: "POST",
        headers: expect.objectContaining({
          Authorization: "Bearer owner-token",
          "Content-Type": "application/json",
        }),
      })
    );
  });

  it("serializes audit log filters and attaches Bearer token", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({ items: [], total: 0, limit: 25, skip: 25 }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );
    vi.stubGlobal("fetch", fetchMock);

    const res = await apiClient.listAuditLogs("rev-token", {
      limit: 25,
      skip: 25,
      action: "USER_PROVISION",
      outcome: "DENIED",
      resource_type: "user",
    });

    expect(res.ok).toBe(true);
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/v1/audit/logs?limit=25&skip=25&action=USER_PROVISION&outcome=DENIED&resource_type=user",
      expect.objectContaining({
        headers: expect.objectContaining({
          Authorization: "Bearer rev-token",
        }),
      })
    );
  });

  it("sends authenticated chat requests and parses 429 Retry-After headers", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            conversation: {
              id: "conv-1",
              user_id: "u-owner",
              shared_with_user_ids: [],
              title: "Hello",
              channel: "TEXT",
              visibility_scope: "PRIVATE",
              personality_version: 0,
              created_at: "2026-12-15T10:00:00Z",
              updated_at: "2026-12-15T10:00:00Z",
            },
            user_message: {
              id: "m1",
              conversation_id: "conv-1",
              user_id: "u-owner",
              visibility_scope: "PRIVATE",
              sender: "USER",
              content: "Hello",
              epistemic_tier: null,
              citations: [],
              attachments: [],
              created_at: "2026-12-15T10:00:00Z",
            },
            assistant_message: {
              id: "m2",
              conversation_id: "conv-1",
              user_id: "u-owner",
              visibility_scope: "PRIVATE",
              sender: "TWIN",
              content: "Hi Iqbal!",
              epistemic_tier: "AI_INFERENCE",
              citations: [],
              attachments: [],
              created_at: "2026-12-15T10:00:01Z",
            },
            model: "gemini-3.5-flash-lite",
          }),
          {
            status: 200,
            headers: {
              "Content-Type": "application/json",
              "X-Correlation-ID": "cid-chat-1",
            },
          }
        )
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ detail: "Rate limit exceeded." }),
          {
            status: 429,
            headers: {
              "Content-Type": "application/json",
              "Retry-After": "42",
              "X-Correlation-ID": "cid-chat-429",
            },
          }
        )
      );
    vi.stubGlobal("fetch", fetchMock);

    const okRes = await apiClient.sendChatMessage("chat-jwt", {
      message: "Hello",
      visibility_scope: "PRIVATE",
    });
    expect(okRes.ok).toBe(true);
    expect(okRes.data?.assistant_message.epistemic_tier).toBe("AI_INFERENCE");
    expect(okRes.correlationId).toBe("cid-chat-1");
    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      "http://127.0.0.1:8000/api/v1/chat",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ message: "Hello", visibility_scope: "PRIVATE" }),
        headers: expect.objectContaining({
          Authorization: "Bearer chat-jwt",
          "Content-Type": "application/json",
        }),
      })
    );

    const limitedRes = await apiClient.sendChatMessage("chat-jwt", {
      conversation_id: "conv-1",
      message: "Too fast",
    });
    expect(limitedRes.ok).toBe(false);
    expect(limitedRes.statusCode).toBe(429);
    expect(limitedRes.retryAfterSeconds).toBe(42);
    expect(limitedRes.correlationId).toBe("cid-chat-429");
  });

  it("lists conversations, lists messages, and rejects empty/invalid 200 JSON", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ items: [], total: 0, limit: 50, skip: 0 }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ detail: "Forbidden" }),
          { status: 403, headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(new Response("", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    const convs = await apiClient.listConversations("tok-1", {
      limit: 50,
      skip: 0,
    });
    expect(convs.ok).toBe(true);
    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      "http://127.0.0.1:8000/api/v1/conversations?limit=50&skip=0",
      expect.objectContaining({
        method: "GET",
        headers: expect.objectContaining({ Authorization: "Bearer tok-1" }),
      })
    );

    const msgs = await apiClient.listConversationMessages("tok-1", "conv-99");
    expect(msgs.ok).toBe(false);
    expect(msgs.statusCode).toBe(403);
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      "http://127.0.0.1:8000/api/v1/conversations/conv-99/messages",
      expect.objectContaining({
        method: "GET",
        headers: expect.objectContaining({ Authorization: "Bearer tok-1" }),
      })
    );

    const emptyOk = await apiClient.sendChatMessage("tok-1", {
      message: "Hello",
    });
    expect(emptyOk.ok).toBe(false);
    expect(emptyOk.errorMessage).toContain("empty or invalid response");
  });

  it("handles AbortError timeouts gracefully", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockRejectedValue(new DOMException("Aborted", "AbortError"))
    );

    const res = await apiClient.sendChatMessage("tok-timeout", {
      message: "Hello",
    });
    expect(res.ok).toBe(false);
    expect(res.statusCode).toBeNull();
    expect(res.errorMessage).toContain("timed out");
  });
});
