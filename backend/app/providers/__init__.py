"""Replaceable external service adapters and Protocol interfaces."""

from app.providers.embedding import (
    EmbeddingConfigurationError,
    EmbeddingProvider,
    EmbeddingProviderError,
    EmbeddingResult,
    EmbeddingTaskType,
    EmbeddingTimeoutError,
    EmbeddingUpstreamError,
)
from app.providers.gemini_embedding import GeminiEmbeddingProvider
from app.providers.gemini_llm import GeminiLLMProvider
from app.providers.llm import (
    LLMConfigurationError,
    LLMMessage,
    LLMProvider,
    LLMProviderError,
    LLMRequest,
    LLMResponse,
    LLMTimeoutError,
    LLMUpstreamError,
)
from app.providers.mongo_numpy_vector_store import MongoNumpyVectorStore
from app.providers.vector_store import (
    MetadataUpdateResult,
    VectorChunkRecord,
    VectorDimensionMismatchError,
    VectorMetadataSyncError,
    VectorSearchHit,
    VectorSearchQuery,
    VectorSearchResponse,
    VectorStoreError,
    VectorStoreProvider,
    VectorValidationError,
    VerificationStatus,
)

__all__ = [
    "EmbeddingConfigurationError",
    "EmbeddingProvider",
    "EmbeddingProviderError",
    "EmbeddingResult",
    "EmbeddingTaskType",
    "EmbeddingTimeoutError",
    "EmbeddingUpstreamError",
    "GeminiEmbeddingProvider",
    "GeminiLLMProvider",
    "LLMConfigurationError",
    "LLMMessage",
    "LLMProvider",
    "LLMProviderError",
    "LLMRequest",
    "LLMResponse",
    "LLMTimeoutError",
    "LLMUpstreamError",
    "MongoNumpyVectorStore",
    "MetadataUpdateResult",
    "VectorChunkRecord",
    "VectorDimensionMismatchError",
    "VectorMetadataSyncError",
    "VectorSearchHit",
    "VectorSearchQuery",
    "VectorSearchResponse",
    "VectorStoreError",
    "VectorStoreProvider",
    "VectorValidationError",
    "VerificationStatus",
]
