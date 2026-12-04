"""Tree-sitter AST parser for Java with Spring Boot annotation awareness."""

import tree_sitter as ts
import tree_sitter_java as tsj

from app.models.enums import DependencyConfidence, DependencyType, SymbolType
from app.parsing.base import (
    FileParseResult,
    ParsedDependency,
    ParsedSymbol,
    decode_node,
    first_line_signature,
)

_JAVA_LANGUAGE = ts.Language(tsj.language())

_SPRING_TYPE_MAP = {
    "RestController": SymbolType.CONTROLLER,
    "Controller": SymbolType.CONTROLLER,
    "Service": SymbolType.SERVICE,
    "Repository": SymbolType.REPOSITORY,
    "Entity": SymbolType.ENTITY,
}

_SPRING_ENDPOINT_ANNOTATIONS = {
    "GetMapping",
    "PostMapping",
    "PutMapping",
    "DeleteMapping",
    "PatchMapping",
    "RequestMapping",
}

_IGNORED_JAVA_FIELD_TYPES = {
    "String", "Integer", "Long", "Double", "Float", "Boolean", "BigDecimal",
    "int", "long", "double", "float", "boolean", "void", "List", "Set", "Map", "Optional",
}


def _annotation_name(raw_annotation: str) -> str:
    stripped = raw_annotation.lstrip("@").split("(", 1)[0].strip()
    return stripped.split(".")[-1]


def _extract_annotations(source_bytes: bytes, node) -> list[str]:
    annotations: list[str] = []
    for child in node.children:
        if child.type == "modifiers":
            for mod in child.named_children:
                if mod.type in {"marker_annotation", "annotation"}:
                    annotations.append(decode_node(source_bytes, mod).strip())
    return annotations


def _has_final_modifier(source_bytes: bytes, node) -> bool:
    for child in node.children:
        if child.type == "modifiers":
            if "final" in decode_node(source_bytes, child).split():
                return True
    return False


def _classify_java_type(default_type: SymbolType, annotations: list[str]) -> SymbolType:
    for ann in annotations:
        name = _annotation_name(ann)
        if name in _SPRING_TYPE_MAP:
            return _SPRING_TYPE_MAP[name]
    return default_type


def parse_java_file(file_path: str, content: str) -> FileParseResult:
    """Parse Java AST and extract Spring Boot controllers, services, repositories, entities, endpoints, and DI."""
    parser = ts.Parser(_JAVA_LANGUAGE)
    source_bytes = content.encode("utf-8")
    tree = parser.parse(source_bytes)
    root = tree.root_node

    result = FileParseResult(
        file_path=file_path,
        language="java",
        has_syntax_errors=root.has_error,
    )
    if root.has_error:
        result.warnings.append(f"Syntax error nodes detected in {file_path}; partial AST extracted.")

    package_name = ""
    for child in root.named_children:
        if child.type == "package_declaration":
            raw = decode_node(source_bytes, child)
            package_name = raw.replace("package", "").replace(";", "").strip()
        elif child.type == "import_declaration":
            raw = decode_node(source_bytes, child)
            target = raw.replace("import", "").replace("static", "").replace(";", "").strip()
            if target:
                result.dependencies.append(
                    ParsedDependency(
                        target_name=target,
                        dependency_type=DependencyType.IMPORT,
                        evidence_line=child.start_point[0] + 1,
                    )
                )
        elif child.type in {"class_declaration", "interface_declaration", "record_declaration", "enum_declaration"}:
            _parse_type_node(child, package_name, source_bytes, result)

    return result


