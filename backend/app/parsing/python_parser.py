"""Tree-sitter AST parser for Python source files."""

from pathlib import Path

import tree_sitter as ts
import tree_sitter_python as tsp

from app.models.enums import DependencyConfidence, DependencyType, SymbolType
from app.parsing.base import (
    FileParseResult,
    ParsedDependency,
    ParsedSymbol,
    decode_node,
    first_line_signature,
)

_PY_LANGUAGE = ts.Language(tsp.language())


def _module_prefix(file_path: str) -> str:
    no_ext = Path(file_path).with_suffix("")
    parts = [p for p in no_ext.parts if p != "__init__"]
    return ".".join(parts) if parts else no_ext.stem


def parse_python_file(file_path: str, content: str) -> FileParseResult:
    """Parse Python AST using Tree-sitter and extract classes, functions, methods, and imports."""
    parser = ts.Parser(_PY_LANGUAGE)
    source_bytes = content.encode("utf-8")
    tree = parser.parse(source_bytes)
    root = tree.root_node

    result = FileParseResult(
        file_path=file_path,
        language="python",
        has_syntax_errors=root.has_error,
    )
    if root.has_error:
        result.warnings.append(f"Syntax error nodes detected in {file_path}; partial AST extracted.")

    mod_prefix = _module_prefix(file_path)

    def handle_import(node) -> None:
        line = node.start_point[0] + 1
        if node.type == "import_statement":
            for child in node.children:
                if child.type in {"dotted_name", "aliased_import"}:
                    target = decode_node(source_bytes, child).split(" as ")[0].strip()
                    if target:
                        result.dependencies.append(
                            ParsedDependency(
                                target_name=target,
                                dependency_type=DependencyType.IMPORT,
                                evidence_line=line,
                            )
                        )
        elif node.type == "import_from_statement":
            module_node = node.child_by_field_name("module_name")
            if module_node is not None:
                target = decode_node(source_bytes, module_node).strip()
                if target:
                    result.dependencies.append(
                        ParsedDependency(
                            target_name=target,
                            dependency_type=DependencyType.IMPORT,
                            evidence_line=line,
                        )
                    )

    def handle_function(node, parent_qname: str | None, decorators: list[str]) -> None:
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return
        name = decode_node(source_bytes, name_node).strip()
        qname = f"{parent_qname}.{name}" if parent_qname else f"{mod_prefix}.{name}"
        sym_type = SymbolType.METHOD if parent_qname else SymbolType.FUNCTION
        result.symbols.append(
            ParsedSymbol(
                name=name,
                qualified_name=qname,
                symbol_type=sym_type,
                start_line=node.start_point[0] + 1,
                end_line=node.end_point[0] + 1,
                annotations=decorators,
                signature=first_line_signature(source_bytes, node),
                parent_qualified_name=parent_qname,
            )
        )

    def handle_class(node, decorators: list[str]) -> None:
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
                annotations=decorators,
                signature=first_line_signature(source_bytes, node),
            )
        )

        superclasses = node.child_by_field_name("superclasses")
        if superclasses is not None:
            for arg in superclasses.named_children:
                base_name = decode_node(source_bytes, arg).strip()
                if base_name and base_name not in {"object", "ABC"}:
                    result.dependencies.append(
                        ParsedDependency(
                            target_name=base_name,
                            dependency_type=DependencyType.EXTENDS,
                            evidence_line=arg.start_point[0] + 1,
                            source_symbol_qualified_name=qname,
                            confidence=DependencyConfidence.VERIFIED_STATIC,
                        )
                    )

        body = node.child_by_field_name("body")
        if body is not None:
            for member in body.named_children:
                if member.type == "function_definition":
                    handle_function(member, qname, [])
                elif member.type == "decorated_definition":
                    sub_decs = [
                        decode_node(source_bytes, d).strip()
                        for d in member.named_children
                        if d.type == "decorator"
                    ]
                    defn = member.child_by_field_name("definition")
                    if defn is not None and defn.type == "function_definition":
                        handle_function(defn, qname, sub_decs)

    for child in root.named_children:
        if child.type in {"import_statement", "import_from_statement"}:
            handle_import(child)
        elif child.type == "function_definition":
            handle_function(child, None, [])
        elif child.type == "class_definition":
            handle_class(child, [])
        elif child.type == "decorated_definition":
            decs = [
                decode_node(source_bytes, d).strip()
                for d in child.named_children
                if d.type == "decorator"
            ]
            defn = child.child_by_field_name("definition")
            if defn is not None:
                if defn.type == "function_definition":
                    handle_function(defn, None, decs)
                elif defn.type == "class_definition":
                    handle_class(defn, decs)

    return result
