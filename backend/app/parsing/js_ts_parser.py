"""Tree-sitter AST parser for JavaScript, JSX, TypeScript, and TSX."""

from pathlib import Path

import tree_sitter as ts
import tree_sitter_javascript as tsjs
import tree_sitter_typescript as tsts

from app.models.enums import DependencyType, SymbolType
from app.parsing.base import (
    FileParseResult,
    ParsedDependency,
    ParsedSymbol,
    decode_node,
    first_line_signature,
)

_JS_LANGUAGE = ts.Language(tsjs.language())
_TS_LANGUAGE = ts.Language(tsts.language_typescript())
_TSX_LANGUAGE = ts.Language(tsts.language_tsx())


def _select_language(file_path: str, language: str) -> ts.Language:
    ext = Path(file_path).suffix.lower()
    if ext == ".tsx":
        return _TSX_LANGUAGE
    if language == "typescript":
        return _TS_LANGUAGE
    return _JS_LANGUAGE


def _module_prefix(file_path: str) -> str:
    return Path(file_path).with_suffix("").as_posix()


def parse_js_ts_file(file_path: str, content: str, language: str) -> FileParseResult:
    """Parse JS/TS/JSX/TSX AST and extract classes, interfaces, functions, methods, and imports."""
    ts_lang = _select_language(file_path, language)
    parser = ts.Parser(ts_lang)
    source_bytes = content.encode("utf-8")
    tree = parser.parse(source_bytes)
    root = tree.root_node

    result = FileParseResult(
        file_path=file_path,
        language=language,
        has_syntax_errors=root.has_error,
    )
    if root.has_error:
        result.warnings.append(f"Syntax error nodes detected in {file_path}; partial AST extracted.")

    mod_prefix = _module_prefix(file_path)

    def handle_import(node) -> None:
        source_node = node.child_by_field_name("source")
        if source_node is None:
            return
        raw = decode_node(source_bytes, source_node).strip().strip("'\"")
        if raw:
            result.dependencies.append(
                ParsedDependency(
                    target_name=raw,
                    dependency_type=DependencyType.IMPORT,
                    evidence_line=node.start_point[0] + 1,
                )
            )

    def handle_class(node) -> None:
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return
        name = decode_node(source_bytes, name_node).strip()
        qname = f"{mod_prefix}.{name}"
        result.symbols.append(
            ParsedSymbol(
                name=name,
                qualified_name=qname,
                symbol_type=SymbolType.CLASS,
                start_line=node.start_point[0] + 1,
                end_line=node.end_point[0] + 1,
                signature=first_line_signature(source_bytes, node),
            )
        )
        for ch in node.named_children:
            if ch.type == "class_heritage":
                for clause in ch.named_children:
                    text = decode_node(source_bytes, clause).strip()
                    if text.startswith("extends "):
                        target = text[len("extends ") :].split()[0].split("<")[0].strip()
                        if target:
                            result.dependencies.append(
                                ParsedDependency(
                                    target_name=target,
                                    dependency_type=DependencyType.EXTENDS,
                                    evidence_line=clause.start_point[0] + 1,
                                    source_symbol_qualified_name=qname,
                                )
                            )
                    elif text.startswith("implements "):
                        for item in text[len("implements ") :].split(","):
                            target = item.strip().split("<")[0].strip()
                            if target:
                                result.dependencies.append(
                                    ParsedDependency(
                                        target_name=target,
                                        dependency_type=DependencyType.IMPLEMENTS,
                                        evidence_line=clause.start_point[0] + 1,
                                        source_symbol_qualified_name=qname,
                                    )
                                )
        body = node.child_by_field_name("body")
        if body is not None:
            for member in body.named_children:
                if member.type == "method_definition":
                    m_name_node = member.child_by_field_name("name")
                    if m_name_node is None:
                        continue
                    m_name = decode_node(source_bytes, m_name_node).strip()
                    result.symbols.append(
                        ParsedSymbol(
                            name=m_name,
                            qualified_name=f"{qname}.{m_name}",
                            symbol_type=SymbolType.METHOD,
                            start_line=member.start_point[0] + 1,
                            end_line=member.end_point[0] + 1,
                            signature=first_line_signature(source_bytes, member),
                            parent_qualified_name=qname,
                        )
                    )

    def handle_declaration(node) -> None:
        if node.type == "import_statement":
            handle_import(node)
        elif node.type == "export_statement":
            decl = node.child_by_field_name("declaration")
            if decl is not None:
                handle_declaration(decl)
        elif node.type == "class_declaration":
            handle_class(node)
        elif node.type == "interface_declaration":
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                name = decode_node(source_bytes, name_node).strip()
                result.symbols.append(
                    ParsedSymbol(
                        name=name,
                        qualified_name=f"{mod_prefix}.{name}",
                        symbol_type=SymbolType.INTERFACE,
                        start_line=node.start_point[0] + 1,
                        end_line=node.end_point[0] + 1,
                        signature=first_line_signature(source_bytes, node),
                    )
                )
        elif node.type in {"function_declaration", "generator_function_declaration"}:
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                name = decode_node(source_bytes, name_node).strip()
                result.symbols.append(
                    ParsedSymbol(
                        name=name,
                        qualified_name=f"{mod_prefix}.{name}",
                        symbol_type=SymbolType.FUNCTION,
                        start_line=node.start_point[0] + 1,
                        end_line=node.end_point[0] + 1,
                        signature=first_line_signature(source_bytes, node),
                    )
                )
        elif node.type in {"lexical_declaration", "variable_declaration"}:
            for decl in node.named_children:
                if decl.type == "variable_declarator":
                    name_node = decl.child_by_field_name("name")
                    val_node = decl.child_by_field_name("value")
                    if name_node is not None and val_node is not None and val_node.type in {
                        "arrow_function",
                        "function_expression",
                        "function",
                    }:
                        name = decode_node(source_bytes, name_node).strip()
                        result.symbols.append(
                            ParsedSymbol(
                                name=name,
                                qualified_name=f"{mod_prefix}.{name}",
                                symbol_type=SymbolType.FUNCTION,
                                start_line=node.start_point[0] + 1,
                                end_line=node.end_point[0] + 1,
                                signature=first_line_signature(source_bytes, node),
                            )
                        )

    for child in root.named_children:
        handle_declaration(child)

    return result
