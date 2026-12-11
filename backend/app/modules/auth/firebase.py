"""Firebase Admin SDK initialization and ID-token verification."""

import logging
import os

import firebase_admin
from firebase_admin import auth as firebase_auth
from firebase_admin import exceptions as firebase_exceptions

from app.core.config import Settings
from app.modules.auth.models import FirebaseUserSummary, VerifiedFirebaseToken

logger = logging.getLogger(__name__)


class AuthenticationError(Exception):
    """Raised when a Firebase ID token is missing, invalid, expired, or revoked."""


class FirebaseAccountNotFoundError(Exception):
    """Raised when a Firebase Auth user does not exist for a given UID."""


class FirebaseAuthVerifier:
    """Wraps Firebase Admin SDK initialization and token verification."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._app = self._ensure_app_initialized(settings)

    @staticmethod
    def _ensure_app_initialized(settings: Settings) -> firebase_admin.App:
        """Initialize a named Firebase App cleanly for dev emulator or prod."""
        app_name = f"iqbal-ai-{settings.APP_ENV}-{settings.FIREBASE_PROJECT_ID}"
        try:
            return firebase_admin.get_app(app_name)
        except ValueError:
            pass

        # In development/staging with emulator, propagate emulator host if configured.
        emulator_host = settings.FIREBASE_AUTH_EMULATOR_HOST.strip()
        if emulator_host and settings.APP_ENV != "production":
            os.environ["FIREBASE_AUTH_EMULATOR_HOST"] = emulator_host

        options = {"projectId": settings.FIREBASE_PROJECT_ID}
        return firebase_admin.initialize_app(options=options, name=app_name)

    @property
    def check_revoked(self) -> bool:
        """Enforce token revocation checks in production (emulator lacks endpoint)."""
        if self._settings.APP_ENV == "production":
            return True
        return not bool(self._settings.FIREBASE_AUTH_EMULATOR_HOST.strip())

    def verify_id_token(self, id_token: str) -> VerifiedFirebaseToken:
        """Verify a Firebase ID token and return sanitized identity claims.

        Ignores any custom role/scope claims on the token; authorization is
        resolved exclusively from MongoDB `users`.
        """
        token = id_token.strip()
        if not token:
            raise AuthenticationError("Missing authentication token.")

        try:
            decoded = firebase_auth.verify_id_token(
                token,
                app=self._app,
                check_revoked=self.check_revoked,
            )
        except firebase_auth.RevokedIdTokenError as exc:
            logger.warning("Rejected revoked Firebase ID token.")
            raise AuthenticationError("Authentication token has been revoked.") from exc
        except firebase_auth.ExpiredIdTokenError as exc:
            logger.warning("Rejected expired Firebase ID token.")
            raise AuthenticationError("Authentication token has expired.") from exc
        except (
            firebase_auth.InvalidIdTokenError,
            firebase_auth.CertificateFetchError,
            firebase_exceptions.FirebaseError,
            ValueError,
        ) as exc:
            logger.warning("Rejected invalid Firebase ID token: %s", type(exc).__name__)
            raise AuthenticationError("Invalid authentication token.") from exc

        uid = str(decoded.get("uid") or decoded.get("sub") or "").strip()
        if not uid:
            raise AuthenticationError("Token missing subject identifier.")

        return VerifiedFirebaseToken(
            uid=uid,
            email=decoded.get("email"),
            email_verified=bool(decoded.get("email_verified", False)),
            display_name=decoded.get("name"),
        )

    def get_user_by_uid(self, uid: str) -> FirebaseUserSummary:
        """Fetch an existing Firebase Auth account by UID (used for OWNER bootstrap)."""
        clean_uid = uid.strip()
        if not clean_uid:
            raise FirebaseAccountNotFoundError("Firebase UID must not be empty.")
        try:
            record = firebase_auth.get_user(clean_uid, app=self._app)
        except firebase_auth.UserNotFoundError as exc:
            raise FirebaseAccountNotFoundError(
                "Configured Firebase user was not found."
            ) from exc
        except firebase_exceptions.FirebaseError as exc:
            logger.error("Firebase user lookup failed: %s", type(exc).__name__)
            raise RuntimeError("Unable to verify Firebase user account.") from exc

        email = (record.email or "").strip()
        if not email:
            raise ValueError("Firebase account must have a non-empty email address.")

        return FirebaseUserSummary(
            uid=record.uid,
            email=email,
            display_name=(record.display_name or email.split("@")[0]).strip(),
            disabled=bool(record.disabled),
        )
