"""Local-first Personal Knowledge Base and grounded retrieval."""

from .chunking import DeterministicChunker
from .config import KnowledgeConfig, load_knowledge_config
from .embeddings import (
    DeterministicLocalEmbeddingProvider,
    EmbeddingCompatibilityError,
    EmbeddingProvider,
)
from .ingestion import IngestionResult, KnowledgeIngestionError, KnowledgeIngestor
from .migrations import PERSONAL_KNOWLEDGE_CORE_MIGRATION
from .models import (
    Citation,
    DocumentStatus,
    DocumentType,
    InterviewStory,
    KnowledgeAnswer,
    KnowledgeChunk,
    KnowledgeDocument,
    RetrievalResult,
    Sensitivity,
    SourceType,
)
from .repository import KnowledgeRepository
from .retrieval import DeterministicEvidenceAnswerGenerator, KnowledgeRetriever
from .service import KnowledgeApplicationService, KnowledgeNotFoundError

__all__ = [
    "Citation",
    "DeterministicEvidenceAnswerGenerator",
    "DeterministicLocalEmbeddingProvider",
    "DeterministicChunker",
    "DocumentStatus",
    "DocumentType",
    "EmbeddingCompatibilityError",
    "EmbeddingProvider",
    "IngestionResult",
    "InterviewStory",
    "KnowledgeAnswer",
    "KnowledgeApplicationService",
    "KnowledgeChunk",
    "KnowledgeConfig",
    "KnowledgeDocument",
    "KnowledgeIngestionError",
    "KnowledgeIngestor",
    "KnowledgeNotFoundError",
    "KnowledgeRepository",
    "KnowledgeRetriever",
    "PERSONAL_KNOWLEDGE_CORE_MIGRATION",
    "RetrievalResult",
    "Sensitivity",
    "SourceType",
    "load_knowledge_config",
]
