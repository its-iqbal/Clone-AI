import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthContext, type AuthContextValue } from "../context/AuthContext";
import { apiClient } from "../services/apiClient";
import type {
  ActivePersonalityResponse,
  PersonalityProfileResponse,
  UserRole,
} from "../types/api";
import { PersonalityPage } from "./PersonalityPage";

function makeAuth(role: UserRole = "OWNER", id = `id-${role}`): AuthContextValue {
  return {
    status: "authenticated",
    user: {
      id,
      email: `${role.toLowerCase()}@example.com`,
      display_name: role,
      role,
      allowed_scopes:
        role === "OWNER"
          ? ["PUBLIC", "TRUSTED", "PRIVATE", "CONFIDENTIAL"]
          : ["PUBLIC", "TRUSTED"],
      can_access_cloned_voice: role === "OWNER",
      can_access_avatar: role === "OWNER",
      is_active: true,
    },
    errorMessage: null,
    login: vi.fn(),
    logout: vi.fn(),
    getAccessToken: vi.fn().mockResolvedValue(`token-${id}`),
    refreshProfile: vi.fn(),
  };
}

const SAMPLE_V1: PersonalityProfileResponse = {
  id: "persona-1",
  version: 1,
  is_active: false,
  name: "Iqbal Core Persona v1",
  core_traits: ["analytical", "curious", "pragmatic", "respectful"],
  tone_by_role: {
    OWNER: "Direct architectural partner",
    TRUSTED: "Warm collaborative advisor",
    GUEST: "Polite professional representative",
    REVIEWER: "Concise objective technical brief",
  },
  role_instructions: {
    OWNER: "Be candid and technical with the owner.",
    TRUSTED: "Share permitted context clearly.",
    GUEST: "Answer using public scope only.",
    REVIEWER: "Focus strictly on documented architecture.",
  },
  boundaries: [
    "Never invent personal experiences, facts, or private history.",
  ],
  style_examples: ["Lead with clarity and cite verified facts."],
  created_by: "system",
  activated_by: "system",
  created_at: "2026-12-16T09:00:00Z",
  activated_at: "2026-12-16T09:00:00Z",
};

const SAMPLE_V2: PersonalityProfileResponse = {
  ...SAMPLE_V1,
  id: "persona-2",
  version: 2,
  is_active: true,
  name: "Iqbal Core Persona v2",
  created_at: "2026-12-16T10:00:00Z",
  activated_at: "2026-12-16T10:00:00Z",
};

const SAMPLE_ACTIVE_OWNER: ActivePersonalityResponse = {
  version: 2,
  is_active: true,
  name: "Iqbal Core Persona v2",
  core_traits: ["analytical", "curious", "pragmatic", "respectful"],
  effective_role: "OWNER",
  effective_tone: "Direct architectural partner",
  effective_role_instruction: "Be candid and technical with the owner.",
  epistemic_notice:
    "Personality configures style only and never overrides verified facts.",
  created_at: "2026-12-16T10:00:00Z",
  id: "persona-2",
  tone_by_role: SAMPLE_V2.tone_by_role,
  role_instructions: SAMPLE_V2.role_instructions,
  boundaries: SAMPLE_V2.boundaries,
  style_examples: SAMPLE_V2.style_examples,
  created_by: "id-OWNER",
  activated_by: "id-OWNER",
  activated_at: "2026-12-16T10:00:00Z",
};

