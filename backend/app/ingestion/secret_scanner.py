"""Secret file and inline credential exclusion checks prior to persistence."""

from pathlib import Path
import re

_ALLOWED_ENV_TEMPLATES = {
    ".env.example",
    ".env.sample",
    ".env.template",
    ".env.dist",
    "env.example",
}

_SENSITIVE_FILENAMES = {
    ".env",
    ".npmrc",
    ".pypirc",
    ".netrc",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "credentials.json",
    "secrets.json",
    "secrets.yaml",
    "secrets.yml",
    "secrets.toml",
}

_SENSITIVE_EXTENSIONS = {
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".keystore",
    ".kdbx",
}

_INLINE_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"),
    re.compile(r"\bghp_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}\b"),
    re.compile(r"\bsk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{24,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
)


def is_sensitive_filename(relative_path: str) -> bool:
    """Return True if a path looks like a secret, key, or credential file."""
    name = Path(relative_path).name.lower()
    if name in _ALLOWED_ENV_TEMPLATES:
        return False
    if name in _SENSITIVE_FILENAMES or name.startswith(".env."):
        return True
    if Path(name).suffix in _SENSITIVE_EXTENSIONS:
        return True
    if "service-account" in name and name.endswith(".json"):
        return True
    return False


def contains_inline_secret(content: str) -> bool:
    """Return True if file content appears to contain a real private key or API token."""
    return any(pattern.search(content) for pattern in _INLINE_SECRET_PATTERNS)
