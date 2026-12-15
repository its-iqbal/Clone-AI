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
});
