from __future__ import annotations

import ast
import operator
from typing import Any


ALLOWED_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
}
ALLOWED_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
ALLOWED_FUNCS = {"round": round, "abs": abs, "min": min, "max": max}


def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in ALLOWED_BINOPS:
        return ALLOWED_BINOPS[type(node.op)](_eval_node(node.left), _eval_node(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in ALLOWED_UNARY:
        return ALLOWED_UNARY[type(node.op)](_eval_node(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ALLOWED_FUNCS:
        args = [_eval_node(arg) for arg in node.args]
        return ALLOWED_FUNCS[node.func.id](*args)
    raise ValueError(f"Unsupported expression element: {ast.dump(node)}")


class ComputeTool:
    name = "compute"
    schema = {
        "type": "function",
        "function": {
            "name": name,
            "description": (
                "Run deterministic arithmetic for differences, percent changes, totals, and conversions. "
                "Use this instead of mental math."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "expression": {
                        "type": "string",
                        "description": "Arithmetic expression using numbers and +, -, *, /, **, %, round(), abs(), min(), max().",
                    },
                    "label": {
                        "type": "string",
                        "description": "Short explanation of what is being calculated.",
                    },
                },
                "required": ["expression"],
                "additionalProperties": False,
            },
        },
    }

    def run(self, expression: str, label: str | None = None) -> dict[str, Any]:
        parsed = ast.parse(expression, mode="eval")
        result = _eval_node(parsed)
        return {"ok": True, "label": label, "expression": expression, "result": result}
