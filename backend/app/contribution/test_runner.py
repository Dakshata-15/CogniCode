"""Controlled, repository-aware, allowlist-restricted sandbox test runner for Phase 7."""

import asyncio
import ctypes
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any
import xml.etree.ElementTree as ET

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.contribution import get_active_version_for_repo
from app.ingestion.git_cloner import temporary_git_clone
from app.mcp.github_mcp_server import validate_safe_repo_path
from app.models.repository import IndexedFile, Repository

_TOKEN_REDACT_RE = re.compile(
    r"(AIza[0-9A-Za-z_-]{10,}|sk-[0-9A-Za-z_-]{10,}|ghp_[0-9A-Za-z]+|github_pat_[0-9A-Za-z_]+|Bearer\s+\S+)",
    re.IGNORECASE,
)


class DisallowedTestCommandError(ValueError):
    """Raised when a requested test runner or path violates execution allowlist rules."""


class IncompatibleTestProfileError(ValueError):
    """Raised when the selected test profile does not match the repository's build system."""


ALLOWED_TEST_PROFILES: dict[str, dict[str, Any]] = {
    "maven_test": {
        "label": "Maven Test (Java)",
        "system": "maven",
        "supports_paths": False,
    },
    "gradle_test": {
        "label": "Gradle Test (Java/Kotlin)",
        "system": "gradle",
        "supports_paths": False,
    },
    "pytest": {
        "label": "Pytest (Python)",
        "system": "python",
        "supports_paths": True,
    },
    "npm_test": {
        "label": "NPM Test (JavaScript/TypeScript)",
        "system": "npm",
        "supports_paths": False,
    },
}


@dataclass(frozen=True, slots=True)
class RepoBuildDetection:
    """Detected build/test ecosystems and wrapper files for a repository."""

    detected_project_type: str
    detected_systems: list[str] = field(default_factory=list)
    recommended_profile: str = "pytest"
    has_pom_xml: bool = False
    has_mvnw: bool = False
    has_mvnw_cmd: bool = False
    has_gradle_build: bool = False
    has_gradlew: bool = False
    has_gradlew_bat: bool = False
    has_package_json: bool = False
    has_npm_test_script: bool = False
    has_python_project: bool = False


_SENSITIVE_ENV_VARS = frozenset(
    {
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "GITHUB_TOKEN",
        "GITHUB_WEBHOOK_SECRET",
        "DATABASE_URL",
        "DATABASE_SYNC_URL",
        "POSTGRES_PASSWORD",
    }
)


def _normalize_terminal_output(text: str) -> str:
    """Normalize CRLF and collapse carriage-return progress overwrites without dropping errors."""
    normalized = (text or "").replace("\r\n", "\n")
    if "\r" not in normalized:
        return normalized
    lines: list[str] = []
    for raw_line in normalized.split("\n"):
        if "\r" in raw_line:
            parts = [p for p in raw_line.split("\r") if p]
            lines.append(parts[-1] if parts else "")
        else:
            lines.append(raw_line)
    return "\n".join(lines)


