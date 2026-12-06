"""Domain enums shared across ORM models and Pydantic schemas."""

from enum import StrEnum


class VersionStatus(StrEnum):
    QUEUED = "QUEUED"
    CLONING = "CLONING"
    DISCOVERING_FILES = "DISCOVERING_FILES"
    PARSING = "PARSING"
    INDEXING = "INDEXING"
    EMBEDDING = "EMBEDDING"
    COMPLETED = "COMPLETED"
    READY = "READY"
    FAILED = "FAILED"


class SymbolType(StrEnum):
    CLASS = "CLASS"
    FUNCTION = "FUNCTION"
    METHOD = "METHOD"
    INTERFACE = "INTERFACE"
    CONTROLLER = "CONTROLLER"
    SERVICE = "SERVICE"
    REPOSITORY = "REPOSITORY"
    ENTITY = "ENTITY"
    ENDPOINT = "ENDPOINT"


class DependencyType(StrEnum):
    IMPORT = "IMPORT"
    CALL = "CALL"
    INJECTS = "INJECTS"
    EXTENDS = "EXTENDS"
    IMPLEMENTS = "IMPLEMENTS"
    HTTP_ROUTE = "HTTP_ROUTE"
    DATA_ACCESS = "DATA_ACCESS"
    TYPE_REFERENCE = "TYPE_REFERENCE"


class DependencyConfidence(StrEnum):
    VERIFIED_STATIC = "VERIFIED_STATIC"
    INFERRED = "INFERRED"


class MessageRole(StrEnum):
    USER = "USER"
    ASSISTANT = "ASSISTANT"


class EvidenceStatus(StrEnum):
    VERIFIED = "VERIFIED"
    PARTIALLY_VERIFIED = "PARTIALLY_VERIFIED"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class SyncTriggerType(StrEnum):
    WEBHOOK = "WEBHOOK"
    MANUAL = "MANUAL"


class SyncStatus(StrEnum):
    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class ProposalActionType(StrEnum):
    CREATE_ISSUE = "CREATE_ISSUE"
    CREATE_DRAFT_PR = "CREATE_DRAFT_PR"
    SUGGEST_PATCH = "SUGGEST_PATCH"


class ProposalStatus(StrEnum):
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXECUTED = "EXECUTED"
    FAILED = "FAILED"


class ActionLogStatus(StrEnum):
    SUCCESS = "SUCCESS"
    ERROR = "ERROR"


class RetrievalMode(StrEnum):
    BM25 = "BM25"
    VECTOR = "VECTOR"
    HYBRID_RRF = "HYBRID_RRF"
    HYBRID_RERANK = "HYBRID_RERANK"
