"""Authenticated HTTP endpoints for IQBAL AI chat and conversations."""

import hashlib
from typing import Any

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pymongo.asynchronous.database import AsyncDatabase

from app.core.config import Settings, get_settings
from app.core.database import get_database
from app.core.logging import correlation_id_ctx
from app.modules.audit.service import AuditService
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import AuthenticatedUser
from app.modules.intelligence.guards import (
    ConversationConcurrencyError,
    ConversationTurnGuard,
    InMemoryUserRateLimiter,
    RateLimitExceededError,
)
from app.modules.intelligence.models import (
    ChatRequest,
    ChatResponse,
    ConversationListResponse,
    ConversationSummaryResponse,
    MessageListResponse,
    MessageResponse,
)
from app.modules.intelligence.repository import (
    ConversationRepository,
    MessageRepository,
)
from app.modules.intelligence.service import (
    ChatProviderTimeoutError,
    ChatProviderUnavailableError,
    ConversationNotFoundError,
    IntelligenceService,
    InvalidChatRequestError,
)
from app.modules.knowledge.repository import KnowledgeRepository
from app.modules.knowledge.retrieval import RAGRetrievalService
from app.modules.knowledge.router import (
    get_embedding_provider,
    get_knowledge_repository,
    get_vector_store,
)
from app.modules.permissions.service import AuthorizationError
from app.modules.personality.router import get_personality_service
from app.modules.personality.service import PersonalityService
from app.providers.embedding import EmbeddingProvider
from app.providers.gemini_llm import GeminiLLMProvider
from app.providers.llm import LLMProvider
from app.providers.vector_store import VectorStoreProvider

chat_router = APIRouter(prefix="/chat", tags=["chat"])
conversations_router = APIRouter(prefix="/conversations", tags=["conversations"])


def get_llm_provider(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> LLMProvider:
    """FastAPI dependency providing an app-scoped LLMProvider adapter."""
    api_key_digest = hashlib.sha256(settings.GEMINI_API_KEY.encode("utf-8")).hexdigest()
    cache_key = (
        settings.LLM_MODEL,
        settings.LLM_TIMEOUT_SECONDS,
        api_key_digest,
    )
    cached_key = getattr(request.app.state, "llm_provider_key", None)
    cached_provider = getattr(request.app.state, "llm_provider", None)
    if cached_provider is not None and cached_key == cache_key:
        return cached_provider
    provider = GeminiLLMProvider.from_settings(settings)
    request.app.state.llm_provider = provider
    request.app.state.llm_provider_key = cache_key
    return provider


def get_conversation_repository(
    db: AsyncDatabase[dict[str, Any]] = Depends(get_database),
) -> ConversationRepository:
    """FastAPI dependency returning ConversationRepository."""
    return ConversationRepository(db)


def get_message_repository(
    db: AsyncDatabase[dict[str, Any]] = Depends(get_database),
) -> MessageRepository:
    """FastAPI dependency returning MessageRepository."""
    return MessageRepository(db)


def get_audit_service(
    db: AsyncDatabase[dict[str, Any]] = Depends(get_database),
) -> AuditService:
    """FastAPI dependency returning append-only AuditService."""
    return AuditService(db)


def get_chat_rate_limiter(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> InMemoryUserRateLimiter:
    """Return app-scoped local per-user rate limiter."""
    limiter = getattr(request.app.state, "chat_rate_limiter", None)
    if limiter is None:
        limiter = InMemoryUserRateLimiter(
            max_requests=settings.CHAT_RATE_LIMIT_REQUESTS,
            window_seconds=settings.CHAT_RATE_LIMIT_WINDOW_SECONDS,
        )
        request.app.state.chat_rate_limiter = limiter
    return limiter


def get_conversation_turn_guard(request: Request) -> ConversationTurnGuard:
    """Return app-scoped concurrent conversation turn guard."""
    guard = getattr(request.app.state, "conversation_turn_guard", None)
    if guard is None:
        guard = ConversationTurnGuard()
        request.app.state.conversation_turn_guard = guard
    return guard


def get_rag_retrieval_service(
    knowledge_repo: KnowledgeRepository = Depends(get_knowledge_repository),
    embedding_provider: EmbeddingProvider = Depends(get_embedding_provider),
    vector_store: VectorStoreProvider = Depends(get_vector_store),
    settings: Settings = Depends(get_settings),
) -> RAGRetrievalService:
    """FastAPI dependency constructing scope-safe RAGRetrievalService."""
    return RAGRetrievalService(
        knowledge_repo=knowledge_repo,
        embedding_provider=embedding_provider,
        vector_store=vector_store,
        top_k=settings.RAG_TOP_K,
        min_score=settings.RAG_MIN_SIMILARITY_SCORE,
    )


def get_intelligence_service(
    conversation_repo: ConversationRepository = Depends(get_conversation_repository),
    message_repo: MessageRepository = Depends(get_message_repository),
    llm_provider: LLMProvider = Depends(get_llm_provider),
    audit_service: AuditService = Depends(get_audit_service),
    rate_limiter: InMemoryUserRateLimiter = Depends(get_chat_rate_limiter),
    turn_guard: ConversationTurnGuard = Depends(get_conversation_turn_guard),
    personality_service: PersonalityService = Depends(get_personality_service),
    rag_retrieval_service: RAGRetrievalService = Depends(get_rag_retrieval_service),
    knowledge_repo: KnowledgeRepository = Depends(get_knowledge_repository),
    settings: Settings = Depends(get_settings),
) -> IntelligenceService:
    """FastAPI dependency constructing IntelligenceService."""
    return IntelligenceService(
        conversation_repo=conversation_repo,
        message_repo=message_repo,
        llm_provider=llm_provider,
        audit_service=audit_service,
        rate_limiter=rate_limiter,
        turn_guard=turn_guard,
        personality_service=personality_service,
        rag_retrieval_service=rag_retrieval_service,
        knowledge_repo=knowledge_repo,
        max_history_messages=settings.LLM_MAX_HISTORY_MESSAGES,
    )


@chat_router.post("", response_model=ChatResponse)
async def send_chat_message(
    payload: ChatRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
    service: IntelligenceService = Depends(get_intelligence_service),
) -> ChatResponse:
    """Send an authenticated text chat message and persist the Gemini response."""
    correlation_id = correlation_id_ctx.get("-")
    try:
        conversation, user_msg, assistant_msg, model_name = await service.send_message(
            current_user,
            payload,
            correlation_id=correlation_id,
        )
    except AuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except ConversationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except InvalidChatRequestError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except ConversationConcurrencyError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except RateLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except ChatProviderTimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)
        ) from exc
    except ChatProviderUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc

    return ChatResponse(
        conversation=ConversationSummaryResponse.from_record(
            conversation, viewer=current_user
        ),
        user_message=MessageResponse.from_record(user_msg),
        assistant_message=MessageResponse.from_record(assistant_msg),
        model=model_name,
    )


