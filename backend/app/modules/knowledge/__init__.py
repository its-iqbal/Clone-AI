"""Personal knowledge ingestion, chunking, repository, and OWNER Document API."""

from app.modules.knowledge.router import knowledge_router
from app.modules.knowledge.service import KnowledgeService

__all__ = ["KnowledgeService", "knowledge_router"]
