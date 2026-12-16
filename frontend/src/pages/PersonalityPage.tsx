import {
  AlertCircle,
  CheckCircle2,
  Copy,
  Info,
  Lock,
  Plus,
  RefreshCw,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Badge } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { useAuth } from "../hooks/useAuth";
import { apiClient } from "../services/apiClient";
import type {
  ActivePersonalityResponse,
  ApiResult,
  PersonalityProfileResponse,
  RoleInstructionMap,
  RoleToneMap,
  UserRole,
} from "../types/api";
import { formatDateTime } from "../utils/epistemic";

const ROLES: UserRole[] = ["OWNER", "TRUSTED", "GUEST", "REVIEWER"];
const VERSIONS_PAGE_SIZE = 20;

const EMPTY_TONES: RoleToneMap = {
  OWNER: "",
  TRUSTED: "",
  GUEST: "",
  REVIEWER: "",
};

const EMPTY_INSTRUCTIONS: RoleInstructionMap = {
  OWNER: "",
  TRUSTED: "",
  GUEST: "",
  REVIEWER: "",
};

function parseCommaList(raw: string): string[] {
  return raw
    .split(",")
    .map((item) => item.trim())
    .filter((item) => item.length > 0);
}

function parseLineList(raw: string): string[] {
  return raw
    .split(/\r?\n/)
    .map((item) => item.trim())
    .filter((item) => item.length > 0);
}

