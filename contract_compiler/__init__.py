"""Public API: compile a query contract + semantic model into SQL for one dialect."""
from typing import Any

from .contract import parse_contract
from .dialects import get_dialect
from .errors import ContractCompileError, InvalidSemanticModel
from .model import ModelIndex, build_model_index
from .planner import plan

__all__ = ["ContractCompileError", "ModelIndex", "build_model_index", "compile_sql", "compile_with_index"]


def compile_sql(semantic_model: dict[str, Any], contract: dict[str, Any], dialect: str) -> str:
    """Compile `contract` against `semantic_model` into one SQL string for `dialect`."""
    return compile_with_index(build_model_index(semantic_model), contract, dialect)


def compile_with_index(index: ModelIndex, contract: dict[str, Any], dialect: str) -> str:
    """Same as `compile_sql`, with a model already indexed by `build_model_index`."""
    if not isinstance(index, ModelIndex):
        raise InvalidSemanticModel("semantic_model", f"expected a ModelIndex from build_model_index, got "
                                                     f"{type(index).__name__} (compile_sql accepts a raw model)")
    renderer = get_dialect(dialect)
    return renderer.render(plan(index, parse_contract(contract)))
