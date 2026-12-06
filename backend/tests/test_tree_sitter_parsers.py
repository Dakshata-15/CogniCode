"""Unit tests for Tree-sitter AST parsers (Python, Java Spring Boot, JS/TS, malformed code)."""

import uuid

from app.models.enums import DependencyType, SymbolType
from app.parsing.registry import parse_source_file, resolve_dependency_target


def test_python_ast_extraction() -> None:
    code = """from app.services import order_service

@dataclass
class OrderItem:
    def total(self) -> float:
        return 10.0

def place_order(user_id: str) -> dict:
    return {"user_id": user_id}
"""
    res = parse_source_file("app/api/orders.py", "python", code)
    assert not res.has_syntax_errors
    names = {s.name: s.symbol_type for s in res.symbols}
    assert names["OrderItem"] == SymbolType.CLASS
    assert names["total"] == SymbolType.METHOD
    assert names["place_order"] == SymbolType.FUNCTION
    assert any(d.target_name == "app.services" and d.dependency_type == DependencyType.IMPORT for d in res.dependencies)


def test_java_spring_boot_ast_extraction() -> None:
    code = """package com.shop.orders;

import com.shop.orders.OrderService;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api/orders")
public class OrderController {
    @Autowired
    private OrderService orderService;

    @PostMapping
    public OrderResponse createOrder() {
        return orderService.place();
    }
}

@Service
public class OrderService {
    private final OrderRepository orderRepository;
    public OrderService(OrderRepository orderRepository) {
        this.orderRepository = orderRepository;
    }
}

@Repository
public interface OrderRepository {}

@Entity
public class OrderEntity {}
"""
    res = parse_source_file("src/main/java/com/shop/orders/OrderController.java", "java", code)
    assert not res.has_syntax_errors

    by_qname = {s.qualified_name: s for s in res.symbols}
    assert by_qname["com.shop.orders.OrderController"].symbol_type == SymbolType.CONTROLLER
    assert by_qname["com.shop.orders.OrderController.createOrder"].symbol_type == SymbolType.ENDPOINT
    assert by_qname["com.shop.orders.OrderService"].symbol_type == SymbolType.SERVICE
    assert by_qname["com.shop.orders.OrderRepository"].symbol_type == SymbolType.REPOSITORY
    assert by_qname["com.shop.orders.OrderEntity"].symbol_type == SymbolType.ENTITY

    injects = {d.target_name for d in res.dependencies if d.dependency_type == DependencyType.INJECTS}
    assert "OrderService" in injects
    assert "OrderRepository" in injects


def test_typescript_tsx_ast_extraction() -> None:
    code = """import { apiClient } from "../services/api";

export interface CheckoutProps {
  cartId: string;
}

export class CartManager extends BaseManager {
  checkout() {
    return apiClient.post("/orders");
  }
}

export const submitOrder = async (props: CheckoutProps) => {
  return props.cartId;
};
"""
    res = parse_source_file("src/components/Checkout.tsx", "typescript", code)
    assert not res.has_syntax_errors
    by_name = {s.name: s.symbol_type for s in res.symbols}
    assert by_name["CheckoutProps"] == SymbolType.INTERFACE
    assert by_name["CartManager"] == SymbolType.CLASS
    assert by_name["checkout"] == SymbolType.METHOD
    assert by_name["submitOrder"] == SymbolType.FUNCTION
    assert any(d.target_name == "../services/api" and d.dependency_type == DependencyType.IMPORT for d in res.dependencies)


def test_malformed_file_returns_warnings_without_crashing() -> None:
    broken_py = "def broken(:\n    class Oops\n        return"
    res = parse_source_file("broken.py", "python", broken_py)
    assert res.has_syntax_errors is True
    assert len(res.warnings) >= 1


