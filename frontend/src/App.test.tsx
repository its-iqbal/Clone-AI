import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { AuthContext, type AuthContextValue } from "./context/AuthContext";
import { apiClient } from "./services/apiClient";
import type { UserProfile, UserRole } from "./types/api";

function makeProfile(role: UserRole): UserProfile {
  const scopesByRole: Record<UserRole, UserProfile["allowed_scopes"]> = {
    OWNER: ["PUBLIC", "TRUSTED", "PRIVATE", "CONFIDENTIAL"],
    TRUSTED: ["PUBLIC", "TRUSTED"],
    GUEST: ["PUBLIC"],
    REVIEWER: ["PUBLIC"],
  };
  return {
    id: `user-${role.toLowerCase()}`,
    email: `${role.toLowerCase()}@example.com`,
    display_name: `Test ${role}`,
    role,
    allowed_scopes: scopesByRole[role],
    can_access_cloned_voice: role === "OWNER",
    can_access_avatar: role === "OWNER",
    is_active: true,
  };
}

function makeAuthValue(
  overrides: Partial<AuthContextValue> = {}
): AuthContextValue {
  return {
    status: "authenticated",
    user: makeProfile("OWNER"),
    errorMessage: null,
    login: vi.fn().mockResolvedValue(undefined),
    logout: vi.fn().mockResolvedValue(undefined),
    getAccessToken: vi.fn().mockResolvedValue("mock-jwt-token"),
    refreshProfile: vi.fn().mockResolvedValue(undefined),
    ...overrides,
  };
}

function renderApp(
  initialPath = "/",
  authOverrides: Partial<AuthContextValue> = {}
) {
  const authValue = makeAuthValue(authOverrides);
  const rendered = render(
    <AuthContext.Provider value={authValue}>
      <MemoryRouter initialEntries={[initialPath]}>
        <App />
      </MemoryRouter>
    </AuthContext.Provider>
  );
  return { ...rendered, authValue };
}

function mockHealthyBackend() {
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
}

