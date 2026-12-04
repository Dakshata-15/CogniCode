"""Recursive file discovery, .gitignore filtering, binary/secret exclusion, and language detection."""

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path

import pathspec

from app.ingestion.secret_scanner import contains_inline_secret, is_sensitive_filename

IGNORED_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "dist",
    "build",
    "target",
    "out",
    ".next",
    ".nuxt",
    ".gradle",
    ".mvn",
    ".idea",
    ".vscode",
    "coverage",
    "htmlcov",
    ".terraform",
    "vendor",
}

BINARY_OR_MEDIA_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".ico", ".svg",
    ".pdf", ".zip", ".tar", ".gz", ".bz2", ".7z", ".rar", ".jar", ".war", ".class",
    ".pyc", ".pyo", ".pyd", ".so", ".dll", ".dylib", ".exe", ".bin", ".o", ".a",
    ".woff", ".woff2", ".ttf", ".eot", ".otf",
    ".mp3", ".mp4", ".wav", ".avi", ".mov", ".sqlite", ".db",
}

LOCK_OR_GENERATED_FILES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "pipfile.lock",
    "cargo.lock",
    "composer.lock",
}

LANGUAGE_BY_EXTENSION = {
    ".py": "python",
    ".pyw": "python",
    ".java": "java",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".mts": "typescript",
    ".md": "markdown",
    ".json": "json",
    ".yml": "yaml",
    ".yaml": "yaml",
    ".xml": "xml",
    ".toml": "toml",
    ".sql": "sql",
    ".properties": "properties",
    ".html": "html",
    ".css": "css",
    ".sh": "shell",
}

SUPPORTED_AST_LANGUAGES = {"python", "java", "javascript", "typescript"}

IMPORTANT_FILENAMES = {
    "readme.md",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "package.json",
    "pyproject.toml",
    "requirements.txt",
    "dockerfile",
    "docker-compose.yml",
    "docker-compose.yaml",
    "application.yml",
    "application.yaml",
    "application.properties",
    "main.py",
    "app.py",
    "app.tsx",
    "main.tsx",
    "index.ts",
    "index.tsx",
}


@dataclass(frozen=True, slots=True)
class DiscoveredFile:
    """Validated, safe source file ready for parsing and persistence."""

    relative_path: str
    language: str
    sha256: str
    size_bytes: int
    line_count: int
    content: str
    is_important: bool


@dataclass(frozen=True, slots=True)
class DiscoveryResult:
    """Outcome of repository file discovery."""

    files: list[DiscoveredFile]
    excluded_ignored: int
    excluded_binary_or_large: int
    excluded_secrets: int
    languages: dict[str, int]


def _load_gitignore(repo_root: Path) -> pathspec.PathSpec | None:
    gitignore_path = repo_root / ".gitignore"
    if not gitignore_path.is_file() or gitignore_path.is_symlink():
        return None
    try:
        lines = gitignore_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        return pathspec.PathSpec.from_lines("gitwildmatch", lines)
    except OSError:
        return None


def _is_binary_bytes(raw: bytes) -> bool:
    if not raw:
        return False
    return b"\x00" in raw[:8192]


def _detect_language(relative_path: str) -> str:
    p = Path(relative_path)
    ext = p.suffix.lower()
    if ext in LANGUAGE_BY_EXTENSION:
        return LANGUAGE_BY_EXTENSION[ext]
    if p.name.lower() == "dockerfile":
        return "dockerfile"
    return "text"


def _is_important_file(relative_path: str, language: str) -> bool:
    lower_path = relative_path.lower()
    name = Path(lower_path).name
    if name in IMPORTANT_FILENAMES:
        return True
    if language in SUPPORTED_AST_LANGUAGES and (
        "/controller" in lower_path
        or "/service" in lower_path
        or "/repository" in lower_path
        or "/api/" in lower_path
        or "/routes" in lower_path
        or "/models" in lower_path
    ):
        return True
    return False


def discover_repository_files(
    repo_root: Path,
    max_file_size_bytes: int = 524_288,
) -> DiscoveryResult:
    """Walk repo_root safely and collect non-ignored, non-binary, non-secret text/code files."""
    resolved_root = repo_root.resolve()
    gitignore = _load_gitignore(resolved_root)

    files: list[DiscoveredFile] = []
    languages: dict[str, int] = {}
    excluded_ignored = 0
    excluded_binary_or_large = 0
    excluded_secrets = 0

    for current_root, dir_names, file_names in os.walk(resolved_root, followlinks=False):
        current_path = Path(current_root)
        # Prune ignored directories & symlinks in-place
        kept_dirs: list[str] = []
        for dname in sorted(dir_names):
            full_dir = current_path / dname
            if full_dir.is_symlink() or dname in IGNORED_DIRS:
                excluded_ignored += 1
                continue
            rel_dir = full_dir.relative_to(resolved_root).as_posix() + "/"
            if gitignore and gitignore.match_file(rel_dir):
                excluded_ignored += 1
                continue
            kept_dirs.append(dname)
        dir_names[:] = kept_dirs

        for fname in sorted(file_names):
            full_file = current_path / fname
            if full_file.is_symlink():
                excluded_ignored += 1
                continue

            try:
                resolved_file = full_file.resolve()
            except OSError:
                excluded_ignored += 1
                continue

            if not resolved_file.is_relative_to(resolved_root):
                # Path traversal protection
                excluded_ignored += 1
                continue

            rel_path = resolved_file.relative_to(resolved_root).as_posix()
            lower_name = fname.lower()
            ext = resolved_file.suffix.lower()

            if is_sensitive_filename(rel_path):
                excluded_secrets += 1
                continue

            if (
                lower_name in LOCK_OR_GENERATED_FILES
                or lower_name.endswith(".min.js")
                or lower_name.endswith(".min.css")
                or lower_name.endswith(".map")
            ):
                excluded_ignored += 1
                continue

            if gitignore and gitignore.match_file(rel_path):
                excluded_ignored += 1
                continue

            if ext in BINARY_OR_MEDIA_EXTENSIONS:
                excluded_binary_or_large += 1
                continue

            try:
                size_bytes = resolved_file.stat().st_size
            except OSError:
                excluded_binary_or_large += 1
                continue

            if size_bytes == 0 or size_bytes > max_file_size_bytes:
                excluded_binary_or_large += 1
                continue

            try:
                raw = resolved_file.read_bytes()
            except OSError:
                excluded_binary_or_large += 1
                continue

            if _is_binary_bytes(raw):
                excluded_binary_or_large += 1
                continue

            try:
                content = raw.decode("utf-8")
            except UnicodeDecodeError:
                content = raw.decode("utf-8", errors="replace")

            # Normalize CRLF -> LF for consistent line indexing & citation slicing
            content = content.replace("\r\n", "\n").replace("\r", "\n")

            if contains_inline_secret(content):
                excluded_secrets += 1
                continue

            language = _detect_language(rel_path)
            sha256 = hashlib.sha256(content.encode("utf-8")).hexdigest()
            line_count = len(content.splitlines()) or 1

            languages[language] = languages.get(language, 0) + 1
            files.append(
                DiscoveredFile(
                    relative_path=rel_path,
                    language=language,
                    sha256=sha256,
                    size_bytes=size_bytes,
                    line_count=line_count,
                    content=content,
                    is_important=_is_important_file(rel_path, language),
                )
            )

    return DiscoveryResult(
        files=files,
        excluded_ignored=excluded_ignored,
        excluded_binary_or_large=excluded_binary_or_large,
        excluded_secrets=excluded_secrets,
        languages=languages,
    )
