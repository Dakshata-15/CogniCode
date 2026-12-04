"""Unit tests for Tree-sitter AST parsers (Python, Java Spring Boot, JS/TS, malformed code)."""

from app.models.enums import DependencyType, SymbolType
from app.parsing.registry import parse_source_file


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
