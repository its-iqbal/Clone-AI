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
});
