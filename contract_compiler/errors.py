"""Named refusal classes; each carries `path`, the JSON path of the offending input."""


class ContractCompileError(Exception):
    """Base class for every refusal; `str(e)` is `"<path>: <detail>"`."""

    def __init__(self, path: str, detail: str) -> None:
        # Both pieces go to Exception.__init__ so pickling/copying can re-create the error.
        super().__init__(path, detail)
        self.path = path
        self.detail = detail

    def __str__(self) -> str:
        return f"{self.path}: {self.detail}"


class InvalidSemanticModel(ContractCompileError):
    """The semantic model is malformed."""


class UnsupportedAggregation(ContractCompileError):
    """A metric's `agg` is not supported, or does not match its `measure_class`."""


class UnsupportedMetricExpression(ContractCompileError):
    """A metric's `expression` is not a plain column name."""


class InvalidContract(ContractCompileError):
    """The contract is malformed."""


class UnsupportedFilterOperator(ContractCompileError):
    """A filter `op` outside the supported set."""


class InvalidFilterValue(ContractCompileError):
    """A filter value that cannot be rendered safely."""


class UnsupportedTotals(ContractCompileError):
    """`totals` is not "grand", or "grand" without a group_by."""


class InvalidCompare(ContractCompileError):
    """`compare` asks for something unsupported."""


class UnknownMetric(ContractCompileError):
    """The contract names a metric the semantic model does not declare."""


class UnknownDimension(ContractCompileError):
    """A group_by entry, filter field or compare dimension the semantic model does not declare."""


class FilterModelMismatch(ContractCompileError):
    """A filter's `model` disagrees with the dataset the semantic model declares for that field."""


class CompareConflict(ContractCompileError):
    """The compare dimension also appears in group_by or a filter."""


class DuplicateOutputColumn(ContractCompileError):
    """Two output columns would have the same name, compared case-insensitively."""


class InvalidOutputName(ContractCompileError):
    """An alias or generated column name is not a valid identifier, or too long for the dialect."""


class MixedFactDatasets(ContractCompileError):
    """The requested metrics come from different datasets; one fact dataset per query."""


class NoJoinPath(ContractCompileError):
    """No declared relationship path from the fact dataset to a needed dataset."""


class AmbiguousJoinPath(ContractCompileError):
    """More than one safe path to a needed dataset."""


class FanOutJoinPath(ContractCompileError):
    """A needed dataset is reachable only through an edge that could duplicate fact rows."""


class UnknownDialect(ContractCompileError):
    """The dialect name is not registered."""
