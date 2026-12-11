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
});
