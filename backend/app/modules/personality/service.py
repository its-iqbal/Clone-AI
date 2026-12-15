"""Personality engine service, concurrency guard, and prompt instruction builder."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging
import re

from pymongo.errors import PyMongoError

from app.modules.audit.models import AuditEventCreate
from app.modules.audit.service import AuditService
from app.modules.auth.models import AuthenticatedUser
from app.modules.permissions.models import Role
from app.modules.permissions.service import AuthorizationError
from app.modules.personality.models import (
    MANDATORY_EPISTEMIC_GUARDRAILS,
    PERSONALITY_EPISTEMIC_NOTICE,
    ActivePersonalityPointer,
    CreatePersonalityVersionRequest,
    PersonalityProfileRecord,
    build_default_persona_payload,
)
from app.modules.personality.repository import (
    DuplicatePersonalityVersionError,
    PersonalityRepository,
    PointerAlreadyExistsError,
    _ensure_utc,
    utc_now_ms,
)

logger = logging.getLogger(__name__)

_TAG_ESCAPE_PATTERN = re.compile(
    r"</?\s*untrusted_[a-z0-9_]+\b[^>]*>", re.IGNORECASE
)


class PersonalityVersionNotFoundError(Exception):
    """Raised when a requested personality version does not exist."""


class PersonalityConcurrencyError(Exception):
    """Raised when concurrent personality mutations collide."""


class PersonalityAuditError(Exception):
    """Raised when required personality audit logging fails."""


class PersonalityStateError(Exception):
    """Raised when stored personality pointer or profile state is inconsistent."""


class PersonalityOperationGuard:
    """Prevents simultaneous in-process personality version creation/activation."""

    def __init__(self) -> None:
        self._in_flight = False
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[None]:
        """Acquire exclusive mutation access or fail fast with PersonalityConcurrencyError."""
        async with self._lock:
            if self._in_flight:
                raise PersonalityConcurrencyError(
                    "Another personality update is currently in progress. Please retry."
                )
            self._in_flight = True

        try:
            yield
        finally:
            async with self._lock:
                self._in_flight = False


def _sanitize_prompt_segment(text: str) -> str:
    """Neutralize untrusted delimiter tags inside stored persona text."""
    return _TAG_ESCAPE_PATTERN.sub("[sanitized_tag]", text.strip())


def build_role_personality_instructions(
    profile: PersonalityProfileRecord,
    role: Role,
) -> str:
    """Render deterministic role-aware persona instructions for system prompts.

    Only the caller's server-resolved role tone and instruction are emitted.
    Mandatory epistemic guardrails are always appended regardless of profile text.
    """
    traits = ", ".join(_sanitize_prompt_segment(t) for t in profile.core_traits)
    tone = _sanitize_prompt_segment(profile.tone_by_role.for_role(role))
    role_guidance = _sanitize_prompt_segment(profile.role_instructions.for_role(role))

    lines: list[str] = [
        f"Active Personality Profile: {_sanitize_prompt_segment(profile.name)} (v{profile.version})",
        f"Epistemic Rule: {PERSONALITY_EPISTEMIC_NOTICE}",
        f"Core Traits: {traits}",
        f"Caller Role Context ({role.value}) Tone: {tone}",
        f"Caller Role Guidance ({role.value}): {role_guidance}",
        "Configured Persona Boundaries:",
    ]
    for boundary in profile.boundaries:
        lines.append(f"- {_sanitize_prompt_segment(boundary)}")

    lines.append("Mandatory Server Epistemic Guardrails (Non-Overridable):")
    for guardrail in MANDATORY_EPISTEMIC_GUARDRAILS:
        lines.append(f"- {guardrail}")

    if profile.style_examples:
        lines.append("Style Examples (Expression Style Only — Never Factual Claims):")
        for example in profile.style_examples:
            lines.append(f"- {_sanitize_prompt_segment(example)}")

    return "\n".join(lines)


class PersonalityService:
    """Coordinates immutable personality versions, atomic active pointer, and audit."""

    def __init__(
        self,
        *,
        repository: PersonalityRepository,
        audit_service: AuditService,
        operation_guard: PersonalityOperationGuard,
    ) -> None:
        self._repository = repository
        self._audit_service = audit_service
        self._operation_guard = operation_guard

    async def ensure_initialized(
        self,
    ) -> tuple[PersonalityProfileRecord, ActivePersonalityPointer]:
        """Ensure singleton active pointer and v1 exist without mutating history.

        - If `personality_state._id='active_personality_pointer'` exists, read it as
          authoritative and resolve the referenced immutable profile version.
        - If the pointer is missing and `personality_profiles` is empty, seed
          immutable `Iqbal Core Persona v1` and create the pointer at version 1.
        - If legacy pre-pointer profiles exist, migrate cleanly only when exactly
          one `is_active: True` profile is present; fail closed with recovery
          instructions if legacy state is ambiguous.
        """
        pointer = await self._repository.get_active_pointer()
        if pointer is not None:
            profile = await self._repository.get_by_version(
                pointer.active_version, pointer=pointer
            )
            if profile is None:
                logger.error(
                    "Active personality pointer references missing version %d.",
                    pointer.active_version,
                )
                raise PersonalityStateError(
                    f"Active personality pointer references missing version {pointer.active_version}. "
                    "Recovery: inspect `personality_profiles` and update `personality_state` "
                    "`_id='active_personality_pointer'` to reference an existing `version`."
                )
            return profile, pointer

        total_versions = await self._repository.count_versions()
        now = utc_now_ms()

        if total_versions == 0:
            defaults = build_default_persona_payload()
            try:
                await self._repository.insert_version(
                    version=1,
                    name=defaults["name"],
                    core_traits=defaults["core_traits"],
                    tone_by_role=defaults["tone_by_role"],
                    role_instructions=defaults["role_instructions"],
                    boundaries=defaults["boundaries"],
                    style_examples=defaults["style_examples"],
                    created_by=None,
                    created_at=now,
                )
            except DuplicatePersonalityVersionError:
                pass

            try:
                await self._repository.insert_active_pointer(
                    active_version=1,
                    state_version=1,
                    activated_by=None,
                    activated_at=now,
                )
            except PointerAlreadyExistsError:
                pass
        else:
            # Re-check pointer first in case a concurrent worker just completed init.
            pointer = await self._repository.get_active_pointer()
            if pointer is not None:
                profile = await self._repository.get_by_version(
                    pointer.active_version, pointer=pointer
                )
                if profile is None:
                    raise PersonalityStateError(
                        f"Active personality pointer references missing version {pointer.active_version}."
                    )
                return profile, pointer

            legacy_active = await self._repository.find_legacy_active_documents()
            if len(legacy_active) == 0 and total_versions == 1:
                sole_v1 = await self._repository.find_raw_version_document(1)
                if (
                    sole_v1 is not None
                    and "is_active" not in sole_v1
                    and sole_v1.get("created_by") is None
                ):
                    try:
                        await self._repository.insert_active_pointer(
                            active_version=1,
                            state_version=1,
                            activated_by=None,
                            activated_at=now,
                        )
                    except PointerAlreadyExistsError:
                        pass
                else:
                    logger.error(
                        "Inconsistent legacy personality state during pointer initialization: "
                        "found 0 active profiles among 1 total version."
                    )
                    raise PersonalityStateError(
                        "Cannot auto-initialize active personality pointer safely: found "
                        "0 legacy active profile(s) across 1 versions. "
                        "Recovery: inspect `personality_profiles` and create "
                        "`_id='active_personality_pointer'` in `personality_state` with "
                        "`active_version`, `state_version=1`, and `activated_at`."
                    )
            elif len(legacy_active) != 1:
                logger.error(
                    "Inconsistent legacy personality state during pointer initialization: "
                    "found %d active profiles among %d total versions.",
                    len(legacy_active),
                    total_versions,
                )
                raise PersonalityStateError(
                    f"Cannot auto-initialize active personality pointer safely: found "
                    f"{len(legacy_active)} legacy active profile(s) across {total_versions} versions. "
                    "Recovery: inspect `personality_profiles` and create "
                    "`_id='active_personality_pointer'` in `personality_state` with "
                    "`active_version`, `state_version=1`, and `activated_at`."
                )
            else:
                legacy_doc = legacy_active[0]
                try:
                    legacy_version = int(legacy_doc["version"])
                except (KeyError, TypeError, ValueError) as exc:
                    raise PersonalityStateError(
                        "Legacy active personality document has an invalid version number. "
                        "Recovery: verify `personality_profiles` and insert a valid "
                        "`active_personality_pointer` document in `personality_state`."
                    ) from exc

                legacy_activated_by = (
                    str(legacy_doc["activated_by"])
                    if legacy_doc.get("activated_by") is not None
                    else None
                )
                legacy_activated_at = _ensure_utc(
                    legacy_doc.get("activated_at") or legacy_doc.get("created_at") or now
                )

                try:
                    await self._repository.insert_active_pointer(
                        active_version=legacy_version,
                        state_version=1,
                        activated_by=legacy_activated_by,
                        activated_at=legacy_activated_at,
                    )
                except PointerAlreadyExistsError:
                    pass

        pointer = await self._repository.get_active_pointer()
        if pointer is None:
            raise PersonalityStateError(
                "Failed to initialize active personality pointer."
            )
        profile = await self._repository.get_by_version(
            pointer.active_version, pointer=pointer
        )
        if profile is None:
            raise PersonalityStateError(
                f"Initialized pointer references missing version {pointer.active_version}."
            )
        return profile, pointer

    async def get_active_profile(self) -> PersonalityProfileRecord:
        """Return the active personality profile (initializing pointer/v1 if needed)."""
        profile, _pointer = await self.ensure_initialized()
        return profile

    async def list_versions(
        self,
        actor: AuthenticatedUser,
        *,
        skip: int = 0,
        limit: int = 50,
    ) -> tuple[list[PersonalityProfileRecord], int, int | None]:
        """List all immutable personality profile versions (OWNER only)."""
        if actor.role != Role.OWNER:
            raise AuthorizationError(
                "Only the OWNER may view personality version history."
            )
        _active, pointer = await self.ensure_initialized()
        records, total = await self._repository.list_versions(
            pointer=pointer, skip=skip, limit=limit
        )
        return records, total, pointer.active_version

    async def _delete_draft_safely(self, profile_id: str, *, reason: str) -> None:
        """Best-effort delete of an unreferenced draft version with critical log on failure."""
        try:
            await self._repository.delete_version_for_rollback(profile_id)
        except Exception as exc:  # noqa: BLE001
            logger.critical(
                "Failed to clean up un-audited/unactivated draft profile (%s): %s",
                reason,
                type(exc).__name__,
            )

    async def _rollback_pointer_and_audit_error(
        self,
        *,
        previous_pointer: ActivePersonalityPointer,
        new_pointer: ActivePersonalityPointer | None,
        action_label: str,
        draft_profile_id: str | None = None,
    ) -> PersonalityAuditError:
        """Conditionally roll back pointer after audit failure without overwriting newer state."""
        if new_pointer is None:
            if draft_profile_id is not None:
                await self._delete_draft_safely(draft_profile_id, reason=action_label)
            return PersonalityAuditError(
                f"Failed to record {action_label} audit event; draft creation was rolled back."
            )

        try:
            restored = await self._repository.compare_and_swap_active_pointer(
                expected_active_version=new_pointer.active_version,
                expected_state_version=new_pointer.state_version,
                new_active_version=previous_pointer.active_version,
                activated_by=previous_pointer.activated_by,
                activated_at=previous_pointer.activated_at,
            )
        except Exception as rb_exc:  # noqa: BLE001
            logger.critical(
                "CRITICAL: %s audit write failed AND conditional pointer rollback raised %s "
                "(stuck at active_version=%d state_version=%d; manual verification required).",
                action_label,
                type(rb_exc).__name__,
                new_pointer.active_version,
                new_pointer.state_version,
            )
            return PersonalityAuditError(
                f"Failed to record {action_label} audit event and pointer rollback failed; "
                "active pointer was not confirmed restored."
            )

        if restored is None:
            logger.critical(
                "CRITICAL: %s audit write failed and conditional rollback was SKIPPED because "
                "another worker superseded state_version=%d; newer activation preserved.",
                action_label,
                new_pointer.state_version,
            )
            return PersonalityAuditError(
                f"Failed to record {action_label} audit event; pointer rollback was skipped "
                "to preserve a newer concurrent activation."
            )

        if draft_profile_id is not None:
            await self._delete_draft_safely(
                draft_profile_id, reason=f"{action_label}_after_pointer_restore"
            )
        return PersonalityAuditError(
            f"Failed to record {action_label} audit event; active personality pointer was restored."
        )

    async def create_version(
        self,
        actor: AuthenticatedUser,
        payload: CreatePersonalityVersionRequest,
        *,
        correlation_id: str,
    ) -> PersonalityProfileRecord:
        """Create a new immutable personality version (OWNER only)."""
        if actor.role != Role.OWNER:
            raise AuthorizationError(
                "Only the OWNER may create personality versions."
            )

        async with self._operation_guard.acquire():
            _prev_profile, prev_pointer = await self.ensure_initialized()
            next_version = await self._repository.get_latest_version_number() + 1

            now = utc_now_ms()
            try:
                created = await self._repository.insert_version(
                    version=next_version,
                    name=payload.name,
                    core_traits=payload.core_traits,
                    tone_by_role=payload.tone_by_role.model_dump(),
                    role_instructions=payload.role_instructions.model_dump(),
                    boundaries=payload.boundaries,
                    style_examples=payload.style_examples,
                    created_by=actor.id,
                    created_at=now,
                    pointer=prev_pointer,
                )
            except DuplicatePersonalityVersionError as exc:
                raise PersonalityConcurrencyError(
                    "Personality version conflict occurred; please retry."
                ) from exc

            new_pointer: ActivePersonalityPointer | None = None
            result_record = created

            if payload.activate:
                try:
                    new_pointer = await self._repository.compare_and_swap_active_pointer(
                        expected_active_version=prev_pointer.active_version,
                        expected_state_version=prev_pointer.state_version,
                        new_active_version=created.version,
                        activated_by=actor.id,
                        activated_at=now,
                    )
                except PyMongoError as exc:
                    logger.critical(
                        "CRITICAL: Atomic pointer update failed unexpectedly during create_version "
                        "for version %d (%s); leaving created version intact without assuming pointer state.",
                        created.version,
                        type(exc).__name__,
                    )
                    raise PersonalityStateError(
                        "Unable to confirm atomic active personality update."
                    ) from exc

                if new_pointer is None:
                    await self._delete_draft_safely(
                        created.id, reason="create_version_cas_conflict"
                    )
                    raise PersonalityConcurrencyError(
                        "Concurrent personality change detected; new version was not activated."
                    )

                refetched = await self._repository.get_by_version(
                    created.version, pointer=new_pointer
                )
                result_record = refetched or created.model_copy(
                    update={
                        "is_active": True,
                        "activated_by": new_pointer.activated_by,
                        "activated_at": new_pointer.activated_at,
                    }
                )

            effective_state_version = (
                new_pointer.state_version
                if new_pointer is not None
                else prev_pointer.state_version
            )

            # Never expose raw profile contents in audit metadata.
            try:
                await self._audit_service.record_event(
                    AuditEventCreate(
                        correlation_id=correlation_id,
                        actor_user_id=actor.id,
                        actor_role=actor.role.value,
                        action="PERSONALITY_CREATE",
                        resource_type="personality_profile",
                        resource_id=result_record.id,
                        outcome="SUCCESS",
                        metadata={
                            "event_category": "personality",
                            "version": result_record.version,
                            "activate_on_create": payload.activate,
                            "is_active": result_record.is_active,
                            "previous_active_version": prev_pointer.active_version,
                            "state_version": effective_state_version,
                        },
                    )
                )
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "Failed to record PERSONALITY_CREATE audit event: %s",
                    type(exc).__name__,
                )
                raise await self._rollback_pointer_and_audit_error(
                    previous_pointer=prev_pointer,
                    new_pointer=new_pointer,
                    action_label="PERSONALITY_CREATE",
                    draft_profile_id=created.id,
                ) from exc

            return result_record

    async def activate_version(
        self,
        actor: AuthenticatedUser,
        version: int,
        *,
        correlation_id: str,
    ) -> PersonalityProfileRecord:
        """Activate an existing immutable personality version atomically (OWNER only)."""
        if actor.role != Role.OWNER:
            raise AuthorizationError(
                "Only the OWNER may activate personality versions."
            )

        async with self._operation_guard.acquire():
            _prev_profile, prev_pointer = await self.ensure_initialized()
            target = await self._repository.get_by_version(version, pointer=prev_pointer)
            if target is None:
                raise PersonalityVersionNotFoundError(
                    f"Personality version {version} was not found."
                )

            if prev_pointer.active_version == target.version:
                try:
                    await self._audit_service.record_event(
                        AuditEventCreate(
                            correlation_id=correlation_id,
                            actor_user_id=actor.id,
                            actor_role=actor.role.value,
                            action="PERSONALITY_ACTIVATE",
                            resource_type="personality_profile",
                            resource_id=target.id,
                            outcome="SUCCESS",
                            metadata={
                                "event_category": "personality",
                                "version": target.version,
                                "previous_active_version": prev_pointer.active_version,
                                "state_version": prev_pointer.state_version,
                                "already_active": True,
                            },
                        )
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.error(
                        "Failed to record PERSONALITY_ACTIVATE audit event: %s",
                        type(exc).__name__,
                    )
                    raise PersonalityAuditError(
                        "Failed to record audit event for personality activation."
                    ) from exc
                return target

            now = utc_now_ms()
            try:
                new_pointer = await self._repository.compare_and_swap_active_pointer(
                    expected_active_version=prev_pointer.active_version,
                    expected_state_version=prev_pointer.state_version,
                    new_active_version=target.version,
                    activated_by=actor.id,
                    activated_at=now,
                )
            except PyMongoError as exc:
                logger.critical(
                    "CRITICAL: Atomic pointer CAS failed unexpectedly while activating version %d (%s).",
                    target.version,
                    type(exc).__name__,
                )
                raise PersonalityStateError(
                    "Unable to complete atomic personality activation."
                ) from exc

            if new_pointer is None:
                raise PersonalityConcurrencyError(
                    "Concurrent personality activation detected; please retry."
                )

            activated_record = await self._repository.get_by_version(
                target.version, pointer=new_pointer
            )
            if activated_record is None:
                raise PersonalityStateError(
                    f"Activated version {target.version} could not be reloaded."
                )

            try:
                await self._audit_service.record_event(
                    AuditEventCreate(
                        correlation_id=correlation_id,
                        actor_user_id=actor.id,
                        actor_role=actor.role.value,
                        action="PERSONALITY_ACTIVATE",
                        resource_type="personality_profile",
                        resource_id=activated_record.id,
                        outcome="SUCCESS",
                        metadata={
                            "event_category": "personality",
                            "version": activated_record.version,
                            "previous_active_version": prev_pointer.active_version,
                            "state_version": new_pointer.state_version,
                            "already_active": False,
                        },
                    )
                )
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "Failed to record PERSONALITY_ACTIVATE audit event: %s",
                    type(exc).__name__,
                )
                raise await self._rollback_pointer_and_audit_error(
                    previous_pointer=prev_pointer,
                    new_pointer=new_pointer,
                    action_label="PERSONALITY_ACTIVATE",
                ) from exc

            return activated_record