@conversations_router.get("", response_model=ConversationListResponse)
async def list_conversations(
    limit: int = Query(default=50, ge=1, le=200),
    skip: int = Query(default=0, ge=0, le=10000),
    current_user: AuthenticatedUser = Depends(get_current_user),
    service: IntelligenceService = Depends(get_intelligence_service),
) -> ConversationListResponse:
    """List conversations owned by or explicitly shared with the current user."""
    records, total = await service.list_conversations(
        current_user, skip=skip, limit=limit
    )
    return ConversationListResponse(
        items=[
            ConversationSummaryResponse.from_record(r, viewer=current_user)
            for r in records
        ],
        total=total,
        limit=limit,
        skip=skip,
    )


@conversations_router.get(
    "/{conversation_id}/messages",
    response_model=MessageListResponse,
)
async def list_conversation_messages(
    conversation_id: str,
    limit: int = Query(default=100, ge=1, le=200),
    skip: int = Query(default=0, ge=0, le=10000),
    current_user: AuthenticatedUser = Depends(get_current_user),
    service: IntelligenceService = Depends(get_intelligence_service),
) -> MessageListResponse:
    """Return authorized chronological messages for a single conversation."""
    cleaned_id = conversation_id.strip()
    if not ObjectId.is_valid(cleaned_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="conversation_id must be a valid 24-character hex identifier.",
        )

    correlation_id = correlation_id_ctx.get("-")
    try:
        conversation, messages, total = await service.list_conversation_messages(
            current_user,
            cleaned_id,
            skip=skip,
            limit=limit,
            correlation_id=correlation_id,
        )
    except AuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except ConversationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc

    return MessageListResponse(
        conversation=ConversationSummaryResponse.from_record(
            conversation, viewer=current_user
        ),
        items=[MessageResponse.from_record(m) for m in messages],
        total=total,
        limit=limit,
        skip=skip,
    )
