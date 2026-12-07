import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { apiClient } from "./services/apiClient";

function renderApp(initialPath = "/") {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <App />
    </MemoryRouter>
  );
}

describe("IQBAL AI Dashboard", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders loading state then connected backend & MongoDB status", async () => {
    vi.spyOn(apiClient, "getHealth").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: { status: "ok", app: "IQBAL AI", env: "development" },
      correlationId: "cid-live-1",
      errorMessage: null,
    });
    vi.spyOn(apiClient, "getDatabaseHealth").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: { status: "ok", database: "connected" },
      correlationId: "cid-live-2",
      errorMessage: null,
    });

    renderApp("/");
    expect(screen.getByText(/Welcome to IQBAL AI/i)).toBeInTheDocument();
    expect(screen.getAllByText("API: Checking").length).toBeGreaterThanOrEqual(1);

    await waitFor(() => {
      expect(screen.getByText("API: Connected")).toBeInTheDocument();
      expect(screen.getAllByText("MongoDB: Connected").length).toBeGreaterThanOrEqual(1);
    });

    expect(screen.getByText("cid-live-2")).toBeInTheDocument();
    expect(screen.getByText("Demo Preview Data")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Open AI Chat/i })
    ).toBeInTheDocument();
  });

  it("displays degraded MongoDB state (503) and offline backend error state", async () => {
    vi.spyOn(apiClient, "getHealth").mockResolvedValue({
      ok: false,
      statusCode: null,
      data: null,
      correlationId: null,
      errorMessage: "Unable to reach the backend API.",
    });
    vi.spyOn(apiClient, "getDatabaseHealth").mockResolvedValue({
      ok: false,
      statusCode: 503,
      data: { status: "degraded", database: "disconnected" },
      correlationId: "cid-deg-503",
      errorMessage: "Backend responded with HTTP 503.",
    });

    renderApp("/");

    await waitFor(() => {
      expect(screen.getByText("API: Offline")).toBeInTheDocument();
      expect(screen.getAllByText("MongoDB: Degraded").length).toBeGreaterThanOrEqual(1);
    });
  });

  it("navigates to AI Chat and placeholder pages cleanly", async () => {
    vi.spyOn(apiClient, "getHealth").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: { status: "ok", app: "IQBAL AI", env: "development" },
      correlationId: null,
      errorMessage: null,
    });
    vi.spyOn(apiClient, "getDatabaseHealth").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: { status: "ok", database: "connected" },
      correlationId: null,
      errorMessage: null,
    });

    renderApp("/");

    await waitFor(() => {
      expect(screen.getByText("API: Connected")).toBeInTheDocument();
    });

    const nav = screen.getByRole("navigation", { name: /Main navigation/i });
    fireEvent.click(within(nav).getByRole("link", { name: /AI Chat/i }));
    expect(
      screen.getByText(/AI Chat Not Yet Enabled \(Milestone 1.5\)/i)
    ).toBeInTheDocument();

    fireEvent.click(within(nav).getByRole("link", { name: /Knowledge Base/i }));
    expect(
      screen.getByText(/Planned Module — Not Yet Active/i)
    ).toBeInTheDocument();
  });
});