describe("IQBAL AI Dashboard, Auth & RBAC Navigation", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("redirects unauthenticated users to /login and handles form submission", async () => {
    mockHealthyBackend();
    const loginMock = vi
      .fn()
      .mockRejectedValueOnce(new Error("Invalid email or password."));

    renderApp("/users", {
      status: "unauthenticated",
      user: null,
      login: loginMock,
    });

    expect(await screen.findByText(/Sign in to IQBAL AI/i)).toBeInTheDocument();
    expect(screen.queryByText(/Provision Invited User/i)).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Email address/i), {
      target: { value: "iqbal@example.com" },
    });
    fireEvent.change(screen.getByLabelText(/Password/i), {
      target: { value: "wrong-pass" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Sign in/i }));

    expect(
      await screen.findByText(/Invalid email or password\./i)
    ).toBeInTheDocument();
    expect(loginMock).toHaveBeenCalledWith("iqbal@example.com", "wrong-pass");
  });

  it("blocks unauthorized (unprovisioned/inactive) accounts with Access Denied", async () => {
    mockHealthyBackend();
    const logoutMock = vi.fn().mockResolvedValue(undefined);
    renderApp("/", {
      status: "unauthorized",
      user: null,
      errorMessage: "Account is not provisioned for this application.",
      logout: logoutMock,
    });

    await act(async () => {
      await Promise.resolve();
    });

    expect(screen.getByText(/Access Denied/i)).toBeInTheDocument();
    expect(
      screen.getByText(/Account is not provisioned for this application\./i)
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Sign out/i }));
    expect(logoutMock).toHaveBeenCalledTimes(1);
  });

  it("renders loading state then connected backend & MongoDB status for authenticated user", async () => {
    mockHealthyBackend();

    renderApp("/");
    expect(screen.getByText(/Welcome to IQBAL AI/i)).toBeInTheDocument();
    expect(screen.getAllByText("API: Checking").length).toBeGreaterThanOrEqual(
      1
    );

    await waitFor(() => {
      expect(screen.getByText("API: Connected")).toBeInTheDocument();
      expect(
        screen.getAllByText("MongoDB: Connected").length
      ).toBeGreaterThanOrEqual(1);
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
      expect(
        screen.getAllByText("MongoDB: Degraded").length
      ).toBeGreaterThanOrEqual(1);
    });
  });

  it("enforces role-aware navigation visibility for OWNER, TRUSTED, GUEST, and REVIEWER", async () => {
    mockHealthyBackend();

    // GUEST: sees Overview, AI Chat, Settings — NOT Users, Audit, Knowledge Base
    const guestView = renderApp("/", { user: makeProfile("GUEST") });
    await screen.findByText("API: Connected");
    const guestNav = within(
      screen.getByRole("navigation", { name: /Main navigation/i })
    );
    expect(guestNav.getByText("Overview")).toBeInTheDocument();
    expect(guestNav.getByText("AI Chat")).toBeInTheDocument();
    expect(guestNav.queryByText("Users & Permissions")).not.toBeInTheDocument();
    expect(guestNav.queryByText("Audit Logs")).not.toBeInTheDocument();
    expect(guestNav.queryByText("Knowledge Base")).not.toBeInTheDocument();
    guestView.unmount();

    // TRUSTED: sees My Personality and Memory, NOT Knowledge Base, Users, or Audit Logs
    const trustedView = renderApp("/", { user: makeProfile("TRUSTED") });
    await screen.findByText("API: Connected");
    const trustedNav = within(
      screen.getByRole("navigation", { name: /Main navigation/i })
    );
    expect(trustedNav.getByText("My Personality")).toBeInTheDocument();
    expect(trustedNav.getByText("Memory")).toBeInTheDocument();
    expect(trustedNav.queryByText("Knowledge Base")).not.toBeInTheDocument();
    expect(
      trustedNav.queryByText("Users & Permissions")
    ).not.toBeInTheDocument();
    expect(trustedNav.queryByText("Audit Logs")).not.toBeInTheDocument();
    trustedView.unmount();

    // REVIEWER: sees Audit Logs, NOT Users or Knowledge Base
    const reviewerView = renderApp("/", { user: makeProfile("REVIEWER") });
    await screen.findByText("API: Connected");
    const reviewerNav = within(
      screen.getByRole("navigation", { name: /Main navigation/i })
    );
    expect(reviewerNav.getByText("Audit Logs")).toBeInTheDocument();
    expect(
      reviewerNav.queryByText("Users & Permissions")
    ).not.toBeInTheDocument();
    expect(reviewerNav.queryByText("Knowledge Base")).not.toBeInTheDocument();
    reviewerView.unmount();

    // OWNER: sees Users & Permissions, Audit Logs, and Knowledge Base
    renderApp("/", { user: makeProfile("OWNER") });
    await screen.findByText("API: Connected");
    const ownerNav = within(
      screen.getByRole("navigation", { name: /Main navigation/i })
    );
    expect(ownerNav.getByText("Users & Permissions")).toBeInTheDocument();
    expect(ownerNav.getByText("Audit Logs")).toBeInTheDocument();
    expect(ownerNav.getByText("Knowledge Base")).toBeInTheDocument();
  });

  it("blocks direct route access with 403 when role is insufficient and supports logout", async () => {
    mockHealthyBackend();
    const logoutMock = vi.fn().mockResolvedValue(undefined);
    renderApp("/users", { user: makeProfile("GUEST"), logout: logoutMock });

    await screen.findByText("API: Connected");

    expect(
      screen.getByText(/403 — Insufficient Permissions/i)
    ).toBeInTheDocument();
    expect(screen.queryByText(/Provision Invited User/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Sign out/i }));
    expect(logoutMock).toHaveBeenCalledTimes(1);
  });

  it("blocks TRUSTED direct access to /knowledge with 403 Insufficient Permissions", async () => {
    mockHealthyBackend();
    renderApp("/knowledge", { user: makeProfile("TRUSTED") });

    await screen.findByText("API: Connected");
    expect(
      screen.getByText(/403 — Insufficient Permissions/i)
    ).toBeInTheDocument();
    expect(screen.queryByText(/Ingest Knowledge/i)).not.toBeInTheDocument();
  });

  it("navigates to AI Chat, live Knowledge Base, and placeholder Memory pages for OWNER", async () => {
    mockHealthyBackend();
    vi.spyOn(apiClient, "listConversations").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: { items: [], total: 0, limit: 50, skip: 0 },
      correlationId: "cid-nav-chat",
      errorMessage: null,
    });
    vi.spyOn(apiClient, "listDocuments").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: { items: [], total: 0, limit: 10, skip: 0 },
      correlationId: "cid-nav-docs",
      errorMessage: null,
    });

    renderApp("/");

    await waitFor(() => {
      expect(screen.getByText("API: Connected")).toBeInTheDocument();
    });

    const nav = screen.getByRole("navigation", { name: /Main navigation/i });
    fireEvent.click(within(nav).getByRole("link", { name: /AI Chat/i }));
    expect(
      await screen.findByText(/Start a conversation with IQBAL AI/i)
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /New Chat/i })
    ).toBeInTheDocument();

    fireEvent.click(within(nav).getByRole("link", { name: /Knowledge Base/i }));
    expect(await screen.findByText(/Ingest Knowledge/i)).toBeInTheDocument();

    fireEvent.click(within(nav).getByRole("link", { name: /^Memory/i }));
    expect(
      screen.getByText(/Planned Module — Not Yet Active/i)
    ).toBeInTheDocument();
  });
});
