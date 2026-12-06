"""Tree-sitter AST parser for Java with Spring Boot annotation and type-reference extraction."""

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

_IGNORED_JAVA_TYPES = {
    # Primitives & special
    "void", "boolean", "byte", "short", "int", "long", "float", "double", "char", "var",
    # java.lang common types
    "Object", "String", "Integer", "Long", "Double", "Float", "Boolean", "Byte", "Short",
    "Character", "Number", "Void", "Class", "Enum", "Throwable", "Exception", "RuntimeException",
    "IllegalArgumentException", "IllegalStateException", "NullPointerException",
    "StringBuilder", "StringBuffer", "CharSequence", "Comparable", "Iterable", "Runnable",
    "Override", "SuppressWarnings", "Deprecated", "FunctionalInterface",
    # Common java.util / java.math / java.time
    "List", "ArrayList", "LinkedList", "Set", "HashSet", "LinkedHashSet", "TreeSet",
    "Map", "HashMap", "LinkedHashMap", "TreeMap", "Collection", "Collections",
    "Optional", "Stream", "Objects", "Arrays", "UUID", "BigDecimal", "BigInteger",
    "LocalDate", "LocalDateTime", "LocalTime", "Instant", "ZonedDateTime", "Date",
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


def _is_spring_data_repository(annotations: list[str], extended_types: list[str]) -> bool:
    if any(_annotation_name(a) == "Repository" for a in annotations):
        return True
    return any(
        ext in {"JpaRepository", "CrudRepository", "PagingAndSortingRepository", "Repository"}
        for ext in extended_types
    )


def _collect_type_param_names(node, source_bytes: bytes) -> set[str]:
    """Collect generic type parameter names declared on a class/interface/method (e.g. T, ID)."""
    names: set[str] = set()
    tp_list = node.child_by_field_name("type_parameters")
    if tp_list is None:
        return names
    for child in tp_list.named_children:
        if child.type == "type_parameter":
            for sub in child.named_children:
                if sub.type == "type_identifier":
                    names.add(decode_node(source_bytes, sub).strip())
                    break
    return names


def _walk_type_references(
    node,
    source_bytes: bytes,
    excluded_names: set[str],
    out: list[tuple[str, int]],
) -> None:
    """Recursively collect explicit AST type references, ignoring comments and string literals."""
    stack = [node]
    while stack:
        curr = stack.pop()
        ntype = curr.type
        if ntype in {"line_comment", "block_comment", "string_literal", "character_literal"}:
            continue

        if ntype == "scoped_type_identifier":
            full = decode_node(source_bytes, curr).strip()
            if full and full not in excluded_names and full.split(".")[-1] not in _IGNORED_JAVA_TYPES:
                out.append((full, curr.start_point[0] + 1))
            continue

        if ntype == "type_identifier":
            # Skip generic type parameter declarations like `class Box<T>` (except bounds)
            parent = curr.parent
            if parent is not None and parent.type == "type_parameter":
                # First type_identifier in type_parameter is the declared parameter name
                first_ti = next((c for c in parent.named_children if c.type == "type_identifier"), None)
                if first_ti is not None and first_ti.id == curr.id:
                    continue
            name = decode_node(source_bytes, curr).strip()
            if name and name not in excluded_names and name not in _IGNORED_JAVA_TYPES:
                out.append((name, curr.start_point[0] + 1))
            continue

        if ntype == "class_literal":
            # e.g., Owner.class or PetClinicRuntimeHints.class
            raw = decode_node(source_bytes, curr).strip()
            if raw.endswith(".class"):
                target = raw[:-6].split("<")[0].strip()
                if target and target not in excluded_names and target.split(".")[-1] not in _IGNORED_JAVA_TYPES:
                    out.append((target, curr.start_point[0] + 1))
            continue

        for child in reversed(curr.children):
            stack.append(child)


def parse_java_file(file_path: str, content: str) -> FileParseResult:
    """Parse Java AST and extract Spring Boot components, DI, inheritance, and AST type references."""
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
            result.package_name = package_name or None
        elif child.type == "import_declaration":
            raw = decode_node(source_bytes, child)
            target = raw.replace("import", "").replace("static", "").replace(";", "").strip()
            if target:
                result.imports.append(target)
                result.dependencies.append(
                    ParsedDependency(
                        target_name=target,
                        dependency_type=DependencyType.IMPORT,
                        evidence_line=child.start_point[0] + 1,
                    )
                )
        elif child.type in {"class_declaration", "interface_declaration", "record_declaration", "enum_declaration"}:
            _parse_type_node(child, package_name, source_bytes, result, enclosing_type_names=set())

    # Deduplicate exact (target_name, dependency_type, evidence_line, source_symbol) tuples
    seen_deps: set[tuple[str, DependencyType, int, str | None]] = set()
    unique_deps: list[ParsedDependency] = []
    for dep in result.dependencies:
        key = (dep.target_name, dep.dependency_type, dep.evidence_line, dep.source_symbol_qualified_name)
        if key not in seen_deps:
            seen_deps.add(key)
            unique_deps.append(dep)
    result.dependencies = unique_deps

    return result


def _parse_type_node(
    node,
    package_name: str,
    source_bytes: bytes,
    result: FileParseResult,
    enclosing_type_names: set[str],
    declared_type_params: set[str] | None = None,
) -> None:
    name_node = node.child_by_field_name("name")
    if name_node is None:
        return
    name = decode_node(source_bytes, name_node).strip()
    qname = f"{package_name}.{name}" if package_name else name
    annotations = _extract_annotations(source_bytes, node)
    base_type = SymbolType.INTERFACE if node.type == "interface_declaration" else SymbolType.CLASS
    sym_type = _classify_java_type(base_type, annotations)

    type_params = set(declared_type_params or set()) | _collect_type_param_names(node, source_bytes)
    local_excluded = enclosing_type_names | {name} | type_params

    # Inspect superclasses / interfaces first so we can identify Spring Data Repository interfaces
    extended_base_names: list[str] = []
    for child in node.named_children:
        if child.type == "superclass":
            for t in child.named_children:
                if t.type in {"type_identifier", "generic_type", "scoped_type_identifier"}:
                    target = decode_node(source_bytes, t).split("<")[0].strip()
                    if target:
                        extended_base_names.append(target)
                        result.dependencies.append(
                            ParsedDependency(
                                target_name=target,
                                dependency_type=DependencyType.EXTENDS,
                                evidence_line=t.start_point[0] + 1,
                                source_symbol_qualified_name=qname,
                            )
                        )
        elif child.type in {"super_interfaces", "extends_interfaces"}:
            dep_kind = (
                DependencyType.EXTENDS
                if (child.type == "extends_interfaces" or node.type == "interface_declaration")
                else DependencyType.IMPLEMENTS
            )
            for t in child.named_children:
                for inner in (t.named_children if t.type == "type_list" else [t]):
                    target = decode_node(source_bytes, inner).split("<")[0].strip()
                    if target:
                        extended_base_names.append(target)
                        result.dependencies.append(
                            ParsedDependency(
                                target_name=target,
                                dependency_type=dep_kind,
                                evidence_line=inner.start_point[0] + 1,
                                source_symbol_qualified_name=qname,
                            )
                        )

    is_repo_type = sym_type == SymbolType.REPOSITORY or _is_spring_data_repository(
        annotations, extended_base_names
    )
    if sym_type == SymbolType.INTERFACE and is_repo_type:
        sym_type = SymbolType.REPOSITORY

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

    # Extract generic type arguments on superclass / interfaces (e.g. JpaRepository<Owner, Integer>)
    for child in node.named_children:
        if child.type in {"superclass", "super_interfaces", "extends_interfaces"}:
            type_arg_refs: list[tuple[str, int]] = []
            for t in child.named_children:
                # Visit type_arguments nodes inside generic supertypes
                stack = [t]
                while stack:
                    cur = stack.pop()
                    if cur.type == "type_arguments":
                        _walk_type_references(cur, source_bytes, local_excluded, type_arg_refs)
                    else:
                        stack.extend(cur.children)
            ref_dep_type = DependencyType.DATA_ACCESS if is_repo_type else DependencyType.TYPE_REFERENCE
            for target_ref, line_no in type_arg_refs:
                result.dependencies.append(
                    ParsedDependency(
                        target_name=target_ref,
                        dependency_type=ref_dep_type,
                        evidence_line=line_no,
                        source_symbol_qualified_name=qname,
                        confidence=DependencyConfidence.VERIFIED_STATIC,
                    )
                )
        elif child.type in {"modifiers", "type_parameters"}:
            # Extract .class references in annotations and class/interface generic type bounds
            ann_refs: list[tuple[str, int]] = []
            _walk_type_references(child, source_bytes, local_excluded, ann_refs)
            for target_ref, line_no in ann_refs:
                result.dependencies.append(
                    ParsedDependency(
                        target_name=target_ref,
                        dependency_type=DependencyType.TYPE_REFERENCE,
                        evidence_line=line_no,
                        source_symbol_qualified_name=qname,
                        confidence=DependencyConfidence.VERIFIED_STATIC,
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
                    _has_final_modifier(source_bytes, member) and field_type not in _IGNORED_JAVA_TYPES
                )
                injected_line: int | None = None
                if is_injected and field_type and field_type not in local_excluded and field_type not in _IGNORED_JAVA_TYPES:
                    injected_line = member.start_point[0] + 1
                    result.dependencies.append(
                        ParsedDependency(
                            target_name=field_type,
                            dependency_type=DependencyType.INJECTS,
                            evidence_line=injected_line,
                            source_symbol_qualified_name=qname,
                            confidence=DependencyConfidence.VERIFIED_STATIC,
                        )
                    )
                # Also capture non-final field types and nested generic type arguments (e.g., Set<Visit>, Provider<Owner>)
                field_refs: list[tuple[str, int]] = []
                _walk_type_references(type_node, source_bytes, local_excluded, field_refs)
                for target_ref, line_no in field_refs:
                    if injected_line is not None and target_ref == field_type and line_no == injected_line:
                        continue
                    result.dependencies.append(
                        ParsedDependency(
                            target_name=target_ref,
                            dependency_type=DependencyType.TYPE_REFERENCE,
                            evidence_line=line_no,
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

            method_type_params = local_excluded | _collect_type_param_names(member, source_bytes)
            injected_param_lines: set[tuple[str, int]] = set()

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
                            if ptype and ptype not in method_type_params and ptype not in _IGNORED_JAVA_TYPES:
                                line_no = param.start_point[0] + 1
                                injected_param_lines.add((ptype, line_no))
                                result.dependencies.append(
                                    ParsedDependency(
                                        target_name=ptype,
                                        dependency_type=DependencyType.INJECTS,
                                        evidence_line=line_no,
                                        source_symbol_qualified_name=qname,
                                        confidence=DependencyConfidence.VERIFIED_STATIC,
                                    )
                                )

            # Extract AST type references from return type, parameters, generics, annotations, and body
            m_refs: list[tuple[str, int]] = []
            _walk_type_references(member, source_bytes, method_type_params, m_refs)
            sig_dep_type = DependencyType.DATA_ACCESS if is_repo_type else DependencyType.TYPE_REFERENCE
            for target_ref, line_no in m_refs:
                if (target_ref, line_no) in injected_param_lines:
                    continue
                result.dependencies.append(
                    ParsedDependency(
                        target_name=target_ref,
                        dependency_type=sig_dep_type,
                        evidence_line=line_no,
                        source_symbol_qualified_name=m_qname,
                        confidence=DependencyConfidence.VERIFIED_STATIC,
                    )
                )
        elif member.type in {"class_declaration", "interface_declaration", "record_declaration", "enum_declaration"}:
            _parse_type_node(
                member,
                qname,
                source_bytes,
                result,
                enclosing_type_names=local_excluded,
                declared_type_params=type_params,
            )
