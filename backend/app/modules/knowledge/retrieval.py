"""Scope-safe, verification-aware RAG retrieval service for IQBAL AI chat."""

import logging

from pydantic import BaseModel, ConfigDict, Field

from app.modules.auth.models import AuthenticatedUser
from app.modules.intelligence.models import CitationRecord, EpistemicTier
from app.modules.knowledge.models import DocumentRecord, IngestionStatus
from app.modules.knowledge.repository import KnowledgeRepository
from app.modules.permissions.models import SCOPE_RANK, VisibilityScope
from app.modules.permissions.service import (
    can_access_scope,
    get_effective_scopes,
    is_scope_no_more_restrictive,
)
from app.providers.embedding import (
    EmbeddingConfigurationError,
    EmbeddingProvider,
    EmbeddingProviderError,
    EmbeddingTaskType,
    EmbeddingTimeoutError,
)
from app.providers.vector_store import (
    VectorSearchQuery,
    VectorStoreError,
    VectorStoreProvider,
    VerificationStatus,
)

logger = logging.getLogger(__name__)


class RetrievedKnowledgeChunk(BaseModel):
    """Authorized, verified RAG chunk selected for prompt injection and citation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    chunk_id: str
    document_id: str
    chunk_index: int = Field(ge=0)
    content: str = Field(min_length=1)
    score: float
    document_title: str
    source_origin: str
    visibility_scope: VisibilityScope
    epistemic_tier: EpistemicTier
    verification_status: VerificationStatus
    embedding_model: str
    embedding_model_version: str

    def to_citation_record(self) -> CitationRecord:
        """Convert this retrieved chunk into a persistent message citation record."""
        return CitationRecord(
            document_id=self.document_id,
            chunk_id=self.chunk_id,
            title=self.document_title,
            visibility_scope=self.visibility_scope,
            chunk_index=self.chunk_index,
            epistemic_tier=self.epistemic_tier,
            verification_status=self.verification_status,
            source_origin=self.source_origin,
            score=round(float(self.score), 4),
        )


class RAGRetrievalResult(BaseModel):
    """Outcome of a scope-safe RAG retrieval attempt for a single chat turn."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    chunks: tuple[RetrievedKnowledgeChunk, ...] = ()
    eligible_document_count: int = Field(default=0, ge=0)
    candidates_scanned: int = Field(default=0, ge=0)
    truncated: bool = False
    retrieval_degraded: bool = False
    degraded_reason: str | None = None


def _resolve_effective_chunk_epistemic_tier(
    parent_doc: DocumentRecord,
) -> EpistemicTier:
    """Ensure UNVERIFIED documents can never be treated as verified personal facts."""
    if parent_doc.verification_status == VerificationStatus.UNVERIFIED:
        return EpistemicTier.AI_INFERENCE
    if parent_doc.epistemic_tier in {
        EpistemicTier.VERIFIED_FACT,
        EpistemicTier.EXPLICIT_OPINION,
        EpistemicTier.AI_INFERENCE,
    }:
        return parent_doc.epistemic_tier
    return EpistemicTier.AI_INFERENCE


