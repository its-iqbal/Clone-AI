import { act, render, screen, waitFor } from "@testing-library/react";
import type { User } from "firebase/auth";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useAuth } from "../hooks/useAuth";
import { apiClient } from "../services/apiClient";
import * as firebaseService from "../services/firebase";
import { AuthProvider } from "./AuthContext";

function AuthProbe() {
  const { status, user, errorMessage, logout } = useAuth();
  return (
    <div>
      <span data-testid="status">{status}</span>
      <span data-testid="role">{user?.role ?? "none"}</span>
      <span data-testid="err">{errorMessage ?? "none"}</span>
      <button type="button" onClick={() => void logout()}>
        Logout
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

    // Simulate logout clearing state
    await act(async () => {
      screen.getByRole("button", { name: "Logout" }).click();
    });
    expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated");
    expect(screen.getByTestId("role")).toHaveTextContent("none");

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
});