def _sanitize_output(text: str, settings: Settings, max_chars: int = 12000) -> str:
    """Redact secrets and bound output while preserving both head diagnostics and tail failures."""
    cleaned = _normalize_terminal_output(text or "")
    for secret in (
        settings.github_token,
        settings.openai_api_key,
        settings.gemini_api_key,
        settings.github_webhook_secret,
    ):
        if secret and secret.strip():
            cleaned = cleaned.replace(secret.strip(), "[REDACTED]")
    cleaned = _TOKEN_REDACT_RE.sub("[REDACTED]", cleaned)
    if len(cleaned) <= max_chars:
        return cleaned
    head_len = max(1000, max_chars // 3)
    tail_len = max(2000, max_chars - head_len)
    omitted = len(cleaned) - head_len - tail_len
    return f"{cleaned[:head_len]}\n... [truncated {omitted} chars] ...\n{cleaned[-tail_len:]}"


def _to_windows_short_path(path: Path) -> Path:
    """Resolve an ASCII 8.3 short path on Windows when available; return original path otherwise."""
    if sys.platform != "win32":
        return path
    raw = str(path)
    if raw.isascii() and "?" not in raw:
        return path
    try:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        buf_len = max(1024, len(raw) + 256)
        buf = ctypes.create_unicode_buffer(buf_len)
        res = kernel32.GetShortPathNameW(raw, buf, buf_len)
        if res and res < buf_len and buf.value:
            candidate = Path(buf.value)
            if str(candidate).isascii() and "?" not in buf.value and candidate.exists():
                return candidate
    except Exception:
        pass
    return path


def resolve_sandbox_storage_root(configured_root: Path) -> Path:
    """Choose a disposable sandbox root that avoids non-ASCII Windows cmd.exe path corruption."""
    resolved_cfg = configured_root.resolve()
    if sys.platform != "win32" or str(resolved_cfg).isascii():
        return configured_root

    # Windows cmd.exe batch wrappers (mvnw.cmd / gradlew.bat) corrupt non-ASCII %CD% into '???',
    # causing MavenCli.initialize() to throw InvalidPathException before SLF4J initializes.
    temp_root = Path(tempfile.gettempdir()).resolve() / "cognicode_sandboxes"
    if str(temp_root).isascii():
        return temp_root

    temp_short = _to_windows_short_path(Path(tempfile.gettempdir()).resolve()) / "cognicode_sandboxes"
    if str(temp_short).isascii():
        return temp_short

    resolved_cfg.mkdir(parents=True, exist_ok=True)
    short_cfg = _to_windows_short_path(resolved_cfg)
    if str(short_cfg).isascii():
        return short_cfg

    drive_root = Path(os.environ.get("SystemDrive", "C:") + "\\") / "cognicode_sandboxes"
    try:
        drive_root.mkdir(parents=True, exist_ok=True)
        return drive_root
    except OSError:
        return configured_root


def _build_sandbox_env(working_dir: Path, profile_key: str) -> dict[str, str]:
    """Build a secret-stripped subprocess environment tailored for the sandbox runner."""
    env = {k: v for k, v in os.environ.items() if k.upper() not in _SENSITIVE_ENV_VARS}
    env.setdefault("CI", "true")
    if profile_key == "maven_test":
        env["MAVEN_BATCH_ECHO"] = "off"
        if str(working_dir).isascii():
            env["MAVEN_BASEDIR"] = str(working_dir)
    return env


def _validate_profile_key(runner_profile: str) -> str:
    key = (runner_profile or "").strip().lower()
    if key not in ALLOWED_TEST_PROFILES:
        raise DisallowedTestCommandError(
            f"Test runner '{runner_profile}' is not permitted. Allowed profiles: {', '.join(sorted(ALLOWED_TEST_PROFILES))}."
        )
    return key


def _detect_from_file_set(
    paths: set[str],
    package_json_text: str | None = None,
) -> RepoBuildDetection:
    lower_paths = {p.lower() for p in paths}
    has_pom = "pom.xml" in lower_paths
    has_mvnw = "mvnw" in lower_paths
    has_mvnw_cmd = "mvnw.cmd" in lower_paths
    has_gradle = "build.gradle" in lower_paths or "build.gradle.kts" in lower_paths
    has_gradlew = "gradlew" in lower_paths
    has_gradlew_bat = "gradlew.bat" in lower_paths
    has_pkg_json = "package.json" in lower_paths

    has_npm_script = False
    if has_pkg_json:
        if package_json_text is None:
            has_npm_script = True
        else:
            try:
                parsed_pkg = json.loads(package_json_text)
                scripts = parsed_pkg.get("scripts") if isinstance(parsed_pkg, dict) else None
                has_npm_script = isinstance(scripts, dict) and bool(str(scripts.get("test") or "").strip())
            except json.JSONDecodeError:
                has_npm_script = False

    python_markers = {"pytest.ini", "pyproject.toml", "setup.cfg", "setup.py", "requirements.txt", "conftest.py"}
    has_python = bool(lower_paths & python_markers) or any(p.endswith(".py") for p in lower_paths)

    systems: list[str] = []
    if has_pom:
        systems.append("maven")
    if has_gradle:
        systems.append("gradle")
    if has_python:
        systems.append("python")
    if has_pkg_json:
        systems.append("npm")

    if has_pom:
        project_type = "Java (Maven)"
        recommended = "maven_test"
    elif has_gradle:
        project_type = "Java / Kotlin (Gradle)"
        recommended = "gradle_test"
    elif has_python:
        project_type = "Python (Pytest)"
        recommended = "pytest"
    elif has_pkg_json:
        project_type = "JavaScript / TypeScript (NPM)"
        recommended = "npm_test"
    else:
        project_type = "Unknown / Unrecognized build system"
        recommended = "pytest"

    return RepoBuildDetection(
        detected_project_type=project_type,
        detected_systems=systems,
        recommended_profile=recommended,
        has_pom_xml=has_pom,
        has_mvnw=has_mvnw,
        has_mvnw_cmd=has_mvnw_cmd,
        has_gradle_build=has_gradle,
        has_gradlew=has_gradlew,
        has_gradlew_bat=has_gradlew_bat,
        has_package_json=has_pkg_json,
        has_npm_test_script=has_npm_script,
        has_python_project=has_python,
    )


def detect_sandbox_build_info(working_dir: Path) -> RepoBuildDetection:
    """Inspect files inside the disposable sandbox directory to detect build tools and wrappers."""
    top_names = {p.name for p in working_dir.iterdir() if p.is_file()}
    all_py = any(
        p.suffix.lower() == ".py" and ".git" not in p.parts
        for p in working_dir.rglob("*.py")
    )
    if all_py:
        top_names.add("detected.py")

    pkg_text: str | None = None
    pkg_file = working_dir / "package.json"
    if pkg_file.is_file():
        try:
            pkg_text = pkg_file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            pkg_text = ""

    return _detect_from_file_set(top_names, package_json_text=pkg_text)


async def detect_snapshot_build_info(repo: Repository, db: AsyncSession) -> RepoBuildDetection:
    """Detect build system and wrapper presence from PostgreSQL indexed_files without cloning."""
    version = await get_active_version_for_repo(repo, db)
    rows = list(
        (
            await db.execute(
                select(IndexedFile.file_path, IndexedFile.content).where(
                    IndexedFile.version_id == version.id
                )
            )
        ).all()
    )
    paths = {str(p) for p, _ in rows}
    pkg_text = next((str(c) for p, c in rows if p.lower() == "package.json"), None)
    return _detect_from_file_set(paths, package_json_text=pkg_text)


def check_profile_compatibility(
    runner_profile: str,
    detection: RepoBuildDetection,
) -> tuple[bool, str | None]:
    """Validate whether runner_profile matches the repository's detected build files."""
    key = _validate_profile_key(runner_profile)
    if key == "maven_test" and not detection.has_pom_xml:
        return (
            False,
            f"Profile 'maven_test' requires pom.xml, which was not found (detected: {detection.detected_project_type}).",
        )
    if key == "gradle_test" and not detection.has_gradle_build:
        return (
            False,
            f"Profile 'gradle_test' requires build.gradle or build.gradle.kts (detected: {detection.detected_project_type}).",
        )
    if key == "pytest" and not detection.has_python_project:
        return (
            False,
            f"Profile 'pytest' is incompatible with {detection.detected_project_type}: no Python files or pytest configuration found.",
        )
    if key == "npm_test":
        if not detection.has_package_json:
            return (
                False,
                f"Profile 'npm_test' requires package.json (detected: {detection.detected_project_type}).",
            )
        if not detection.has_npm_test_script:
            return (
                False,
                "Profile 'npm_test' requires a non-empty 'scripts.test' entry in package.json.",
            )
    return True, None


def format_planned_command(
    runner_profile: str,
    detection: RepoBuildDetection,
    target_test_paths: list[str] | None = None,
) -> str:
    """Format the exact human-readable command mapped to runner_profile without invoking a shell."""
    key = _validate_profile_key(runner_profile)
    if key == "maven_test":
        if sys.platform == "win32" and detection.has_mvnw_cmd:
            return "mvnw.cmd test"
        if detection.has_mvnw:
            return "./mvnw test"
        return "mvn test"
    if key == "gradle_test":
        if sys.platform == "win32" and detection.has_gradlew_bat:
            return "gradlew.bat test"
        if detection.has_gradlew:
            return "./gradlew test"
        return "gradle test"
    if key == "npm_test":
        return "npm test"
    # pytest
    suffix = ""
    if target_test_paths:
        safe_parts = [validate_safe_repo_path(p) for p in target_test_paths]
        suffix = " " + " ".join(safe_parts)
    return f"python -m pytest -q{suffix}"


def build_allowlisted_command(
    runner_profile: str,
    target_test_paths: list[str] | None = None,
    working_dir: Path | None = None,
) -> tuple[list[str], str]:
    """Build (argv_to_execute, human_display_command) strictly from ALLOWED_TEST_PROFILES."""
    profile_key = _validate_profile_key(runner_profile)
    spec = ALLOWED_TEST_PROFILES[profile_key]

    if target_test_paths:
        if not spec["supports_paths"]:
            raise DisallowedTestCommandError(
                f"Runner profile '{profile_key}' does not accept arbitrary file arguments."
            )
        for raw_path in target_test_paths:
            safe_rel = validate_safe_repo_path(raw_path)
            if safe_rel.startswith("-"):
                raise DisallowedTestCommandError(f"Invalid test path '{raw_path}'.")
            if working_dir is not None:
                candidate = (working_dir / safe_rel).resolve()
                if not candidate.is_relative_to(working_dir.resolve()):
                    raise DisallowedTestCommandError(f"Path traversal rejected: '{raw_path}'.")
                if not candidate.exists():
                    raise DisallowedTestCommandError(f"Test file '{safe_rel}' does not exist in sandbox.")

    if profile_key == "maven_test":
        if working_dir is not None:
            if sys.platform == "win32" and (working_dir / "mvnw.cmd").is_file():
                wrapper = str(working_dir / "mvnw.cmd")
                return [wrapper, "test"], "mvnw.cmd test"
            if (working_dir / "mvnw").is_file():
                wrapper = str(working_dir / "mvnw")
                return [wrapper, "test"], "./mvnw test"
        resolved_mvn = shutil.which("mvn")
        return [resolved_mvn or "mvn", "test"], "mvn test"

    if profile_key == "gradle_test":
        if working_dir is not None:
            if sys.platform == "win32" and (working_dir / "gradlew.bat").is_file():
                wrapper = str(working_dir / "gradlew.bat")
                return [wrapper, "test"], "gradlew.bat test"
            if (working_dir / "gradlew").is_file():
                wrapper = str(working_dir / "gradlew")
                return [wrapper, "test"], "./gradlew test"
        resolved_gradle = shutil.which("gradle")
        return [resolved_gradle or "gradle", "test"], "gradle test"

    if profile_key == "npm_test":
        resolved_npm = shutil.which("npm")
        return [resolved_npm or "npm", "test"], "npm test"

    # pytest
    safe_paths = [validate_safe_repo_path(p) for p in (target_test_paths or [])]
    cmd = [sys.executable, "-m", "pytest", "-q", *safe_paths]
    display = "python -m pytest -q" + ((" " + " ".join(safe_paths)) if safe_paths else "")
    return cmd, display


def _apply_patch_to_sandbox(sandbox_root: Path, patch_files: list[dict[str, Any]]) -> list[str]:
    applied: list[str] = []
    resolved_root = sandbox_root.resolve()
    for item in patch_files:
        safe_path = validate_safe_repo_path(str(item.get("file_path") or ""))
        target = (resolved_root / safe_path).resolve()
        if not target.is_relative_to(resolved_root):
            raise DisallowedTestCommandError(f"Unsafe patch path '{safe_path}'.")
        action = str(item.get("action") or "modify").lower()
        if action == "delete":
            if target.exists():
                target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(item.get("proposed_content") or ""), encoding="utf-8")
        applied.append(safe_path)
    return applied


