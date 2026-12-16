import { act, render, screen, waitFor } from "@testing-library/react";
import type { User } from "firebase/auth";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useAuth } from "../hooks/useAuth";
import { apiClient } from "../services/apiClient";
import * as firebaseService from "../services/firebase";
import { AuthProvider } from "./AuthContext";

function AuthProbe() {
  const { status, user, errorMessage, logout, getAccessToken } = useAuth();
  return (
    <div>
      <span data-testid="status">{status}</span>
      <span data-testid="role">{user?.role ?? "none"}</span>
      <span data-testid="err">{errorMessage ?? "none"}</span>
      <button type="button" onClick={() => void logout()}>
        Logout
      </button>
      <button type="button" onClick={() => void getAccessToken(true)}>
        FetchToken
      </button>
    </div>
  );
}

describe("AuthProvider", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("handles sign-in -> /auth/me -> logout lifecycle and 403 unauthorized state", async () => {
    let authCallback: ((user: User | null) => void) | null = null;
    vi.spyOn(firebaseService, "subscribeAuthState").mockImplementation((cb) => {
      authCallback = cb;
      cb(null);
      return vi.fn();
    });
    vi.spyOn(firebaseService, "signOutUser").mockResolvedValue(undefined);
    const meSpy = vi.spyOn(apiClient, "getCurrentUser").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: {
        id: "u1",
        email: "iqbal@example.com",
        display_name: "Iqbal",
        role: "OWNER",
        allowed_scopes: ["PUBLIC", "TRUSTED", "PRIVATE", "CONFIDENTIAL"],
        can_access_cloned_voice: true,
        can_access_avatar: true,
        is_active: true,
      },
      correlationId: "cid-1",
      errorMessage: null,
    });

    render(
      <AuthProvider>
        <AuthProbe />
      </AuthProvider>
    );

    expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated");

    const mockFbUser = {
      uid: "fb-owner",
      getIdToken: vi.fn().mockResolvedValue("emulator-jwt-123"),
    } as unknown as User;

    await act(async () => {
      authCallback?.(mockFbUser);
    });

    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("authenticated");
      expect(screen.getByTestId("role")).toHaveTextContent("OWNER");
    });
    expect(meSpy).toHaveBeenCalledWith("emulator-jwt-123");

    // Seed per-user chat sessionStorage and verify logout removes it cleanly
    window.sessionStorage.setItem("iqbal_ai_active_conv_u1", "conv-123");

    // Simulate logout clearing state and chat sessionStorage
    await act(async () => {
      screen.getByRole("button", { name: "Logout" }).click();
    });
    expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated");
    expect(screen.getByTestId("role")).toHaveTextContent("none");
    expect(window.sessionStorage.getItem("iqbal_ai_active_conv_u1")).toBeNull();

    // Simulate 403 unprovisioned/inactive user
    meSpy.mockResolvedValueOnce({
      ok: false,
      statusCode: 403,
      data: null,
      correlationId: "cid-403",
      errorMessage: "Account is not provisioned for this application.",
    });
    await act(async () => {
      authCallback?.(mockFbUser);
    });
    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("unauthorized");
      expect(screen.getByTestId("err")).toHaveTextContent(
        "Account is not provisioned for this application."
      );
    });
  });

  it("returns null safely when Firebase getIdToken rejects during token refresh", async () => {
    let authCallback: ((user: User | null) => void) | null = null;
    vi.spyOn(firebaseService, "subscribeAuthState").mockImplementation((cb) => {
      authCallback = cb;
      cb(null);
      return vi.fn();
    });
    vi.spyOn(apiClient, "getCurrentUser").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: {
        id: "u1",
        email: "iqbal@example.com",
        display_name: "Iqbal",
        role: "OWNER",
        allowed_scopes: ["PUBLIC", "TRUSTED", "PRIVATE", "CONFIDENTIAL"],
        can_access_cloned_voice: true,
        can_access_avatar: true,
        is_active: true,
      },
      correlationId: "cid-1",
      errorMessage: null,
    });

    let tokenResult: string | null | undefined = "sentinel";
    function TokenCheck() {
      const { getAccessToken } = useAuth();
      return (
        <button
          type="button"
          onClick={async () => {
            tokenResult = await getAccessToken(true);
          }}
        >
          CheckToken
        </button>
      );
    }

    render(
      <AuthProvider>
        <TokenCheck />
      </AuthProvider>
    );

    const mockFbUser = {
      uid: "fb-owner",
      getIdToken: vi
        .fn()
        .mockResolvedValueOnce("initial-jwt")
        .mockRejectedValueOnce(new Error("Firebase network error")),
    } as unknown as User;

    await act(async () => {
      authCallback?.(mockFbUser);
    });

    await act(async () => {
      screen.getByRole("button", { name: "CheckToken" }).click();
    });

    expect(tokenResult).toBeNull();
  });

  it("discards stale /auth/me responses after logout and recovers from initial 401 via forced refresh", async () => {
    let authCallback: ((user: User | null) => void) | null = null;
    vi.spyOn(firebaseService, "subscribeAuthState").mockImplementation((cb) => {
      authCallback = cb;
      cb(null);
      return vi.fn();
    });
    vi.spyOn(firebaseService, "signOutUser").mockResolvedValue(undefined);

    let resolveSlowMe: ((value: Awaited<ReturnType<typeof apiClient.getCurrentUser>>) => void) | null =
      null;
    const meSpy = vi
      .spyOn(apiClient, "getCurrentUser")
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveSlowMe = resolve;
          })
      )
      .mockResolvedValueOnce({
        ok: false,
        statusCode: 401,
        data: null,
        correlationId: "cid-401",
        errorMessage: "Expired token.",
      })
      .mockResolvedValueOnce({
        ok: true,
        statusCode: 200,
        data: {
          id: "u-recovered",
          email: "recovered@example.com",
          display_name: "Recovered",
          role: "TRUSTED",
          allowed_scopes: ["PUBLIC", "TRUSTED"],
          can_access_cloned_voice: false,
          can_access_avatar: false,
          is_active: true,
        },
        correlationId: "cid-ok2",
        errorMessage: null,
      });

    render(
      <AuthProvider>
        <AuthProbe />
      </AuthProvider>
    );

    const mockFbUser = {
      uid: "fb-race",
      getIdToken: vi
        .fn()
        .mockResolvedValueOnce("stale-jwt")
        .mockResolvedValueOnce("expired-jwt")
        .mockResolvedValueOnce("fresh-jwt"),
    } as unknown as User;

    // Start slow /auth/me request then log out before it resolves.
    await act(async () => {
      authCallback?.(mockFbUser);
    });
    await act(async () => {
      screen.getByRole("button", { name: "Logout" }).click();
    });
    await act(async () => {
      resolveSlowMe?.({
        ok: true,
        statusCode: 200,
        data: {
          id: "u-stale",
          email: "stale@example.com",
          display_name: "Stale",
          role: "OWNER",
          allowed_scopes: ["PUBLIC", "TRUSTED", "PRIVATE", "CONFIDENTIAL"],
          can_access_cloned_voice: true,
          can_access_avatar: true,
          is_active: true,
        },
        correlationId: "cid-stale",
        errorMessage: null,
      });
    });

    expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated");
    expect(screen.getByTestId("role")).toHaveTextContent("none");

    // Initial 401 triggers single forced refresh -> recovers session.
    await act(async () => {
      authCallback?.(mockFbUser);
    });
    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("authenticated");
      expect(screen.getByTestId("role")).toHaveTextContent("TRUSTED");
    });
    expect(meSpy).toHaveBeenCalledTimes(3);
  });

  it("clears token access while signOut is pending and prevents User A -> User B switch race", async () => {
    let authCallback: ((user: User | null) => void) | null = null;
    vi.spyOn(firebaseService, "subscribeAuthState").mockImplementation((cb) => {
      authCallback = cb;
      cb(null);
      return vi.fn();
    });

    let resolveSignOut: (() => void) | null = null;
    vi.spyOn(firebaseService, "signOutUser").mockImplementation(
      () =>
        new Promise<void>((resolve) => {
          resolveSignOut = resolve;
        })
    );

    let resolveUserAMe: ((value: Awaited<ReturnType<typeof apiClient.getCurrentUser>>) => void) | null =
      null;
    vi.spyOn(apiClient, "getCurrentUser")
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveUserAMe = resolve;
          })
      )
      .mockResolvedValueOnce({
        ok: true,
        statusCode: 200,
        data: {
          id: "u-b",
          email: "b@example.com",
          display_name: "User B",
          role: "TRUSTED",
          allowed_scopes: ["PUBLIC", "TRUSTED"],
          can_access_cloned_voice: false,
          can_access_avatar: false,
          is_active: true,
        },
        correlationId: "cid-ub",
        errorMessage: null,
      });

    let tokenDuringLogout: string | null | undefined = "sentinel";
    function ProbeWithSignOutToken() {
      const { status, user, logout, getAccessToken } = useAuth();
      return (
        <div>
          <span data-testid="status2">{status}</span>
          <span data-testid="role2">{user?.role ?? "none"}</span>
          <button
            type="button"
            onClick={() => {
              void logout();
              void getAccessToken().then((t) => {
                tokenDuringLogout = t;
              });
            }}
          >
            LogoutAndCheckToken
          </button>
        </div>
      );
    }

    render(
      <AuthProvider>
        <ProbeWithSignOutToken />
      </AuthProvider>
    );

    const userA = {
      uid: "fb-a",
      getIdToken: vi.fn().mockResolvedValue("jwt-a"),
    } as unknown as User;
    const userB = {
      uid: "fb-b",
      getIdToken: vi.fn().mockResolvedValue("jwt-b"),
    } as unknown as User;

    // Start slow User A profile load, then switch quickly to User B before User A resolves.
    await act(async () => {
      authCallback?.(userA);
    });
    await act(async () => {
      authCallback?.(userB);
    });
    await waitFor(() => {
      expect(screen.getByTestId("status2")).toHaveTextContent("authenticated");
      expect(screen.getByTestId("role2")).toHaveTextContent("TRUSTED");
    });

    // Late User A resolution MUST NOT overwrite User B's OWNER/TRUSTED role.
    await act(async () => {
      resolveUserAMe?.({
        ok: true,
        statusCode: 200,
        data: {
          id: "u-a",
          email: "a@example.com",
          display_name: "User A",
          role: "OWNER",
          allowed_scopes: ["PUBLIC", "TRUSTED", "PRIVATE", "CONFIDENTIAL"],
          can_access_cloned_voice: true,
          can_access_avatar: true,
          is_active: true,
        },
        correlationId: "cid-ua",
        errorMessage: null,
      });
    });
    expect(screen.getByTestId("role2")).toHaveTextContent("TRUSTED");

    // Start logout (pending signOutUser) and immediately verify getAccessToken() returns null.
    await act(async () => {
      screen.getByRole("button", { name: "LogoutAndCheckToken" }).click();
    });
    await waitFor(() => {
      expect(tokenDuringLogout).toBeNull();
    });
    await act(async () => {
      resolveSignOut?.();
    });
    expect(screen.getByTestId("status2")).toHaveTextContent("unauthenticated");
  });
});