def _parse_type_node(node, package_name: str, source_bytes: bytes, result: FileParseResult) -> None:
    name_node = node.child_by_field_name("name")
    if name_node is None:
        return
    name = decode_node(source_bytes, name_node).strip()
    qname = f"{package_name}.{name}" if package_name else name
    annotations = _extract_annotations(source_bytes, node)
    base_type = SymbolType.INTERFACE if node.type == "interface_declaration" else SymbolType.CLASS
    sym_type = _classify_java_type(base_type, annotations)

    result.symbols.append(
        ParsedSymbol(
            name=name,
            qualified_name=qname,
            symbol_type=sym_type,
            start_line=node.start_point[0] + 1,
            end_line=node.end_point[0] + 1,
            annotations=annotations,
            signature=first_line_signature(source_bytes, node),
        )
    )

    for child in node.named_children:
        if child.type == "superclass":
            for t in child.named_children:
                if t.type in {"type_identifier", "generic_type", "scoped_type_identifier"}:
                    target = decode_node(source_bytes, t).split("<")[0].strip()
                    if target:
                        result.dependencies.append(
                            ParsedDependency(
                                target_name=target,
                                dependency_type=DependencyType.EXTENDS,
                                evidence_line=t.start_point[0] + 1,
                                source_symbol_qualified_name=qname,
                            )
                        )
        elif child.type == "super_interfaces":
            for t in child.named_children:
                for inner in (t.named_children if t.type == "type_list" else [t]):
                    target = decode_node(source_bytes, inner).split("<")[0].strip()
                    if target:
                        result.dependencies.append(
                            ParsedDependency(
                                target_name=target,
                                dependency_type=DependencyType.IMPLEMENTS,
                                evidence_line=inner.start_point[0] + 1,
                                source_symbol_qualified_name=qname,
                            )
                        )

    body = node.child_by_field_name("body")
    if body is None:
        return

    for member in body.named_children:
        if member.type == "field_declaration":
            field_anns = _extract_annotations(source_bytes, member)
            ann_names = {_annotation_name(a) for a in field_anns}
            type_node = member.child_by_field_name("type")
            if type_node is not None:
                field_type = decode_node(source_bytes, type_node).split("<")[0].strip()
                is_injected = "Autowired" in ann_names or "Inject" in ann_names or (
                    _has_final_modifier(source_bytes, member) and field_type not in _IGNORED_JAVA_FIELD_TYPES
                )
                if is_injected and field_type and field_type not in _IGNORED_JAVA_FIELD_TYPES:
                    result.dependencies.append(
                        ParsedDependency(
                            target_name=field_type,
                            dependency_type=DependencyType.INJECTS,
                            evidence_line=member.start_point[0] + 1,
                            source_symbol_qualified_name=qname,
                            confidence=DependencyConfidence.VERIFIED_STATIC,
                        )
                    )
        elif member.type in {"method_declaration", "constructor_declaration"}:
            m_name_node = member.child_by_field_name("name")
            if m_name_node is None:
                continue
            m_name = decode_node(source_bytes, m_name_node).strip()
            m_anns = _extract_annotations(source_bytes, member)
            m_ann_names = {_annotation_name(a) for a in m_anns}
            is_endpoint = bool(m_ann_names & _SPRING_ENDPOINT_ANNOTATIONS)
            m_qname = f"{qname}.{m_name}"
            result.symbols.append(
                ParsedSymbol(
                    name=m_name,
                    qualified_name=m_qname,
                    symbol_type=SymbolType.ENDPOINT if is_endpoint else SymbolType.METHOD,
                    start_line=member.start_point[0] + 1,
                    end_line=member.end_point[0] + 1,
                    annotations=m_anns,
                    signature=first_line_signature(source_bytes, member),
                    parent_qualified_name=qname,
                )
            )
            # Constructor injection detection in Spring Boot
            if member.type == "constructor_declaration" and sym_type in {
                SymbolType.CONTROLLER,
                SymbolType.SERVICE,
                SymbolType.REPOSITORY,
            }:
                params = member.child_by_field_name("parameters")
                if params is not None:
                    for param in params.named_children:
                        ptype_node = param.child_by_field_name("type")
                        if ptype_node is not None:
                            ptype = decode_node(source_bytes, ptype_node).split("<")[0].strip()
                            if ptype and ptype not in _IGNORED_JAVA_FIELD_TYPES:
                                result.dependencies.append(
                                    ParsedDependency(
                                        target_name=ptype,
                                        dependency_type=DependencyType.INJECTS,
                                        evidence_line=param.start_point[0] + 1,
                                        source_symbol_qualified_name=qname,
                                        confidence=DependencyConfidence.VERIFIED_STATIC,
                                    )
                                )
        elif member.type in {"class_declaration", "interface_declaration"}:
            _parse_type_node(member, qname, source_bytes, result)
