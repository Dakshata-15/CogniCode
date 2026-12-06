"""Export all ORM models so Alembic and SQLAlchemy metadata register every table."""

from app.models.benchmark import BenchmarkQuestion, BenchmarkResult
from app.models.chat import Conversation, Message
from app.models.mcp import ContributionSession, GithubActionLog, GithubActionProposal
from app.models.repository import (
    CodeChunk,
    Dependency,
    Embedding,
    IndexedFile,
    Repository,
    RepositoryVersion,
    Symbol,
)
from app.models.sync import RepositorySyncEvent

__all__ = [
    "Repository",
    "RepositoryVersion",
    "IndexedFile",
    "Symbol",
    "Dependency",
    "CodeChunk",
    "Embedding",
    "Conversation",
    "Message",
    "RepositorySyncEvent",
    "ContributionSession",
    "GithubActionProposal",
    "GithubActionLog",
    "BenchmarkQuestion",
    "BenchmarkResult",
]