def test_java_same_package_generics_methods_and_false_positive_guards() -> None:
    owner_code = """package org.springframework.samples.petclinic.owner;

public class Owner {
    private Set<Pet> pets;
}
"""
    pet_code = """package org.springframework.samples.petclinic.owner;

public class Pet {
    private Owner owner;
}
"""
    repo_code = """package org.springframework.samples.petclinic.owner;

import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.JpaRepository;

public interface OwnerRepository extends JpaRepository<Owner, Integer> {
    Page<Owner> findByLastName(String lastName, Pageable pageable);
    Optional<Owner> findById(Integer id);
}
"""
    ctrl_code = """package org.springframework.samples.petclinic.owner;

import org.springframework.ui.Model;

/**
 * Handles {@link IgnoredDocType} and Owner comments.
 */
@Controller
public class OwnerController {
    private final OwnerRepository owners;

    public OwnerController(OwnerRepository owners) {
        this.owners = owners;
    }

    // Comment mentioning FakeCommentRef and Owner
    public String showOwner(int ownerId, Model model) {
        String msg = "FakeStringRef Owner not found";
        Owner owner = new Owner();
        return msg;
    }
}
"""
    # Unrelated internal classes to test external import shadowing & cross-package isolation
    other_model_code = """package org.example.other;
public class Model {}
"""
    other_page_code = """package org.example.other;
public class Page {}
"""

    parsed_files = {
        "Owner.java": parse_source_file("src/main/java/.../Owner.java", "java", owner_code),
        "Pet.java": parse_source_file("src/main/java/.../Pet.java", "java", pet_code),
        "OwnerRepository.java": parse_source_file("src/main/java/.../OwnerRepository.java", "java", repo_code),
        "OwnerController.java": parse_source_file("src/main/java/.../OwnerController.java", "java", ctrl_code),
        "Model.java": parse_source_file("src/main/java/.../other/Model.java", "java", other_model_code),
        "Page.java": parse_source_file("src/main/java/.../other/Page.java", "java", other_page_code),
    }

    # Verify AST extraction on OwnerRepository (extends JpaRepository<Owner, Integer> + Page<Owner> + Optional<Owner>)
    repo_res = parsed_files["OwnerRepository.java"]
    repo_deps = {(d.target_name, d.dependency_type) for d in repo_res.dependencies}
    assert ("JpaRepository", DependencyType.EXTENDS) in repo_deps
    assert ("Owner", DependencyType.DATA_ACCESS) in repo_deps

    # Verify comments, Javadoc, and string literals are excluded from OwnerController
    ctrl_res = parsed_files["OwnerController.java"]
    ctrl_targets = {d.target_name for d in ctrl_res.dependencies}
    assert "Owner" in ctrl_targets
    assert "OwnerRepository" in ctrl_targets
    assert "FakeCommentRef" not in ctrl_targets
    assert "FakeStringRef" not in ctrl_targets
    assert "IgnoredDocType" not in ctrl_targets

    # Build symbol lookup tables matching pipeline.py
    file_id_by_path: dict[str, uuid.UUID] = {}
    symbol_id_by_qname: dict[str, tuple[uuid.UUID, uuid.UUID]] = {}
    symbol_id_by_short_name: dict[str, list[tuple[uuid.UUID, uuid.UUID]]] = {}
    for idx, parsed in enumerate(parsed_files.values(), start=1):
        fid = uuid.UUID(int=idx)
        file_id_by_path[parsed.file_path] = fid
        for s_idx, sym in enumerate(parsed.symbols, start=1):
            sid = uuid.UUID(int=idx * 100 + s_idx)
            symbol_id_by_qname[sym.qualified_name] = (fid, sid)
            symbol_id_by_short_name.setdefault(sym.name, []).append((fid, sid))

    owner_fid = file_id_by_path[parsed_files["Owner.java"].file_path]
    other_model_fid = file_id_by_path[parsed_files["Model.java"].file_path]
    other_page_fid = file_id_by_path[parsed_files["Page.java"].file_path]

    # Same-package Owner references in Pet, OwnerRepository, and OwnerController all resolve to Owner.java
    for fname in ("Pet.java", "OwnerRepository.java", "OwnerController.java"):
        parsed = parsed_files[fname]
        resolved_fids = {
            resolve_dependency_target(
                source_file_path=parsed.file_path,
                dep=dep,
                file_id_by_path=file_id_by_path,
                symbol_id_by_qname=symbol_id_by_qname,
                symbol_id_by_short_name=symbol_id_by_short_name,
                source_package=parsed.package_name,
                source_imports=parsed.imports,
            )[0]
            for dep in parsed.dependencies
            if dep.target_name == "Owner"
        }
        assert owner_fid in resolved_fids, f"{fname} failed to resolve same-package Owner"

    # External import `org.springframework.ui.Model` must NOT resolve to internal `org.example.other.Model`
    for dep in ctrl_res.dependencies:
        if dep.target_name == "Model":
            fid, sid = resolve_dependency_target(
                source_file_path=ctrl_res.file_path,
                dep=dep,
                file_id_by_path=file_id_by_path,
                symbol_id_by_qname=symbol_id_by_qname,
                symbol_id_by_short_name=symbol_id_by_short_name,
                source_package=ctrl_res.package_name,
                source_imports=ctrl_res.imports,
            )
            assert fid is None and sid is None
            assert fid != other_model_fid

    # External import `org.springframework.data.domain.Page` must NOT resolve to `org.example.other.Page`
    for dep in repo_res.dependencies:
        if dep.target_name == "Page":
            fid, _ = resolve_dependency_target(
                source_file_path=repo_res.file_path,
                dep=dep,
                file_id_by_path=file_id_by_path,
                symbol_id_by_qname=symbol_id_by_qname,
                symbol_id_by_short_name=symbol_id_by_short_name,
                source_package=repo_res.package_name,
                source_imports=repo_res.imports,
            )
            assert fid != other_page_fid


def test_java_annotation_class_literal_and_nested_generics() -> None:
    code = """package com.example.demo;

@ImportRuntimeHints(DemoHints.class)
public class DemoConfig<T extends BaseConstraint> {
    private Map<String, List<OrderItem>> grouped;

    public <R> ResponseEntity<List<OrderSummary>> build(InputDto<T> input) {
        return null;
    }
}
"""
    res = parse_source_file("src/main/java/com/example/demo/DemoConfig.java", "java", code)
    targets = {d.target_name for d in res.dependencies}
    assert "DemoHints" in targets
    assert "BaseConstraint" in targets
    assert "OrderItem" in targets
    assert "ResponseEntity" in targets
    assert "OrderSummary" in targets
    assert "InputDto" in targets
    # Type parameters T and R and ignored String/Map/List/DemoConfig self-ref must NOT be emitted
    assert "T" not in targets
    assert "R" not in targets
    assert "DemoConfig" not in targets
    assert "String" not in targets
    assert "Map" not in targets
    assert "List" not in targets