export function PersonalityPage() {
  const { user, getAccessToken } = useAuth();
  const isOwner = user?.role === "OWNER";

  const [activeProfile, setActiveProfile] =
    useState<ActivePersonalityResponse | null>(null);
  const [versions, setVersions] = useState<PersonalityProfileResponse[]>([]);
  const [versionsTotal, setVersionsTotal] = useState(0);
  const [versionsSkip, setVersionsSkip] = useState(0);
  const [activeVersionNumber, setActiveVersionNumber] = useState<number | null>(
    null
  );

  const [isLoadingActive, setIsLoadingActive] = useState(true);
  const [isLoadingVersions, setIsLoadingVersions] = useState(false);
  const [isMutating, setIsMutating] = useState(false);

  const [pendingActivateVersion, setPendingActivateVersion] =
    useState<PersonalityProfileResponse | null>(null);

  // Create New Immutable Version form state (OWNER-only)
  const [draftName, setDraftName] = useState("");
  const [draftTraits, setDraftTraits] = useState("");
  const [draftTones, setDraftTones] = useState<RoleToneMap>(EMPTY_TONES);
  const [draftInstructions, setDraftInstructions] =
    useState<RoleInstructionMap>(EMPTY_INSTRUCTIONS);
  const [draftBoundaries, setDraftBoundaries] = useState("");
  const [draftExamples, setDraftExamples] = useState("");
  const [activateOnCreate, setActivateOnCreate] = useState(false);
  const [hasInitializedForm, setHasInitializedForm] = useState(false);

  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [formValidationError, setFormValidationError] = useState<string | null>(
    null
  );
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [lastCorrelationId, setLastCorrelationId] = useState<string | null>(
    null
  );

  const activeSeqRef = useRef(0);
  const versionsSeqRef = useRef(0);
  const prevUserIdRef = useRef<string | null>(user?.id ?? null);
  const activeUserIdRef = useRef<string | null>(user?.id ?? null);
  activeUserIdRef.current = user?.id ?? null;

  const populateEditorFromSource = useCallback(
    (source: {
      name: string;
      core_traits: string[];
      tone_by_role: RoleToneMap;
      role_instructions: RoleInstructionMap;
      boundaries: string[];
      style_examples: string[];
    }) => {
      setDraftName(source.name);
      setDraftTraits(source.core_traits.join(", "));
      setDraftTones({ ...source.tone_by_role });
      setDraftInstructions({ ...source.role_instructions });
      setDraftBoundaries(source.boundaries.join("\n"));
      setDraftExamples(source.style_examples.join("\n"));
      setFormValidationError(null);
    },
    []
  );

  const acquireToken = useCallback(
    async (forceRefresh = false): Promise<string | null> => {
      try {
        const token = await getAccessToken(forceRefresh);
        if (!token) {
          setErrorMessage(
            "Unable to retrieve authentication token. Sign out and sign in again."
          );
          return null;
        }
        return token;
      } catch {
        setErrorMessage(
          "Authentication session error. Please re-authenticate and retry."
        );
        return null;
      }
    },
    [getAccessToken]
  );

  // Single forced token refresh retry for idempotent GETs only.
  const executeIdempotentGet = useCallback(
    async <T,>(
      requestFn: (token: string) => Promise<ApiResult<T>>
    ): Promise<ApiResult<T> | null> => {
      const token = await acquireToken(false);
      if (!token) {
        return null;
      }
      let result = await requestFn(token);
      if (result.statusCode === 401) {
        const refreshedToken = await acquireToken(true);
        if (!refreshedToken) {
          return result;
        }
        result = await requestFn(refreshedToken);
      }
      return result;
    },
    [acquireToken]
  );

  // Reset local state cleanly on account switch.
  useEffect(() => {
    const nextId = user?.id ?? null;
    if (prevUserIdRef.current !== nextId) {
      prevUserIdRef.current = nextId;
      activeSeqRef.current += 1;
      versionsSeqRef.current += 1;
      setActiveProfile(null);
      setVersions([]);
      setVersionsTotal(0);
      setVersionsSkip(0);
      setActiveVersionNumber(null);
      setPendingActivateVersion(null);
      setDraftName("");
      setDraftTraits("");
      setDraftTones(EMPTY_TONES);
      setDraftInstructions(EMPTY_INSTRUCTIONS);
      setDraftBoundaries("");
      setDraftExamples("");
      setActivateOnCreate(false);
      setHasInitializedForm(false);
      setErrorMessage(null);
      setFormValidationError(null);
      setSuccessMessage(null);
      setLastCorrelationId(null);
      setIsMutating(false);
    }
  }, [user?.id]);

  const loadActivePersonality = useCallback(async () => {
    const seq = ++activeSeqRef.current;
    const expectedUserId = activeUserIdRef.current;
    setIsLoadingActive(true);
    setErrorMessage(null);

    try {
      const res = await executeIdempotentGet((token) =>
        apiClient.getActivePersonality(token)
      );
      if (
        seq !== activeSeqRef.current ||
        activeUserIdRef.current !== expectedUserId
      ) {
        return;
      }
      if (!res) {
        return;
      }
      if (res.correlationId) {
        setLastCorrelationId(res.correlationId);
      }
      if (!res.ok || !res.data) {
        setActiveProfile(null);
        setErrorMessage(
          res.errorMessage ?? "Unable to load active personality profile."
        );
        return;
      }
      setActiveProfile(res.data);
      setActiveVersionNumber(res.data.version);
    } finally {
      if (
        seq === activeSeqRef.current &&
        activeUserIdRef.current === expectedUserId
      ) {
        setIsLoadingActive(false);
      }
    }
  }, [executeIdempotentGet]);

  const loadVersions = useCallback(
    async (nextSkip = versionsSkip) => {
      if (!isOwner) {
        setVersions([]);
        setVersionsTotal(0);
        setIsLoadingVersions(false);
        return;
      }
      const seq = ++versionsSeqRef.current;
      const expectedUserId = activeUserIdRef.current;
      setIsLoadingVersions(true);

      try {
        const res = await executeIdempotentGet((token) =>
          apiClient.listPersonalityVersions(token, {
            limit: VERSIONS_PAGE_SIZE,
            skip: nextSkip,
          })
        );
        if (
          seq !== versionsSeqRef.current ||
          activeUserIdRef.current !== expectedUserId
        ) {
          return;
        }
        if (!res) {
          return;
        }
        if (res.correlationId) {
          setLastCorrelationId(res.correlationId);
        }
        if (!res.ok || !res.data) {
          setVersions([]);
          setVersionsTotal(0);
          setErrorMessage(
            res.errorMessage ?? "Unable to load personality version history."
          );
          return;
        }
        setVersions(res.data.items);
        setVersionsTotal(res.data.total);
        setVersionsSkip(res.data.skip);
        setActiveVersionNumber(res.data.active_version);
      } finally {
        if (
          seq === versionsSeqRef.current &&
          activeUserIdRef.current === expectedUserId
        ) {
          setIsLoadingVersions(false);
        }
      }
    },
    [executeIdempotentGet, isOwner, versionsSkip]
  );

  useEffect(() => {
    void loadActivePersonality();
  }, [loadActivePersonality]);

  useEffect(() => {
    if (isOwner) {
      void loadVersions(versionsSkip);
    } else {
      setVersions([]);
      setVersionsTotal(0);
      setIsLoadingVersions(false);
    }
  }, [isOwner, loadVersions, versionsSkip]);

  // Seed OWNER editor once when full active profile loads.
  useEffect(() => {
    if (
      isOwner &&
      !hasInitializedForm &&
      activeProfile &&
      activeProfile.tone_by_role &&
      activeProfile.role_instructions &&
      activeProfile.boundaries
    ) {
      populateEditorFromSource({
        name: `${activeProfile.name} (Draft)`,
        core_traits: activeProfile.core_traits,
        tone_by_role: activeProfile.tone_by_role,
        role_instructions: activeProfile.role_instructions,
        boundaries: activeProfile.boundaries,
        style_examples: activeProfile.style_examples ?? [],
      });
      setHasInitializedForm(true);
    }
  }, [activeProfile, hasInitializedForm, isOwner, populateEditorFromSource]);

  const handleCreateVersion = async (event: FormEvent) => {
    event.preventDefault();
    if (!isOwner) return;

    setFormValidationError(null);
    setErrorMessage(null);
    setSuccessMessage(null);

    const trimmedName = draftName.trim();
    const traits = parseCommaList(draftTraits);
    const boundaries = parseLineList(draftBoundaries);
    const examples = parseLineList(draftExamples);

    if (trimmedName.length < 3) {
      setFormValidationError("Profile name must be at least 3 characters.");
      return;
    }
    if (traits.length === 0) {
      setFormValidationError("Provide at least one core trait.");
      return;
    }
    for (const role of ROLES) {
      if (draftTones[role].trim().length < 3) {
        setFormValidationError(
          `Tone for ${role} must be at least 3 characters.`
        );
        return;
      }
      if (draftInstructions[role].trim().length < 3) {
        setFormValidationError(
          `Role instruction for ${role} must be at least 3 characters.`
        );
        return;
      }
    }
    if (boundaries.length === 0) {
      setFormValidationError("Provide at least one communication boundary.");
      return;
    }

    const expectedUserId = activeUserIdRef.current;
    setIsMutating(true);
    try {
      const token = await acquireToken(false);
      if (!token || activeUserIdRef.current !== expectedUserId) return;

      const res = await apiClient.createPersonalityVersion(token, {
        name: trimmedName,
        core_traits: traits,
        tone_by_role: {
          OWNER: draftTones.OWNER.trim(),
          TRUSTED: draftTones.TRUSTED.trim(),
          GUEST: draftTones.GUEST.trim(),
          REVIEWER: draftTones.REVIEWER.trim(),
        },
        role_instructions: {
          OWNER: draftInstructions.OWNER.trim(),
          TRUSTED: draftInstructions.TRUSTED.trim(),
          GUEST: draftInstructions.GUEST.trim(),
          REVIEWER: draftInstructions.REVIEWER.trim(),
        },
        boundaries,
        style_examples: examples,
        activate: activateOnCreate,
      });

      if (activeUserIdRef.current !== expectedUserId) return;
      if (res.correlationId) setLastCorrelationId(res.correlationId);
      if (!res.ok || !res.data) {
        setErrorMessage(
          res.errorMessage ?? "Failed to create personality version."
        );
        return;
      }

      setSuccessMessage(
        `Created immutable personality version v${res.data.version} ("${res.data.name}")${
          res.data.is_active ? " and activated it." : "."
        }`
      );
      setActivateOnCreate(false);
      await Promise.all([loadActivePersonality(), loadVersions(0)]);
    } finally {
      if (activeUserIdRef.current === expectedUserId) {
        setIsMutating(false);
      }
    }
  };

  const handleConfirmActivate = async () => {
    if (!isOwner || !pendingActivateVersion) return;

    const expectedUserId = activeUserIdRef.current;
    setIsMutating(true);
    setErrorMessage(null);
    setSuccessMessage(null);
    try {
      const token = await acquireToken(false);
      if (!token || activeUserIdRef.current !== expectedUserId) return;

      const targetVersion = pendingActivateVersion.version;
      const res = await apiClient.activatePersonalityVersion(
        token,
        targetVersion
      );
      if (activeUserIdRef.current !== expectedUserId) return;
      if (res.correlationId) setLastCorrelationId(res.correlationId);
      if (!res.ok || !res.data) {
        setErrorMessage(
          res.errorMessage ?? "Failed to activate personality version."
        );
        return;
      }

      setPendingActivateVersion(null);
      setSuccessMessage(
        `Activated personality version v${res.data.version} ("${res.data.name}").`
      );
      await Promise.all([loadActivePersonality(), loadVersions(versionsSkip)]);
    } finally {
      if (activeUserIdRef.current === expectedUserId) {
        setIsMutating(false);
      }
    }
  };

  const handleRefresh = () => {
    void loadActivePersonality();
    if (isOwner) {
      void loadVersions(versionsSkip);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
              My Personality
            </h1>
            <Badge variant="cyan">
              {isOwner ? "OWNER Console" : "Read-Only View"}
            </Badge>
            {activeVersionNumber !== null && (
              <Badge variant="neutral">Active v{activeVersionNumber}</Badge>
            )}
          </div>
          <p className="mt-1 text-sm text-slate-600">
            Versioned digital twin persona, role-tailored communication tone,
            and immutable epistemic boundaries.
          </p>
        </div>

        <Button
          type="button"
          variant="secondary"
          disabled={isLoadingActive || isLoadingVersions || isMutating}
          onClick={handleRefresh}
        >
          <RefreshCw
            className={`h-4 w-4 ${
              isLoadingActive || isLoadingVersions ? "animate-spin" : ""
            }`}
            aria-hidden="true"
          />
          <span>Refresh</span>
        </Button>
      </div>

      {!isOwner && (
        <div
          role="status"
          className="flex items-start gap-2.5 rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-xs text-slate-700"
        >
          <Lock className="mt-0.5 h-4 w-4 shrink-0 text-slate-500" aria-hidden="true" />
          <span>
            Read-only view of how IQBAL AI communicates with your{" "}
            <strong>{user?.role}</strong> role. Only the Owner can view
            cross-role rules or create and activate personality versions.
          </span>
        </div>
      )}

      {errorMessage && (
        <div
          role="alert"
          className="flex items-start justify-between gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700"
        >
          <div className="flex items-start gap-2">
            <AlertCircle
              className="mt-0.5 h-4 w-4 shrink-0"
              aria-hidden="true"
            />
            <span>{errorMessage}</span>
          </div>
          {lastCorrelationId && (
            <span className="shrink-0 font-mono text-xs text-rose-500">
              cid: {lastCorrelationId}
            </span>
          )}
        </div>
      )}

      {successMessage && (
        <div
          role="status"
          className="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800"
        >
          <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{successMessage}</span>
        </div>
      )}

      {/* Active Personality Card */}
      <Card className="p-5">
        {isLoadingActive ? (
          <p className="py-4 text-sm text-slate-500">
            Loading active personality profile...
          </p>
        ) : !activeProfile ? (
          <p className="py-4 text-sm text-slate-500">
            No active personality profile could be loaded.
          </p>
        ) : (
          <div className="space-y-4">
            <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 pb-4">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <Sparkles
                    className="h-4 w-4 text-cyan-600"
                    aria-hidden="true"
                  />
                  <h2 className="text-lg font-semibold text-slate-900">
                    {activeProfile.name}
                  </h2>
                  <Badge variant="success">Active</Badge>
                  <Badge variant="cyan">v{activeProfile.version}</Badge>
                  <Badge variant="neutral">
                    Role: {activeProfile.effective_role}
                  </Badge>
                </div>
                <div className="mt-2.5 flex flex-wrap gap-1.5">
                  {activeProfile.core_traits.map((trait) => (
                    <Badge key={trait} variant="neutral">
                      {trait}
                    </Badge>
                  ))}
                </div>
              </div>
              {activeProfile.activated_at && (
                <p className="text-xs text-slate-500">
                  Activated {formatDateTime(activeProfile.activated_at)}
                </p>
              )}
            </div>

            <div className="grid gap-4 md:grid-cols-2">
              <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-4">
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                  Effective Tone ({activeProfile.effective_role})
                </p>
                <p className="mt-1.5 text-sm text-slate-800">
                  {activeProfile.effective_tone}
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-4">
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                  Effective Role Guidance ({activeProfile.effective_role})
                </p>
                <p className="mt-1.5 text-sm text-slate-800">
                  {activeProfile.effective_role_instruction}
                </p>
              </div>
            </div>

            <div className="flex items-start gap-2.5 rounded-lg border border-cyan-200 bg-cyan-50/60 p-3.5 text-xs text-cyan-900">
              <Info
                className="mt-0.5 h-4 w-4 shrink-0 text-cyan-700"
                aria-hidden="true"
              />
              <div>
                <p className="font-semibold">Epistemic Integrity Notice</p>
                <p className="mt-0.5 text-cyan-800">
                  {activeProfile.epistemic_notice}
                </p>
              </div>
            </div>

            {isOwner &&
              activeProfile.boundaries &&
              activeProfile.tone_by_role &&
              activeProfile.role_instructions && (
                <div className="space-y-4 border-t border-slate-200 pt-4">
                  <div>
                    <h3 className="text-sm font-semibold text-slate-900">
                      Communication Boundaries
                    </h3>
                    <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-slate-700">
                      {activeProfile.boundaries.map((boundary) => (
                        <li key={boundary}>{boundary}</li>
                      ))}
                    </ul>
                  </div>

                  <div>
                    <h3 className="text-sm font-semibold text-slate-900">
                      Role-Specific Tone & Instructions Matrix
                    </h3>
                    <div className="mt-2 grid gap-3 sm:grid-cols-2">
                      {ROLES.map((role) => (
                        <div
                          key={role}
                          className="rounded-lg border border-slate-200 bg-white p-3 text-xs"
                        >
                          <p className="font-semibold text-slate-900">{role}</p>
                          <p className="mt-1 text-slate-600">
                            <span className="font-medium text-slate-700">
                              Tone:{" "}
                            </span>
                            {activeProfile.tone_by_role![role]}
                          </p>
                          <p className="mt-1 text-slate-600">
                            <span className="font-medium text-slate-700">
                              Guidance:{" "}
                            </span>
                            {activeProfile.role_instructions![role]}
                          </p>
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              )}
          </div>
        )}
      </Card>

      {/* OWNER-Only Version History & Immutable Version Creator */}
      {isOwner && (
        <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)]">
          {/* Immutable Version History */}
          <Card className="flex flex-col overflow-hidden">
            <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
              <div>
                <h2 className="text-base font-semibold text-slate-900">
                  Version History
                </h2>
                <p className="text-xs text-slate-500">
                  Versions are immutable. Activating a version switches the
                  atomic pointer safely.
                </p>
              </div>
              <span className="text-xs text-slate-500">
                {versionsTotal} total
              </span>
            </div>

            {pendingActivateVersion && (
              <div
                role="alertdialog"
                aria-label="Confirm personality activation"
                className="border-b border-amber-200 bg-amber-50 px-5 py-3.5 text-xs text-amber-900"
              >
                <div className="flex items-start gap-2">
                  <ShieldAlert
                    className="mt-0.5 h-4 w-4 shrink-0 text-amber-700"
                    aria-hidden="true"
                  />
                  <div className="flex-1">
                    <p className="font-semibold">
                      Activate Version v{pendingActivateVersion.version} (
                      {pendingActivateVersion.name})?
                    </p>
                    <p className="mt-0.5 text-amber-800">
                      This immediately updates IQBAL AI&apos;s active persona
                      across all roles. Existing versions remain preserved.
                    </p>
                    <div className="mt-2.5 flex items-center gap-2">
                      <Button
                        type="button"
                        disabled={isMutating}
                        onClick={() => void handleConfirmActivate()}
                      >
                        {isMutating ? "Activating..." : "Confirm Activation"}
                      </Button>
                      <Button
                        type="button"
                        variant="secondary"
                        disabled={isMutating}
                        onClick={() => setPendingActivateVersion(null)}
                      >
                        Cancel
                      </Button>
                    </div>
                  </div>
                </div>
              </div>
            )}

            <div className="divide-y divide-slate-200">
              {isLoadingVersions ? (
                <p className="p-6 text-center text-sm text-slate-500">
                  Loading personality versions...
                </p>
              ) : versions.length === 0 ? (
                <p className="p-6 text-center text-sm text-slate-500">
                  No personality versions found.
                </p>
              ) : (
                versions.map((ver) => {
                  const isCurrentlyActive =
                    ver.is_active || ver.version === activeVersionNumber;
                  return (
                    <div key={ver.id} className="space-y-2.5 p-4">
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <Badge variant="cyan">v{ver.version}</Badge>
                            <span className="text-sm font-semibold text-slate-900">
                              {ver.name}
                            </span>
                            {isCurrentlyActive && (
                              <Badge variant="success">Active</Badge>
                            )}
                          </div>
                          <p className="mt-1 text-xs text-slate-500">
                            Created {formatDateTime(ver.created_at)}
                            {ver.activated_at
                              ? ` · Last activated ${formatDateTime(ver.activated_at)}`
                              : ""}
                          </p>
                        </div>

                        <div className="flex items-center gap-2">
                          <Button
                            type="button"
                            variant="ghost"
                            disabled={isMutating}
                            onClick={() =>
                              populateEditorFromSource({
                                name: `${ver.name} (Copy)`,
                                core_traits: ver.core_traits,
                                tone_by_role: ver.tone_by_role,
                                role_instructions: ver.role_instructions,
                                boundaries: ver.boundaries,
                                style_examples: ver.style_examples,
                              })
                            }
                          >
                            <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>Clone into Editor</span>
                          </Button>
                          {!isCurrentlyActive && (
                            <Button
                              type="button"
                              variant="secondary"
                              disabled={isMutating}
                              onClick={() => setPendingActivateVersion(ver)}
                            >
                              Activate v{ver.version}
                            </Button>
                          )}
                        </div>
                      </div>

                      <div className="flex flex-wrap gap-1.5">
                        {ver.core_traits.map((trait) => (
                          <Badge key={trait} variant="neutral">
                            {trait}
                          </Badge>
                        ))}
                      </div>
                    </div>
                  );
                })
              )}
            </div>

            {versionsTotal > VERSIONS_PAGE_SIZE && (
              <div className="flex items-center justify-between border-t border-slate-200 px-4 py-3 text-xs text-slate-600">
                <span>
                  {versionsSkip + 1}–
                  {Math.min(versionsSkip + VERSIONS_PAGE_SIZE, versionsTotal)}{" "}
                  of {versionsTotal}
                </span>
                <div className="flex items-center gap-2">
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={versionsSkip === 0 || isLoadingVersions}
                    onClick={() =>
                      setVersionsSkip((prev) =>
                        Math.max(0, prev - VERSIONS_PAGE_SIZE)
                      )
                    }
                  >
                    Previous
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={
                      versionsSkip + VERSIONS_PAGE_SIZE >= versionsTotal ||
                      isLoadingVersions
                    }
                    onClick={() =>
                      setVersionsSkip((prev) => prev + VERSIONS_PAGE_SIZE)
                    }
                  >
                    Next
                  </Button>
                </div>
              </div>
            )}
          </Card>

          {/* Create New Immutable Version */}
          <Card className="p-5">
            <div className="border-b border-slate-200 pb-3">
              <h2 className="text-base font-semibold text-slate-900">
                Create New Personality Version
              </h2>
              <p className="text-xs text-slate-500">
                Creates a brand-new immutable version. Previous versions remain
                untouched for safe rollback.
              </p>
            </div>

            <form
              onSubmit={(e) => void handleCreateVersion(e)}
              className="mt-4 space-y-4"
            >
              {formValidationError && (
                <p
                  role="alert"
                  className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700"
                >
                  {formValidationError}
                </p>
              )}

              <div className="grid gap-4 sm:grid-cols-2">
                <label className="block text-xs font-medium text-slate-700 sm:col-span-2">
                  Profile Name
                  <input
                    type="text"
                    required
                    value={draftName}
                    onChange={(e) => setDraftName(e.target.value)}
                    disabled={isMutating}
                    placeholder="Iqbal Core Persona v2"
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
                  />
                </label>

                <label className="block text-xs font-medium text-slate-700 sm:col-span-2">
                  Core Traits (comma-separated)
                  <input
                    type="text"
                    required
                    value={draftTraits}
                    onChange={(e) => setDraftTraits(e.target.value)}
                    disabled={isMutating}
                    placeholder="analytical, curious, pragmatic, respectful"
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
                  />
                </label>

                {ROLES.map((role) => (
                  <div
                    key={role}
                    className="space-y-2 rounded-lg border border-slate-200 bg-slate-50/70 p-3 sm:col-span-2"
                  >
                    <p className="text-xs font-semibold text-slate-800">
                      {role} Configuration
                    </p>
                    <label className="block text-xs font-medium text-slate-700">
                      {role} Tone
                      <input
                        type="text"
                        required
                        value={draftTones[role]}
                        onChange={(e) =>
                          setDraftTones((prev) => ({
                            ...prev,
                            [role]: e.target.value,
                          }))
                        }
                        disabled={isMutating}
                        className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
                      />
                    </label>
                    <label className="block text-xs font-medium text-slate-700">
                      {role} Instructions
                      <textarea
                        required
                        rows={2}
                        value={draftInstructions[role]}
                        onChange={(e) =>
                          setDraftInstructions((prev) => ({
                            ...prev,
                            [role]: e.target.value,
                          }))
                        }
                        disabled={isMutating}
                        className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
                      />
                    </label>
                  </div>
                ))}

                <label className="block text-xs font-medium text-slate-700 sm:col-span-2">
                  Boundaries (one per line)
                  <textarea
                    required
                    rows={3}
                    value={draftBoundaries}
                    onChange={(e) => setDraftBoundaries(e.target.value)}
                    disabled={isMutating}
                    placeholder="Never fabricate personal facts or experiences."
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
                  />
                </label>

                <label className="block text-xs font-medium text-slate-700 sm:col-span-2">
                  Style Examples (optional, one per line)
                  <textarea
                    rows={2}
                    value={draftExamples}
                    onChange={(e) => setDraftExamples(e.target.value)}
                    disabled={isMutating}
                    placeholder="Lead with concise conclusions followed by verified supporting evidence."
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
                  />
                </label>
              </div>

              <label className="flex items-center gap-2 text-xs text-slate-700">
                <input
                  type="checkbox"
                  checked={activateOnCreate}
                  onChange={(e) => setActivateOnCreate(e.target.checked)}
                  disabled={isMutating}
                  className="rounded border-slate-300 text-cyan-600 focus:ring-cyan-600"
                />
                <span>
                  Activate this version immediately upon creation
                </span>
              </label>

              <div className="flex justify-end">
                <Button type="submit" disabled={isMutating}>
                  <Plus className="h-4 w-4" aria-hidden="true" />
                  <span>
                    {isMutating ? "Creating..." : "Create Personality Version"}
                  </span>
                </Button>
              </div>
            </form>
          </Card>
        </div>
      )}
    </div>
  );
}