def _run_subprocess_sync(
    cmd: list[str],
    cwd: Path,
    timeout_seconds: int,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_seconds,
        shell=False,
    )


def _coerce_timeout_stream(stream: str | bytes | None) -> str:
    if stream is None:
        return ""
    if isinstance(stream, bytes):
        return stream.decode("utf-8", errors="replace")
    return stream


def _is_maven_null_logger_failure(stderr: str) -> bool:
    lowered = (stderr or "").lower()
    return (
        'because "logger" is null' in lowered
        or ("clireportingutils.showerror" in lowered and "nullpointerexception" in lowered)
        or ("slf4j" in lowered and ("no slf4j providers" in lowered or "failed to load class" in lowered))
    )


def _diagnose_maven_bootstrap(
    original_dir: Path,
    exec_dir: Path,
    sandbox_env: dict[str, str],
    raw_stdout: str,
    raw_stderr: str,
) -> str:
    """Surface actionable root-cause details when Maven fails before SLF4J logger initialization."""
    notes: list[str] = []
    if _is_maven_null_logger_failure(raw_stderr):
        notes.append(
            "MavenCli threw an exception during early bootstrap (before MavenCli.logging() initialized SLF4J), "
            "causing CLIReportingUtils.showError(null, ...) to raise a secondary NullPointerException that masks the primary exception."
        )

    orig_str = str(original_dir)
    exec_str = str(exec_dir)
    if not orig_str.isascii():
        if exec_str.isascii():
            notes.append(
                f"Original sandbox path contained non-ASCII characters ({orig_str!r}); executed via ASCII path ({exec_str!r})."
            )
        else:
            notes.append(
                f"Working directory contains non-ASCII characters ({orig_str!r}) and no ASCII short path was available; "
                "Windows cmd.exe can corrupt %CD% to '????', triggering InvalidPathException in MavenCli.initialize()."
            )

    wrapper_props = exec_dir / ".mvn" / "wrapper" / "maven-wrapper.properties"
    if wrapper_props.is_file():
        try:
            props_text = wrapper_props.read_text(encoding="utf-8", errors="replace").strip()
            dist_match = re.search(r"^\s*distributionUrl\s*=\s*(.+)$", props_text, re.MULTILINE)
            ver_match = re.search(r"^\s*wrapperVersion\s*=\s*(.+)$", props_text, re.MULTILINE)
            notes.append(
                f"Wrapper properties: wrapperVersion={ver_match.group(1).strip() if ver_match else 'unknown'}, "
                f"distributionUrl={dist_match.group(1).strip() if dist_match else 'missing'}."
            )
        except OSError as exc:
            notes.append(f"Could not read .mvn/wrapper/maven-wrapper.properties: {exc}")

    for cfg_name in (".mvn/jvm.config", ".mvn/maven.config"):
        cfg_file = exec_dir / cfg_name
        if cfg_file.is_file():
            try:
                content = cfg_file.read_text(encoding="utf-8", errors="replace").strip()
                notes.append(f"{cfg_name} present: {content[:200]!r}")
            except OSError as exc:
                notes.append(f"Could not read {cfg_name}: {exc}")

    java_home = sandbox_env.get("JAVA_HOME", "")
    maven_opts = sandbox_env.get("MAVEN_OPTS", "")
    java_tool_opts = sandbox_env.get("JAVA_TOOL_OPTIONS", "")
    classpath_env = sandbox_env.get("CLASSPATH", "")
    notes.append(
        f"Environment: JAVA_HOME={java_home or '<unset>'}, MAVEN_BASEDIR={sandbox_env.get('MAVEN_BASEDIR', '<unset>')}"
        + (f", MAVEN_OPTS={maven_opts}" if maven_opts else "")
        + (f", JAVA_TOOL_OPTIONS={java_tool_opts}" if java_tool_opts else "")
        + (f", CLASSPATH={classpath_env}" if classpath_env else "")
    )

    error_lines = [
        line.strip()
        for line in (raw_stdout or "").splitlines()
        if any(tok in line.lower() for tok in ("[error]", "exception", "error:", "cannot ", "invalid"))
    ]
    if error_lines:
        notes.append("Captured early stdout error indicators: " + " | ".join(error_lines[:5]))

    return "[Maven Bootstrap Diagnostic]\n" + "\n".join(f"- {n}" for n in notes)