describe("PersonalityPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders active profile, immutable versions, version creation, and activation confirmation for OWNER", async () => {
    vi.spyOn(apiClient, "getActivePersonality").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: SAMPLE_ACTIVE_OWNER,
      correlationId: "cid-p-active",
      errorMessage: null,
    });
    vi.spyOn(apiClient, "listPersonalityVersions").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: {
        items: [SAMPLE_V2, SAMPLE_V1],
        total: 2,
        limit: 20,
        skip: 0,
        active_version: 2,
      },
      correlationId: "cid-p-list",
      errorMessage: null,
    });
    const createSpy = vi
      .spyOn(apiClient, "createPersonalityVersion")
      .mockResolvedValueOnce({
        ok: true,
        statusCode: 201,
        data: { ...SAMPLE_V2, id: "persona-3", version: 3, is_active: false, name: "Iqbal Persona v3" },
        correlationId: "cid-p-create",
        errorMessage: null,
      });
    const activateSpy = vi
      .spyOn(apiClient, "activatePersonalityVersion")
      .mockResolvedValueOnce({
        ok: true,
        statusCode: 200,
        data: { ...SAMPLE_V1, is_active: true },
        correlationId: "cid-p-act",
        errorMessage: null,
      });

    render(
      <AuthContext.Provider value={makeAuth("OWNER")}>
        <MemoryRouter>
          <PersonalityPage />
        </MemoryRouter>
      </AuthContext.Provider>
    );

    expect(
      await screen.findByRole("heading", { name: /Iqbal Core Persona v2/i })
    ).toBeInTheDocument();
    expect(screen.getByText(/Iqbal Core Persona v1/i)).toBeInTheDocument();
    expect(
      screen.getByText(/Personality configures style only and never overrides/i)
    ).toBeInTheDocument();

    // Activation confirmation workflow (cancel does nothing, confirm triggers API)
    fireEvent.click(screen.getByRole("button", { name: /Activate v1/i }));
    expect(
      screen.getByRole("alertdialog", {
        name: /Confirm personality activation/i,
      })
    ).toBeInTheDocument();
    expect(activateSpy).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /^Cancel$/i }));
    expect(
      screen.queryByRole("alertdialog", {
        name: /Confirm personality activation/i,
      })
    ).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Activate v1/i }));
    fireEvent.click(
      screen.getByRole("button", { name: /Confirm Activation/i })
    );
    await waitFor(() => {
      expect(activateSpy).toHaveBeenCalledWith("token-id-OWNER", 1);
    });

    // Create new immutable version
    fireEvent.change(screen.getByLabelText("Profile Name"), {
      target: { value: "Iqbal Persona v3" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Create Personality Version/i })
    );
    await waitFor(() => {
      expect(createSpy).toHaveBeenCalledWith(
        "token-id-OWNER",
        expect.objectContaining({
          name: "Iqbal Persona v3",
          core_traits: ["analytical", "curious", "pragmatic", "respectful"],
          activate: false,
        })
      );
    });
  });

  it("renders read-only active persona for TRUSTED without calling listPersonalityVersions or exposing write controls", async () => {
    vi.spyOn(apiClient, "getActivePersonality").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: {
        version: 2,
        is_active: true,
        name: "Iqbal Core Persona v2",
        core_traits: ["analytical", "curious"],
        effective_role: "TRUSTED",
        effective_tone: "Warm collaborative advisor",
        effective_role_instruction: "Share permitted context clearly.",
        epistemic_notice: "Personality configures style only.",
        created_at: "2026-12-16T10:00:00Z",
        id: null,
        tone_by_role: null,
        role_instructions: null,
        boundaries: null,
        style_examples: null,
        created_by: null,
        activated_by: null,
        activated_at: null,
      },
      correlationId: "cid-p-trusted",
      errorMessage: null,
    });
    const versionsSpy = vi.spyOn(apiClient, "listPersonalityVersions");

    render(
      <AuthContext.Provider value={makeAuth("TRUSTED")}>
        <MemoryRouter>
          <PersonalityPage />
        </MemoryRouter>
      </AuthContext.Provider>
    );

    expect(
      await screen.findByText(/Warm collaborative advisor/i)
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Read-only view of how IQBAL AI communicates/i)
    ).toBeInTheDocument();
    expect(versionsSpy).not.toHaveBeenCalled();
    expect(
      screen.queryByRole("button", { name: /Create Personality Version/i })
    ).not.toBeInTheDocument();
  });

  it("displays API error cleanly and resets state on account switch", async () => {
    const activeSpy = vi
      .spyOn(apiClient, "getActivePersonality")
      .mockResolvedValueOnce({
        ok: false,
        statusCode: 503,
        data: null,
        correlationId: "cid-p-503",
        errorMessage: "Personality state unavailable.",
      })
      .mockResolvedValueOnce({
        ok: true,
        statusCode: 200,
        data: { ...SAMPLE_ACTIVE_OWNER, effective_role: "TRUSTED", tone_by_role: null, role_instructions: null, boundaries: null },
        correlationId: "cid-p-ok2",
        errorMessage: null,
      });

    const { rerender } = render(
      <AuthContext.Provider value={makeAuth("TRUSTED", "trusted-1")}>
        <MemoryRouter>
          <PersonalityPage />
        </MemoryRouter>
      </AuthContext.Provider>
    );

    expect(
      await screen.findByText(/Personality state unavailable\./i)
    ).toBeInTheDocument();
    expect(screen.getByText(/cid: cid-p-503/i)).toBeInTheDocument();

    rerender(
      <AuthContext.Provider value={makeAuth("TRUSTED", "trusted-2")}>
        <MemoryRouter>
          <PersonalityPage />
        </MemoryRouter>
      </AuthContext.Provider>
    );

    expect(
      await screen.findByText(/Direct architectural partner/i)
    ).toBeInTheDocument();
    expect(activeSpy).toHaveBeenCalledTimes(2);
    expect(screen.queryByText(/cid: cid-p-503/i)).not.toBeInTheDocument();
  });
});
