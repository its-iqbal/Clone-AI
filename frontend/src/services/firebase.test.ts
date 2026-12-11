import { afterEach, describe, expect, it, vi } from "vitest";

describe("firebase emulator isolation", () => {
  afterEach(() => {
    vi.resetModules();
    vi.restoreAllMocks();
  });

  it("connects to Auth Emulator only when useEmulator is true", async () => {
    const connectAuthEmulatorMock = vi.fn();
    vi.doMock("firebase/app", () => ({
      getApps: () => [],
      getApp: vi.fn(),
      initializeApp: vi.fn(() => ({ name: "mock-app" })),
    }));
    vi.doMock("firebase/auth", () => ({
      getAuth: vi.fn(() => ({ name: "mock-auth" })),
      connectAuthEmulator: connectAuthEmulatorMock,
      onAuthStateChanged: vi.fn(),
      signInWithEmailAndPassword: vi.fn(),
      signOut: vi.fn(),
    }));
    vi.doMock("../config/env", () => ({
      env: {
        apiBaseUrl: "http://127.0.0.1:8000",
        firebase: {
          apiKey: "demo-emulator-api-key",
          authDomain: "iqbal-ai-local.firebaseapp.com",
          projectId: "iqbal-ai-local",
          useEmulator: true,
          authEmulatorUrl: "http://127.0.0.1:9099",
        },
      },
    }));

    const { getFirebaseAuth } = await import("./firebase");
    getFirebaseAuth();

    expect(connectAuthEmulatorMock).toHaveBeenCalledTimes(1);
    expect(connectAuthEmulatorMock).toHaveBeenCalledWith(
      { name: "mock-auth" },
      "http://127.0.0.1:9099",
      { disableWarnings: true }
    );
  });

  it("never connects to Auth Emulator when useEmulator is false", async () => {
    const connectAuthEmulatorMock = vi.fn();
    vi.doMock("firebase/app", () => ({
      getApps: () => [],
      getApp: vi.fn(),
      initializeApp: vi.fn(() => ({ name: "mock-app" })),
    }));
    vi.doMock("firebase/auth", () => ({
      getAuth: vi.fn(() => ({ name: "mock-auth" })),
      connectAuthEmulator: connectAuthEmulatorMock,
      onAuthStateChanged: vi.fn(),
      signInWithEmailAndPassword: vi.fn(),
      signOut: vi.fn(),
    }));
    vi.doMock("../config/env", () => ({
      env: {
        apiBaseUrl: "https://api.iqbal.example.com",
        firebase: {
          apiKey: "real-prod-web-key",
          authDomain: "iqbal-ai-prod.firebaseapp.com",
          projectId: "iqbal-ai-prod",
          useEmulator: false,
          authEmulatorUrl: "http://127.0.0.1:9099",
        },
      },
    }));

    const { getFirebaseAuth } = await import("./firebase");
    getFirebaseAuth();

    expect(connectAuthEmulatorMock).not.toHaveBeenCalled();
  });
});