_ENV_FAILURE_PHRASES = (
    "could not find a valid docker environment",
    "dockerclientfactory",
    "dockercomposelifecyclemanager",
    "docker compose",
    "dockercli",
    "port is already allocated",
    "address already in use",
    "cannotgetjdbcconnectionexception",
    "failed to obtain jdbc connection",
    "psqlexception",
    "password authentication failed",
    "communicationsexception",
    "communications link failure",
    "sqltransientconnectionexception",
    "exception during pool initialization",
    "connection refused",
    "redisconnectionfailureexception",
    "mongosocketopenexception",
    "unknownhostexception",
    "failed to execute database script",
)

_ASSERTION_FAILURE_INDICATORS = (
    "assertionerror",
    "assertionfailederror",
    "comparisonfailure",
    "multiplefailureserror",
)


def _extract_deepest_caused_by(text: str) -> str | None:
    """Return the innermost 'Caused by: ...' exception line or first meaningful error line."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    caused_by = [ln for ln in lines if ln.startswith("Caused by:")]
    if caused_by:
        return caused_by[-1][:400]
    for ln in lines:
        if not ln.startswith("at ") and not ln.startswith("..."):
            return ln[:400]
    return lines[0][:400] if lines else None


def _collect_junit_xml_reports(
    exec_dir: Path,
    settings: Settings,
) -> tuple[dict[str, int | None] | None, list[dict[str, Any]]]:
    """Parse Surefire / Failsafe / Gradle JUnit XML reports inside the sandbox directory."""
    report_dirs = [
        exec_dir / "target" / "surefire-reports",
        exec_dir / "target" / "failsafe-reports",
        exec_dir / "build" / "test-results" / "test",
    ]
    xml_files: list[Path] = []
    seen_paths: set[Path] = set()
    for rdir in report_dirs:
        if not rdir.is_dir():
            continue
        for xf in sorted(rdir.glob("TEST-*.xml")):
            resolved = xf.resolve()
            if resolved not in seen_paths:
                seen_paths.add(resolved)
                xml_files.append(xf)

    if not xml_files:
        return None, []

    total = 0
    failures = 0
    errors = 0
    skipped = 0
    failing_tests: list[dict[str, Any]] = []

    for xf in xml_files:
        try:
            tree = ET.parse(xf)
            root = tree.getroot()
        except (ET.ParseError, OSError):
            continue

        suites = [root] if root.tag == "testsuite" else root.findall(".//testsuite")
        for suite in suites:
            total += int(suite.attrib.get("tests", 0) or 0)
            failures += int(suite.attrib.get("failures", 0) or 0)
            errors += int(suite.attrib.get("errors", 0) or 0)
            skipped += int(suite.attrib.get("skipped", 0) or 0)

            for case in suite.findall("testcase"):
                classname = (case.attrib.get("classname") or "").strip()
                case_name = (case.attrib.get("name") or "").strip()
                fq_name = f"{classname}.{case_name}".strip(".") or case_name or "unknown_test"
                for kind in ("failure", "error"):
                    node = case.find(kind)
                    if node is None:
                        continue
                    raw_msg = _sanitize_output(node.attrib.get("message") or "", settings, max_chars=400)
                    raw_body = _sanitize_output(node.text or "", settings, max_chars=4000)
                    root_cause = _extract_deepest_caused_by(raw_body) or (raw_msg or None)
                    if len(failing_tests) < 25:
                        failing_tests.append(
                            {
                                "test_name": fq_name,
                                "kind": kind,
                                "exception_type": node.attrib.get("type"),
                                "message": raw_msg[:320] if raw_msg else None,
                                "root_cause": root_cause[:400] if root_cause else None,
                            }
                        )

    passed = max(0, total - failures - errors - skipped)
    return (
        {
            "total": total,
            "passed": passed,
            "failures": failures,
            "errors": errors,
            "skipped": skipped,
        },
        failing_tests,
    )


def _parse_console_test_summary(
    profile_key: str,
    raw_stdout: str,
    raw_stderr: str,
) -> dict[str, int | None] | None:
    """Fallback console summary parser when XML test reports are unavailable."""
    combined = f"{raw_stdout}\n{raw_stderr}"
    if profile_key == "maven_test":
        matches = re.findall(
            r"Tests run:\s*(\d+),\s*Failures:\s*(\d+),\s*Errors:\s*(\d+)(?:,\s*Skipped:\s*(\d+))?",
            combined,
        )
        if not matches:
            return None
        last = matches[-1]
        total = int(last[0])
        failures = int(last[1])
        errors = int(last[2])
        skipped = int(last[3] or 0)
        return {
            "total": total,
            "passed": max(0, total - failures - errors - skipped),
            "failures": failures,
            "errors": errors,
            "skipped": skipped,
        }

    if profile_key == "pytest":
        passed_m = re.search(r"(\d+)\s+passed", combined)
        failed_m = re.search(r"(\d+)\s+failed", combined)
        error_m = re.search(r"(\d+)\s+errors?", combined)
        skipped_m = re.search(r"(\d+)\s+skipped", combined)
        if not any((passed_m, failed_m, error_m, skipped_m)):
            return None
        passed = int(passed_m.group(1)) if passed_m else 0
        failures = int(failed_m.group(1)) if failed_m else 0
        errors = int(error_m.group(1)) if error_m else 0
        skipped = int(skipped_m.group(1)) if skipped_m else 0
        return {
            "total": passed + failures + errors + skipped,
            "passed": passed,
            "failures": failures,
            "errors": errors,
            "skipped": skipped,
        }

    if profile_key == "gradle_test":
        m = re.search(
            r"(\d+)\s+tests?\s+completed(?:,\s*(\d+)\s+failed)?(?:,\s*(\d+)\s+skipped)?",
            combined,
        )
        if not m:
            return None
        total = int(m.group(1))
        failures = int(m.group(2) or 0)
        skipped = int(m.group(3) or 0)
        return {
            "total": total,
            "passed": max(0, total - failures - skipped),
            "failures": failures,
            "errors": 0,
            "skipped": skipped,
        }

    return None


def _has_environment_failure_signal(
    combined_lower: str,
    failing_tests: list[dict[str, Any]],
) -> bool:
    """Detect whether failures stem from external infrastructure rather than test assertions."""
    if any(phrase in combined_lower for phrase in _ENV_FAILURE_PHRASES):
        return True
    for item in failing_tests:
        blob = " ".join(
            str(item.get(k) or "") for k in ("exception_type", "message", "root_cause")
        ).lower()
        if any(phrase in blob for phrase in _ENV_FAILURE_PHRASES):
            return True
    return False


def _has_assertion_failure_signal(
    test_summary: dict[str, int | None] | None,
    failing_tests: list[dict[str, Any]],
) -> bool:
    if test_summary and (test_summary.get("failures") or 0) > 0:
        return True
    for item in failing_tests:
        if item.get("kind") == "failure":
            return True
        ex = str(item.get("exception_type") or "").lower()
        if any(ind in ex for ind in _ASSERTION_FAILURE_INDICATORS):
            return True
    return False


def _build_environment_reason(
    test_summary: dict[str, int | None] | None,
    failing_tests: list[dict[str, Any]],
    combined_lower: str,
) -> str:
    """Explain external infrastructure failures (Docker Compose, port conflicts, DB auth/connectivity)."""
    summary_prefix = ""
    if test_summary and test_summary.get("total") is not None:
        summary_prefix = (
            f"Tests run: {test_summary['total']}, "
            f"Passed: {test_summary.get('passed', 0)}, "
            f"Failures: {test_summary.get('failures', 0)}, "
            f"Errors: {test_summary.get('errors', 0)}. "
        )

    causes = [
        str(t.get("root_cause") or t.get("message") or "")
        for t in failing_tests
        if (t.get("root_cause") or t.get("message"))
        and "applicationcontext failure threshold" not in str(t.get("message") or "").lower()
    ]
    cause_text = causes[0] if causes else ""
    evidence_lower = (
        combined_lower
        + " "
        + " ".join(
            f"{t.get('test_name') or ''} {t.get('exception_type') or ''} {t.get('message') or ''} {t.get('root_cause') or ''}"
            for t in failing_tests
        ).lower()
    )

    if "password authentication failed" in evidence_lower or (
        "postgres" in evidence_lower and "psqlexception" in evidence_lower
    ):
        hint = (
            "External PostgreSQL / Docker Compose authentication or port-5432 conflict "
            "(for example, a local host PostgreSQL instance already listening on port 5432 intercepted "
            "connections intended for the Docker Compose postgres container)."
        )
        return f"{summary_prefix}{hint}" + (f" Root cause: {cause_text}" if cause_text else "")

    if "docker" in evidence_lower or "testcontainers" in evidence_lower:
        hint = "External Docker / Docker Compose or container service dependency failed during test context startup."
        return f"{summary_prefix}{hint}" + (f" Root cause: {cause_text}" if cause_text else "")

    return (
        f"{summary_prefix}External infrastructure or database service unavailable during test execution."
        + (f" Root cause: {cause_text}" if cause_text else "")
    )


def _classify_test_result(
    profile_key: str,
    returncode: int,
    stdout: str,
    stderr: str,
    test_summary: dict[str, int | None] | None = None,
    failing_tests: list[dict[str, Any]] | None = None,
) -> tuple[str, str]:
    """Classify subprocess exit code, console output, and JUnit/Surefire reports into status + reason."""
    combined = f"{stdout}\n{stderr}".lower()
    failed_items = failing_tests or []

    if profile_key == "pytest":
        if returncode == 0:
            passed_cnt = (test_summary or {}).get("passed")
            return (
                "PASSED",
                f"All tests passed ({passed_cnt} passed)." if passed_cnt is not None else "All tests passed.",
            )
        if returncode == 5 or "no tests ran" in combined or "collected 0 items" in combined:
            return "NO_TESTS_COLLECTED", "Pytest collected 0 tests (exit code 5)."
        if returncode in {3, 4}:
            return "CONFIGURATION_ERROR", f"Pytest configuration or CLI usage error (exit code {returncode})."
        if not _has_assertion_failure_signal(test_summary, failed_items) and _has_environment_failure_signal(
            combined, failed_items
        ):
            return "ENVIRONMENT_ERROR", _build_environment_reason(test_summary, failed_items, combined)
        return "TESTS_FAILED", "One or more pytest tests or assertions failed."

    if profile_key == "maven_test":
        if returncode == 0:
            if "there are no tests to run" in combined:
                return "NO_TESTS_COLLECTED", "Maven reported no tests to run."
            total = (test_summary or {}).get("total")
            return (
                "PASSED",
                f"All {total} Maven tests passed." if total is not None else "All Maven tests passed.",
            )
        if (
            "java_home environment variable is not defined correctly" in combined
            or ("java_home" in combined and "is not defined" in combined)
            or "no compiler is provided" in combined
            or "non-resolvable parent pom" in combined
            or "failed to read artifact descriptor" in combined
            or "cannot start maven from wrapper" in combined
        ):
            return "CONFIGURATION_ERROR", "Maven or JDK environment configuration is invalid."
        if _is_maven_null_logger_failure(stderr) or ("classworlds" in combined and "exception" in combined):
            return (
                "EXECUTION_ERROR",
                "Maven failed during bootstrap before SLF4J logger initialization.",
            )
        if "no tests were executed" in combined or "there are no tests to run" in combined:
            return "NO_TESTS_COLLECTED", "Maven executed 0 tests."

        has_assertions = _has_assertion_failure_signal(test_summary, failed_items)
        has_env = _has_environment_failure_signal(combined, failed_items)
        if not has_assertions and has_env:
            return "ENVIRONMENT_ERROR", _build_environment_reason(test_summary, failed_items, combined)

        if (
            "there are test failures" in combined
            or "[error] failures:" in combined
            or "[error] errors:" in combined
            or bool(re.search(r"tests run:\s*\d+,\s*failures:\s*[1-9]", combined))
            or bool(re.search(r"tests run:\s*\d+,\s*failures:\s*\d+,\s*errors:\s*[1-9]", combined))
            or ("maven-surefire-plugin" in combined and "tests run:" in combined)
            or (test_summary and ((test_summary.get("failures") or 0) > 0 or (test_summary.get("errors") or 0) > 0))
        ):
            if test_summary and test_summary.get("total") is not None:
                return (
                    "TESTS_FAILED",
                    f"Maven tests failed (Tests run: {test_summary['total']}, "
                    f"Failures: {test_summary.get('failures', 0)}, "
                    f"Errors: {test_summary.get('errors', 0)}).",
                )
            return "TESTS_FAILED", "Maven Surefire reported test failures."
        return "EXECUTION_ERROR", f"Maven exited with code {returncode} without completing test execution."

    if profile_key == "gradle_test":
        if returncode == 0:
            return "PASSED", "All Gradle tests passed."
        if "no tests found" in combined:
            return "NO_TESTS_COLLECTED", "Gradle found no tests to run."
        if "java_home" in combined or "could not determine java version" in combined:
            return "CONFIGURATION_ERROR", "Gradle/JDK JAVA_HOME configuration error."
        if not _has_assertion_failure_signal(test_summary, failed_items) and _has_environment_failure_signal(
            combined, failed_items
        ):
            return "ENVIRONMENT_ERROR", _build_environment_reason(test_summary, failed_items, combined)
        if "there were failing tests" in combined or "test failed" in combined:
            return "TESTS_FAILED", "Gradle reported failing tests."
        return "EXECUTION_ERROR", f"Gradle exited with code {returncode}."

    # npm_test
    if returncode == 0:
        return "PASSED", "All NPM tests passed."
    if "no test specified" in combined or 'missing script: "test"' in combined:
        return "NO_TESTS_COLLECTED", "package.json defines no runnable test script."
    if "missing script" in combined:
        return "CONFIGURATION_ERROR", "Missing NPM test script in package.json."
    if not _has_assertion_failure_signal(test_summary, failed_items) and _has_environment_failure_signal(
        combined, failed_items
    ):
        return "ENVIRONMENT_ERROR", _build_environment_reason(test_summary, failed_items, combined)
    return "TESTS_FAILED", "NPM test script failed."


def _classify_execution_outcome(
    profile_key: str,
    returncode: int,
    stdout: str,
    stderr: str,
) -> str:
    """Classify subprocess exit code + output into explicit UI result states."""
    status_code, _ = _classify_test_result(profile_key, returncode, stdout, stderr)
    return status_code


async def preview_sandboxed_tests(
    repo: Repository,
    db: AsyncSession,
    runner_profile: str | None = None,
    target_test_paths: list[str] | None = None,
) -> dict[str, Any]:
    """Return detected project type, profile compatibility, exact planned command, and sandbox directory."""
    detection = await detect_snapshot_build_info(repo, db)
    selected = (
        _validate_profile_key(runner_profile)
        if runner_profile and runner_profile.strip()
        else detection.recommended_profile
    )
    compatible, reason = check_profile_compatibility(selected, detection)
    planned_cmd = format_planned_command(selected, detection, target_test_paths)

    profile_options = []
    for key, spec in ALLOWED_TEST_PROFILES.items():
        p_ok, p_reason = check_profile_compatibility(key, detection)
        profile_options.append(
            {
                "profile": key,
                "label": spec["label"],
                "supports_paths": spec["supports_paths"],
                "compatible": p_ok,
                "reason": p_reason,
                "planned_command": format_planned_command(key, detection),
            }
        )

    return {
        "repository_id": str(repo.id),
        "detected_project_type": detection.detected_project_type,
        "detected_systems": detection.detected_systems,
        "recommended_profile": detection.recommended_profile,
        "selected_profile": selected,
        "compatible": compatible,
        "incompatibility_reason": reason,
        "planned_command": planned_cmd,
        "working_directory": "disposable-sandbox-clone/",
        "available_profiles": profile_options,
    }


async def run_sandboxed_tests(
    repo: Repository,
    runner_profile: str,
    patch_files: list[dict[str, Any]] | None = None,
    target_test_paths: list[str] | None = None,
    settings: Settings | None = None,
    clone_url_override: str | None = None,
    timeout_seconds: int | None = None,
) -> dict[str, Any]:
    """Clone into an isolated temp directory, validate repo build compatibility, apply patch, and run tests."""
    cfg = settings or get_settings()
    profile_key = _validate_profile_key(runner_profile)
    # Validate paths upfront before cloning
    build_allowlisted_command(profile_key, target_test_paths, working_dir=None)

    effective_timeout = (
        timeout_seconds
        if timeout_seconds is not None
        else (300 if profile_key in {"maven_test", "gradle_test"} else 120)
    )
    sandbox_storage_root = resolve_sandbox_storage_root(cfg.repo_storage_dir)

    t0 = time.perf_counter()
    executed_at = datetime.now(timezone.utc).isoformat()
    applied_files: list[str] = []

    async with temporary_git_clone(
        clone_url=clone_url_override or repo.url,
        branch=repo.default_branch,
        storage_root=sandbox_storage_root,
        timeout_seconds=cfg.clone_timeout_seconds,
        max_repo_size_mb=cfg.max_repo_size_mb,
    ) as cloned:
        if patch_files:
            applied_files = _apply_patch_to_sandbox(cloned.local_path, patch_files)

        exec_dir = _to_windows_short_path(cloned.local_path)
        detection = detect_sandbox_build_info(exec_dir)
        compatible, incompat_reason = check_profile_compatibility(profile_key, detection)
        if not compatible:
            raise IncompatibleTestProfileError(
                incompat_reason or f"Profile '{profile_key}' is incompatible with this repository."
            )

        cmd, display_cmd = build_allowlisted_command(
            runner_profile=profile_key,
            target_test_paths=target_test_paths,
            working_dir=exec_dir,
        )
        working_dir_label = f"sandbox/{cloned.local_path.parent.name}/repo"

        exe = cmd[0]
        if not Path(exe).is_file() and shutil.which(exe) is None:
            missing_msg = (
                f"Required executable '{exe}' for profile '{profile_key}' is not installed or not on PATH on this host."
            )
            return {
                "runner_profile": profile_key,
                "detected_project_type": detection.detected_project_type,
                "command": display_cmd,
                "working_directory": working_dir_label,
                "applied_patch_files": applied_files,
                "status": "CONFIGURATION_ERROR",
                "status_reason": missing_msg,
                "test_summary": None,
                "failing_tests": [],
                "exit_code": None,
                "stdout": "",
                "stderr": missing_msg,
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "executed_at": executed_at,
                "actually_executed": False,
            }

        sandbox_env = _build_sandbox_env(exec_dir, profile_key)
        try:
            proc = await asyncio.to_thread(
                _run_subprocess_sync, cmd, exec_dir, effective_timeout, sandbox_env
            )
            duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            raw_out = proc.stdout or ""
            raw_err = proc.stderr or ""
            xml_summary, xml_failing = _collect_junit_xml_reports(exec_dir, cfg)
            test_summary = xml_summary or _parse_console_test_summary(profile_key, raw_out, raw_err)
            classified, status_reason = _classify_test_result(
                profile_key,
                proc.returncode,
                raw_out,
                raw_err,
                test_summary=test_summary,
                failing_tests=xml_failing,
            )
            if (
                profile_key == "maven_test"
                and proc.returncode != 0
                and classified in {"EXECUTION_ERROR", "CONFIGURATION_ERROR"}
                and (_is_maven_null_logger_failure(raw_err) or "classworlds" in raw_err.lower())
            ):
                diag = _diagnose_maven_bootstrap(
                    cloned.local_path, exec_dir, sandbox_env, raw_out, raw_err
                )
                raw_err = f"{raw_err.rstrip()}\n\n{diag}".strip()
            elif xml_failing and proc.returncode != 0:
                detail_lines = [
                    f"- {item['test_name']} [{item['kind'].upper()}]: {item.get('root_cause') or item.get('message') or 'Unknown failure'}"
                    for item in xml_failing[:10]
                ]
                report_block = "[Surefire / Test Report Failure Details]\n" + "\n".join(detail_lines)
                raw_err = f"{raw_err.rstrip()}\n\n{report_block}".strip() if raw_err.strip() else report_block

            out_clean = _sanitize_output(raw_out, cfg)
            err_clean = _sanitize_output(raw_err, cfg)
            return {
                "runner_profile": profile_key,
                "detected_project_type": detection.detected_project_type,
                "command": display_cmd,
                "working_directory": working_dir_label,
                "applied_patch_files": applied_files,
                "status": classified,
                "status_reason": status_reason,
                "test_summary": test_summary,
                "failing_tests": xml_failing,
                "exit_code": proc.returncode,
                "stdout": out_clean,
                "stderr": err_clean,
                "duration_ms": duration_ms,
                "executed_at": executed_at,
                "actually_executed": True,
            }
        except subprocess.TimeoutExpired as exc:
            out_clean = _sanitize_output(_coerce_timeout_stream(exc.stdout), cfg)
            partial_err = _sanitize_output(_coerce_timeout_stream(exc.stderr), cfg)
            timeout_msg = f"Test execution timed out after {effective_timeout} seconds."
            err_clean = f"{partial_err}\n\n{timeout_msg}".strip() if partial_err else timeout_msg
            return {
                "runner_profile": profile_key,
                "detected_project_type": detection.detected_project_type,
                "command": display_cmd,
                "working_directory": working_dir_label,
                "applied_patch_files": applied_files,
                "status": "TIMEOUT",
                "status_reason": timeout_msg,
                "test_summary": None,
                "failing_tests": [],
                "exit_code": None,
                "stdout": out_clean,
                "stderr": err_clean,
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "executed_at": executed_at,
                "actually_executed": True,
            }
        except OSError as exc:
            start_err = f"Failed to start process ({type(exc).__name__}): {exc}"
            return {
                "runner_profile": profile_key,
                "detected_project_type": detection.detected_project_type,
                "command": display_cmd,
                "working_directory": working_dir_label,
                "applied_patch_files": applied_files,
                "status": "EXECUTION_ERROR",
                "status_reason": start_err,
                "test_summary": None,
                "failing_tests": [],
                "exit_code": None,
                "stdout": "",
                "stderr": start_err,
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "executed_at": executed_at,
                "actually_executed": False,
            }
