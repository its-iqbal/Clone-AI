import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthContext, type AuthContextValue } from "../context/AuthContext";
import { apiClient } from "../services/apiClient";
import type { UserProfile, UserRole } from "../types/api";
import { AuditLogsPage } from "./AuditLogsPage";
import { UsersPage } from "./UsersPage";

function makeAuth(role: UserRole): AuthContextValue {
  return {
    status: "authenticated",
    user: {
      id: `id-${role}`,
      email: `${role.toLowerCase()}@example.com`,
      display_name: role,
      role,
      allowed_scopes:
        role === "OWNER"
          ? ["PUBLIC", "TRUSTED", "PRIVATE", "CONFIDENTIAL"]
          : ["PUBLIC"],
      can_access_cloned_voice: false,
      can_access_avatar: false,
      is_active: true,
    },
    errorMessage: null,
    login: vi.fn(),
    logout: vi.fn(),
    getAccessToken: vi.fn().mockResolvedValue(`token-${role}`),
    refreshProfile: vi.fn(),
  };
}

const SAMPLE_USERS: UserProfile[] = [
  {
    id: "u-owner",
    email: "iqbal@example.com",
    display_name: "Iqbal",
    role: "OWNER",
    allowed_scopes: ["PUBLIC", "TRUSTED", "PRIVATE", "CONFIDENTIAL"],
    can_access_cloned_voice: true,
    can_access_avatar: true,
    is_active: true,
  },
  {
    id: "u-guest",
    email: "guest@example.com",
    display_name: "Guest User",
    role: "GUEST",
    allowed_scopes: ["PUBLIC"],
    can_access_cloned_voice: false,
    can_access_avatar: false,
    is_active: true,
  },
];

