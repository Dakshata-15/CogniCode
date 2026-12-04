"""Unit tests for file discovery, .gitignore, binary/size limits, and secret scanning."""

from pathlib import Path

from app.ingestion.file_discovery import discover_repository_files


def test_discovery_filters_ignored_binaries_and_secrets(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text("*.generated.ts\nlogs/\n", encoding="utf-8")
    (tmp_path / ".env").write_text("OPENAI_API_KEY=sk-test-secret\n", encoding="utf-8")
    (tmp_path / ".env.example").write_text("OPENAI_API_KEY=your_openai_api_key_here\n", encoding="utf-8")
    (tmp_path / "cert.pem").write_text("-----BEGIN PRIVATE KEY-----\nabc\n", encoding="utf-8")
    (tmp_path / "leaked.py").write_text(
        'TOKEN = "ghp_1234567890abcdef1234567890abcdef1234"\n', encoding="utf-8"
    )

    (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
    (tmp_path / "node_modules" / "pkg" / "index.js").write_text("export const x = 1;", encoding="utf-8")

    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "app.log").write_text("hello", encoding="utf-8")

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "types.generated.ts").write_text("export type A = string;", encoding="utf-8")
    (tmp_path / "src" / "main.py").write_text("def hello():\n    return 'world'\n", encoding="utf-8")
    (tmp_path / "src" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00")
    (tmp_path / "src" / "huge.py").write_text("x = 1\n" * 500, encoding="utf-8")

    result = discover_repository_files(tmp_path, max_file_size_bytes=500)
    paths = {f.relative_path for f in result.files}

    assert "src/main.py" in paths
    assert ".env.example" in paths
    assert ".gitignore" in paths

    assert ".env" not in paths
    assert "cert.pem" not in paths
    assert "leaked.py" not in paths
    assert "node_modules/pkg/index.js" not in paths
    assert "logs/app.log" not in paths
    assert "src/types.generated.ts" not in paths
    assert "src/logo.png" not in paths
    assert "src/huge.py" not in paths

    assert result.excluded_secrets >= 3
    assert result.languages["python"] == 1