class RAGRetrievalService:
    """Retrieves scope-authorized, INDEXED, metadata-verified knowledge chunks."""

    def __init__(
        self,
        *,
        knowledge_repo: KnowledgeRepository,
        embedding_provider: EmbeddingProvider,
        vector_store: VectorStoreProvider,
        top_k: int = 5,
        min_score: float = 0.25,
    ) -> None:
        self._knowledge_repo = knowledge_repo
        self._embedding_provider = embedding_provider
        self._vector_store = vector_store
        self._top_k = max(1, min(int(top_k), 50))
        self._min_score = float(min_score)

    async def retrieve_for_chat(
        self,
        current_user: AuthenticatedUser | None,
        *,
        query: str,
        conversation_scope: VisibilityScope,
        top_k: int | None = None,
        min_score: float | None = None,
    ) -> RAGRetrievalResult:
        """Retrieve relevant knowledge chunks strictly within caller & conversation scopes.

        Security invariants enforced deterministically outside any LLM:
        1. Scopes derive strictly from server-resolved `current_user.role`.
        2. Chunks must satisfy both user role scope access and
           `SCOPE_RANK[chunk_scope] <= SCOPE_RANK[conversation_scope]`.
        3. Parent document must be `INDEXED`, `metadata_sync_verified=True`, and
           `requires_reindex=False`.
        4. `hit.visibility_scope` must match `parent.visibility_scope` (fail closed on drift).
        5. `UNVERIFIED` documents always resolve as `AI_INFERENCE`.
        """
        if current_user is None:
            return RAGRetrievalResult()

        user_scopes = get_effective_scopes(current_user)
        if not can_access_scope(current_user, conversation_scope):
            return RAGRetrievalResult()

        eligible_scopes = frozenset(
            scope
            for scope in user_scopes
            if SCOPE_RANK[scope] <= SCOPE_RANK[conversation_scope]
        )
        if not eligible_scopes:
            return RAGRetrievalResult()

        eligible_docs = await self._knowledge_repo.find_eligible_documents_for_retrieval(
            eligible_scopes
        )
        if not eligible_docs:
            return RAGRetrievalResult(eligible_document_count=0)

        cleaned_query = query.strip()
        if not cleaned_query:
            return RAGRetrievalResult(eligible_document_count=len(eligible_docs))

        k = max(1, min(int(top_k if top_k is not None else self._top_k), 50))
        threshold = float(min_score if min_score is not None else self._min_score)

        try:
            query_embedding = await self._embedding_provider.embed_text(
                cleaned_query,
                task_type=EmbeddingTaskType.RETRIEVAL_QUERY,
            )
        except EmbeddingTimeoutError:
            logger.warning("RAG query embedding timed out; continuing without RAG context.")
            return RAGRetrievalResult(
                eligible_document_count=len(eligible_docs),
                retrieval_degraded=True,
                degraded_reason="embedding_timeout",
            )
        except EmbeddingConfigurationError:
            logger.warning(
                "RAG embedding provider is unconfigured; continuing without RAG context."
            )
            return RAGRetrievalResult(
                eligible_document_count=len(eligible_docs),
                retrieval_degraded=True,
                degraded_reason="embedding_not_configured",
            )
        except (EmbeddingProviderError, ValueError) as exc:
            logger.warning(
                "RAG query embedding failed (%s); continuing without RAG context.",
                type(exc).__name__,
            )
            return RAGRetrievalResult(
                eligible_document_count=len(eligible_docs),
                retrieval_degraded=True,
                degraded_reason="embedding_error",
            )

        # Over-fetch moderately so post-filtering out ineligible/orphan chunks still yields top-k.
        candidate_k = min(50, max(k, k * 3))
        try:
            search_response = await self._vector_store.search(
                VectorSearchQuery(
                    query_vector=query_embedding.vector,
                    allowed_scopes=eligible_scopes,
                    embedding_model=query_embedding.model,
                    embedding_model_version=query_embedding.model_version,
                    embedding_dimensions=query_embedding.dimensions,
                    top_k=candidate_k,
                    min_score=threshold,
                )
            )
        except VectorStoreError as exc:
            logger.warning(
                "RAG vector store search failed (%s); continuing without RAG context.",
                type(exc).__name__,
            )
            return RAGRetrievalResult(
                eligible_document_count=len(eligible_docs),
                retrieval_degraded=True,
                degraded_reason="vector_store_error",
            )

        verified_chunks: list[RetrievedKnowledgeChunk] = []
        seen_keys: set[tuple[str, int]] = set()
        for hit in search_response.hits:
            parent = eligible_docs.get(hit.document_id)
            if parent is None:
                continue
            if (
                parent.ingestion_status != IngestionStatus.INDEXED
                or not parent.metadata_sync_verified
                or parent.requires_reindex
            ):
                continue
            if not can_access_scope(current_user, parent.visibility_scope):
                continue
            if not is_scope_no_more_restrictive(
                parent.visibility_scope, conversation_scope
            ):
                continue
            if not can_access_scope(current_user, hit.visibility_scope):
                continue
            if not is_scope_no_more_restrictive(
                hit.visibility_scope, conversation_scope
            ):
                continue
            if hit.visibility_scope != parent.visibility_scope:
                continue

            dedup_key = (parent.id, hit.chunk_index)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            content = hit.content.strip()
            if not content:
                continue

            verified_chunks.append(
                RetrievedKnowledgeChunk(
                    chunk_id=hit.chunk_id,
                    document_id=parent.id,
                    chunk_index=hit.chunk_index,
                    content=content,
                    score=float(hit.score),
                    document_title=parent.title,
                    source_origin=parent.source_origin,
                    visibility_scope=parent.visibility_scope,
                    epistemic_tier=_resolve_effective_chunk_epistemic_tier(parent),
                    verification_status=parent.verification_status,
                    embedding_model=hit.embedding_model,
                    embedding_model_version=hit.embedding_model_version,
                )
            )

        verified_chunks.sort(
            key=lambda item: (-item.score, item.document_id, item.chunk_index)
        )
        return RAGRetrievalResult(
            chunks=tuple(verified_chunks[:k]),
            eligible_document_count=len(eligible_docs),
            candidates_scanned=search_response.candidates_scanned,
            truncated=search_response.truncated,
            retrieval_degraded=False,
            degraded_reason=None,
        )
