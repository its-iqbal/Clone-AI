import { describe, expect, it } from "vitest";
import { buildEnvConfig } from "./env";

describe("buildEnvConfig", () => {
  it("enables emulator in development only when VITE_USE_FIREBASE_EMULATOR=true", () => {
    const enabled = buildEnvConfig({
      DEV: true,
      PROD: false,
      VITE_USE_FIREBASE_EMULATOR: "true",
    });
    expect(enabled.firebase.useEmulator).toBe(true);
    expect(enabled.firebase.projectId).toBe("iqbal-ai-local");
    expect(enabled.firebase.apiKey).toBe("demo-emulator-api-key");

    const omitted = buildEnvConfig({
      DEV: true,
      PROD: false,
    });
    expect(omitted.firebase.useEmulator).toBe(false);

    const disabled = buildEnvConfig({
      DEV: true,
      PROD: false,
      VITE_USE_FIREBASE_EMULATOR: "false",
    });
    expect(disabled.firebase.useEmulator).toBe(false);
  });

  it("never enables emulator in production even if flag is set", () => {
    const prod = buildEnvConfig({
      DEV: false,
      PROD: true,
      VITE_USE_FIREBASE_EMULATOR: "true",
      VITE_FIREBASE_PROJECT_ID: "iqbal-ai-prod",
      VITE_FIREBASE_API_KEY: "real-public-web-key",
    });
    expect(prod.firebase.useEmulator).toBe(false);
    expect(prod.firebase.projectId).toBe("iqbal-ai-prod");
  });

  it("rejects missing or placeholder Firebase config in production", () => {
    expect(() =>
      buildEnvConfig({
        DEV: false,
        PROD: true,
        VITE_FIREBASE_API_KEY: "real-public-web-key",
      })
    ).toThrow(/VITE_FIREBASE_PROJECT_ID/);

    expect(() =>
      buildEnvConfig({
        DEV: false,
        PROD: true,
        VITE_FIREBASE_PROJECT_ID: "iqbal-ai-local",
        VITE_FIREBASE_API_KEY: "real-public-web-key",
      })
    ).toThrow(/VITE_FIREBASE_PROJECT_ID/);

    expect(() =>
      buildEnvConfig({
        DEV: false,
        PROD: true,
        VITE_FIREBASE_PROJECT_ID: "iqbal-ai-prod",
      })
    ).toThrow(/VITE_FIREBASE_API_KEY/);

    expect(() =>
      buildEnvConfig({
        DEV: false,
        PROD: true,
        VITE_FIREBASE_PROJECT_ID: "iqbal-ai-prod",
        VITE_FIREBASE_API_KEY: "demo-emulator-api-key",
      })
    ).toThrow(/VITE_FIREBASE_API_KEY/);
  });
});