describe("UsersPage & AuditLogsPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders UsersPage, protects OWNER row, and provisions/updates non-owners", async () => {
    const listSpy = vi.spyOn(apiClient, "listUsers").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: { items: SAMPLE_USERS, total: 2, limit: 20, skip: 0 },
      correlationId: "cid-u1",
      errorMessage: null,
    });
    const provSpy = vi.spyOn(apiClient, "provisionUser").mockResolvedValue({
      ok: true,
      statusCode: 201,
      data: {
        id: "u-trusted",
        email: "friend@example.com",
        display_name: "Friend",
        role: "TRUSTED",
        allowed_scopes: ["PUBLIC", "TRUSTED"],
        can_access_cloned_voice: false,
        can_access_avatar: false,
        is_active: true,
      },
      correlationId: "cid-u2",
      errorMessage: null,
    });
    const roleSpy = vi.spyOn(apiClient, "updateUserRole").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: { ...SAMPLE_USERS[1], role: "REVIEWER", allowed_scopes: ["PUBLIC"] },
      correlationId: "cid-u3",
      errorMessage: null,
    });
    const statusSpy = vi.spyOn(apiClient, "updateUserStatus").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: { ...SAMPLE_USERS[1], is_active: false },
      correlationId: "cid-u4",
      errorMessage: null,
    });

    render(
      <AuthContext.Provider value={makeAuth("OWNER")}>
        <MemoryRouter>
          <UsersPage />
        </MemoryRouter>
      </AuthContext.Provider>
    );

    await waitFor(() => {
      expect(screen.getByText("iqbal@example.com")).toBeInTheDocument();
      expect(screen.getByText("guest@example.com")).toBeInTheDocument();
    });

    // OWNER row is protected (only 1 Deactivate button, belonging to Guest User)
    expect(screen.getByText("Protected")).toBeInTheDocument();
    expect(
      screen.getAllByRole("button", { name: /Deactivate/i })
    ).toHaveLength(1);

    // Provision form does NOT offer OWNER role
    const provisionRoleSelect = screen.getByLabelText("Role");
    expect(
      withinRoleOptions(provisionRoleSelect)
    ).not.toContain("OWNER");

    // Provision a new TRUSTED user
    fireEvent.change(screen.getByLabelText("Firebase UID"), {
      target: { value: "fb-friend" },
    });
    fireEvent.change(screen.getByLabelText("Email"), {
      target: { value: "friend@example.com" },
    });
    fireEvent.change(screen.getByLabelText("Display Name"), {
      target: { value: "Friend" },
    });
    fireEvent.change(provisionRoleSelect, { target: { value: "TRUSTED" } });
    fireEvent.click(screen.getByRole("button", { name: /Provision User/i }));

    await waitFor(() => {
      expect(provSpy).toHaveBeenCalledWith("token-OWNER", {
        firebase_uid: "fb-friend",
        email: "friend@example.com",
        display_name: "Friend",
        role: "TRUSTED",
        can_access_cloned_voice: false,
        can_access_avatar: false,
      });
    });

    // Update guest role & status
    fireEvent.change(screen.getByLabelText("Role for guest@example.com"), {
      target: { value: "REVIEWER" },
    });
    await waitFor(() => {
      expect(roleSpy).toHaveBeenCalledWith("token-OWNER", "u-guest", {
        role: "REVIEWER",
      });
    });

    fireEvent.click(screen.getByRole("button", { name: /Deactivate/i }));
    await waitFor(() => {
      expect(statusSpy).toHaveBeenCalledWith("token-OWNER", "u-guest", {
        is_active: false,
      });
    });
    expect(listSpy).toHaveBeenCalled();
  });

  it("displays REVIEWER sanitized notice and redacted audit entries on AuditLogsPage", async () => {
    const auditSpy = vi.spyOn(apiClient, "listAuditLogs").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: {
        items: [
          {
            id: "a1",
            timestamp: "2026-12-12T00:00:00Z",
            correlation_id: "cid-1",
            actor_user_id: "[REDACTED]",
            actor_role: "OWNER",
            action: "DOC_UPLOAD",
            resource_type: "document",
            resource_id: "[REDACTED]",
            outcome: "SUCCESS",
            ip_address: null,
            metadata: { scope_classification: "RESTRICTED" },
          },
        ],
        total: 1,
        limit: 25,
        skip: 0,
      },
      correlationId: "cid-a1",
      errorMessage: null,
    });

    render(
      <AuthContext.Provider value={makeAuth("REVIEWER")}>
        <MemoryRouter>
          <AuditLogsPage />
        </MemoryRouter>
      </AuthContext.Provider>
    );

    expect(
      screen.getByText(/Sanitized Read-Only Audit View/i)
    ).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText("DOC_UPLOAD")).toBeInTheDocument();
      expect(screen.getByText(/\(\[REDACTED\]\)/)).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText("Outcome"), {
      target: { value: "DENIED" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Apply Filters/i }));

    await waitFor(() => {
      expect(auditSpy).toHaveBeenLastCalledWith(
        "token-REVIEWER",
        expect.objectContaining({ outcome: "DENIED" })
      );
    });
  });

  it("renders empty and error states on AuditLogsPage", async () => {
    vi.spyOn(apiClient, "listAuditLogs").mockResolvedValue({
      ok: false,
      statusCode: 503,
      data: null,
      correlationId: null,
      errorMessage: "Database service is temporarily unavailable.",
    });

    render(
      <AuthContext.Provider value={makeAuth("OWNER")}>
        <MemoryRouter>
          <AuditLogsPage />
        </MemoryRouter>
      </AuthContext.Provider>
    );

    await waitFor(() => {
      expect(
        screen.getByText(/Database service is temporarily unavailable\./i)
      ).toBeInTheDocument();
      expect(
        screen.getByText(/No audit events match the current filters\./i)
      ).toBeInTheDocument();
    });
  });
});

function withinRoleOptions(selectEl: HTMLElement): string[] {
  return Array.from(selectEl.querySelectorAll("option")).map(
    (opt) => opt.getAttribute("value") || ""
  );
}
