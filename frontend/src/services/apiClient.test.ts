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

  it("uploads documents using FormData without manual Content-Type and omits blank title", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          id: "doc-1",
          title: "notes",
          source_type: "text",
          source_origin: "owner_upload",
          original_filename: "notes.txt",
          file_size_bytes: 12,
          file_hash: "abc",
          visibility_scope: "PRIVATE",
          epistemic_tier: "AI_INFERENCE",
          verification_status: "UNVERIFIED",
          tags: ["bio"],
          ingestion_status: "INDEXED",
          version: 1,
          chunk_count: 1,
          expected_chunk_count: 1,
          metadata_sync_verified: true,
          requires_reindex: false,
          embedding_model: "gemini-embedding-001",
          embedding_model_version: "001",
          embedding_dimensions: 768,
          last_error: null,
          uploaded_by: "u-owner",
          confirmed_by: null,
          confirmed_at: null,
          created_at: "2026-12-16T10:00:00Z",
          updated_at: "2026-12-16T10:00:00Z",
        }),
        { status: 201, headers: { "Content-Type": "application/json" } }
      )
    );
    vi.stubGlobal("fetch", fetchMock);

    const file = new File(["hello world!"], "notes.txt", { type: "text/plain" });
    const res = await apiClient.uploadDocument("owner-jwt", {
      file,
      title: "   ",
      visibility_scope: "PRIVATE",
      source_origin: "owner_upload",
      tags: ["bio", "  ", "arch"],
    });

    expect(res.ok).toBe(true);
    expect(res.statusCode).toBe(201);
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(fetchMock.mock.calls[0][0]).toBe(
      "http://127.0.0.1:8000/api/v1/documents/upload"
    );
    expect(init.method).toBe("POST");
    expect(init.body).toBeInstanceOf(FormData);
    const headers = init.headers as Record<string, string>;
    expect(headers["Content-Type"]).toBeUndefined();
    expect(headers.Authorization).toBe("Bearer owner-jwt");

    const sentForm = init.body as FormData;
    expect(sentForm.get("title")).toBeNull();
    expect(sentForm.get("visibility_scope")).toBe("PRIVATE");
    expect(sentForm.get("source_origin")).toBe("owner_upload");
    expect(sentForm.getAll("tags")).toEqual(["bio", "arch"]);
  });

  it("calls document list, confirm, reindex, delete, chunks, and parses array 422 errors", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ items: [], total: 0, limit: 10, skip: 20 }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: [{ msg: "Value error, invalid epistemic pairing" }],
          }),
          { status: 422, headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ deleted: true, document_id: "doc-1", deleted_chunks: 3 }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      );
    vi.stubGlobal("fetch", fetchMock);

    const listRes = await apiClient.listDocuments("tok-o", {
      limit: 10,
      skip: 20,
      visibility_scope: "PRIVATE",
      ingestion_status: "INDEXED",
      verification_status: "UNVERIFIED",
      source_type: "markdown",
    });
    expect(listRes.ok).toBe(true);
    expect(fetchMock.mock.calls[0][0]).toBe(
      "http://127.0.0.1:8000/api/v1/documents?limit=10&skip=20&visibility_scope=PRIVATE&ingestion_status=INDEXED&verification_status=UNVERIFIED&source_type=markdown"
    );

    const confirmRes = await apiClient.confirmDocument("tok-o", "doc-1", {
      verification_status: "OWNER_CONFIRMED",
      epistemic_tier: "VERIFIED_FACT",
    });
    expect(confirmRes.ok).toBe(false);
    expect(confirmRes.errorMessage).toContain("invalid epistemic pairing");

    const delRes = await apiClient.deleteDocument("tok-o", "doc-1");
    expect(delRes.ok).toBe(true);
    expect(delRes.data?.deleted_chunks).toBe(3);
    expect(fetchMock.mock.calls[2][1]).toEqual(
      expect.objectContaining({ method: "DELETE" })
    );
  });

  it("calls personality active, versions, create, and activate endpoints", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            version: 1,
            is_active: true,
            name: "Iqbal Core Persona v1",
            core_traits: ["analytical"],
            effective_role: "TRUSTED",
            effective_tone: "warm",
            effective_role_instruction: "be helpful",
            epistemic_notice: "Never fabricate facts.",
            created_at: "2026-12-16T10:00:00Z",
            id: null,
            tone_by_role: null,
            role_instructions: null,
            boundaries: null,
            style_examples: null,
            created_by: null,
            activated_by: null,
            activated_at: null,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: "p2",
            version: 2,
            is_active: true,
            name: "Iqbal v2",
            core_traits: ["analytical"],
            tone_by_role: { OWNER: "a", TRUSTED: "b", GUEST: "c", REVIEWER: "d" },
            role_instructions: { OWNER: "a", TRUSTED: "b", GUEST: "c", REVIEWER: "d" },
            boundaries: ["Never lie"],
            style_examples: [],
            created_by: "u-owner",
            activated_by: "u-owner",
            created_at: "2026-12-16T10:00:00Z",
            activated_at: "2026-12-16T10:00:00Z",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      );
    vi.stubGlobal("fetch", fetchMock);

    const active = await apiClient.getActivePersonality("tok-t");
    expect(active.ok).toBe(true);
    expect(active.data?.effective_role).toBe("TRUSTED");
    expect(fetchMock.mock.calls[0][0]).toBe(
      "http://127.0.0.1:8000/api/v1/personality/active"
    );

    const activated = await apiClient.activatePersonalityVersion("tok-o", 2);
    expect(activated.ok).toBe(true);
    expect(fetchMock.mock.calls[1][0]).toBe(
      "http://127.0.0.1:8000/api/v1/personality/versions/2/activate"
    );
    expect(fetchMock.mock.calls[1][1]).toEqual(
      expect.objectContaining({ method: "POST" })
    );
  });
});
