"""Pydantic application tool contracts and managed-API function adapter.

Schemas describe real execution arguments/results, not trace payloads. Trusted
local context is injected by Python callers and is never an agent argument.
"""
from collections.abc import Callable
from functools import wraps
from inspect import signature, Parameter
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, RootModel, ValidationError, create_model
from pydantic.functional_validators import AfterValidator


class ToolModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


def nonblank(value: str) -> str:
    if not value.strip():
        raise ValueError("Expected nonblank text.")
    return value


EvidenceQuery = Annotated[str, Field(min_length=1, max_length=500), AfterValidator(nonblank)]
ActionType = Literal["fill", "select", "aria_select", "check", "upload"]
Answers = dict[str, str | None]
Candidates = dict[str, list[str]]


class InspectMappingInput(ToolModel):
    field: str = Field(description="Opaque field ID from the current discovered form snapshot.")


class AllowedMapping(ToolModel):
    action: ActionType = Field(description="The locally permitted action category.")
    profile_key: str = Field(description="Opaque local evidence reference; never the actual value.")


class InspectMappingOutput(ToolModel):
    field: str = Field(description="The requested opaque field ID.")
    required: bool = Field(description="Whether the observed control is required.")
    allowed: AllowedMapping | None = Field(description="Permitted action/reference, or null if unavailable.")


class LookupAnswerInput(ToolModel):
    question: EvidenceQuery = Field(description="Application question to match against the local confirmed bank.")


class AnswerMatch(ToolModel):
    value: str = Field(description="Private confirmed answer value.")
    source_question: str = Field(description="Question from the local answer bank.")
    match: Literal["exact", "curated_alias"] = Field(description="Deterministic matching method.")


class LookupAnswerOutput(RootModel[AnswerMatch | None]):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)


class SearchResumeInput(ToolModel):
    query: EvidenceQuery = Field(description="Keywords to search in cached resume excerpts locally.")


class ResumeMatch(ToolModel):
    section: str = Field(description="Cached resume section key.")
    line_index: int = Field(description="Zero-based excerpt index.", ge=0)
    text: str = Field(description="Private verbatim resume excerpt.")


class SearchResumeOutput(RootModel[list[ResumeMatch]]):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)


class SearchSemanticInput(ToolModel):
    query: EvidenceQuery = Field(description="Question to resolve using separately consented collective evidence search.")


class SemanticResumeMatch(ResumeMatch):
    id: str
    match: Literal["semantic_candidate"]


class SemanticAnswerMatch(ToolModel):
    id: str
    source_question: str
    value: str
    match: Literal["semantic_candidate"]


class SemanticSuggestion(ToolModel):
    id: Literal["draft"]
    value: str
    sources: list[str]


SemanticConfidence = Literal["low", "medium", "high", "unrated"]
SemanticSearchStatus = Literal["found", "no_match", "declined", "no_sources", "over_budget"]


class SearchSemanticOutput(ToolModel):
    resume: list[SemanticResumeMatch]
    answers: list[SemanticAnswerMatch]
    suggestion: SemanticSuggestion | None = None
    conflict: bool = False
    confidence: SemanticConfidence = Field(default="unrated", description="Model-estimated qualitative evidence confidence; not a calibrated probability.")
    search_status: SemanticSearchStatus = Field(default="no_match", description="Whether usable evidence was found, not found, or search did not run.")


class NextNavigationResult(ToolModel):
    """Observed outcome of one separately approved click, not submission evidence."""
    status: Literal["advanced", "unchanged", "unavailable", "cancelled"] = Field(
        description="Whether a distinct complete next form was verified, the reviewed page remained, "
                    "no unique supported target was available, or the operator cancelled.")
    click_attempted: bool = Field(description="Whether Playwright attempted the single approved click.")
    network_authorized: bool = Field(description="Whether the operator explicitly authorized native HTTP networking.")


class PlanActionReference(ToolModel):
    field: str
    action: ActionType | Literal["skip"]
    profile_key: str | None


class PlanReferenceOutput(ToolModel):
    actions: list[PlanActionReference]


class SemanticReferenceOutput(ToolModel):
    resume: list[str] = Field(max_length=5)
    answers: list[str] = Field(max_length=5)


class SemanticDraftReference(ToolModel):
    value: Annotated[str, Field(min_length=1, max_length=4000), AfterValidator(nonblank)]
    sources: list[str] = Field(min_length=1)


class SemanticDraftReferenceOutput(SemanticReferenceOutput):
    suggestion: SemanticDraftReference | None
    conflict: bool
    confidence: Literal["low", "medium", "high"] | None = Field(default=None,
        description="Qualitative support for the proposed answer; low if no grounded draft.")


class SemanticModelOutput(RootModel[SemanticDraftReferenceOutput | SemanticReferenceOutput]):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)


class ToolSpec(ToolModel):
    name: str
    owner: str
    purpose: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    context_parameters: tuple[str, ...] = ()
    local_handle_result: bool = False
    _handler: Callable = PrivateAttr()

    def validate_input(self, arguments):
        # No Pydantic input values or exception details escape the boundary.
        try:
            return self.input_model.model_validate(arguments)
        except (ValidationError, TypeError, ValueError):
            raise ValueError("Invalid tool arguments.") from None

    def validate_output(self, result):
        try:
            return self.output_model.model_validate(result)
        except (ValidationError, TypeError, ValueError):
            raise ValueError("Invalid tool result.") from None

    def invoke(self, arguments, *, context):
        """Invoke a bound tool with validated arguments and separately injected context."""
        if set(context) != set(self.context_parameters):
            raise ValueError("Invalid trusted tool context.")
        validated = self.validate_input(arguments)
        result = self._handler(**context, **validated.model_dump())
        return self.validate_output(result)

    def function_definition(self, *, description=None):
        """Generate only the managed function's wire-format definition."""
        if self.owner != "managed":
            raise ValueError("Local tool cannot be registered with the managed agent.")
        return self.definition(description=description, native=True)

    def definition(self, *, description=None, native=False):
        if native and self.owner != "managed":
            raise ValueError("Local tool cannot be registered with the managed agent.")
        schema = {"name": self.name, "description": description or self.purpose,
                  "parameters": self.input_model.model_json_schema()}
        return {"type": "function", **schema} if native else schema

    def describe(self):
        """Local CLI catalog: both schemas and injected context, never values."""
        return {"name": self.name, "owner": self.owner, "purpose": self.purpose,
                "input_schema": self.input_model.model_json_schema(),
                "output_schema": self.output_model.model_json_schema(),
                "context_parameters": list(self.context_parameters),
                "local_handle_result": self.local_handle_result,
                "managed_function": self.owner == "managed"}


TOOL_REGISTRY: dict[str, ToolSpec] = {}


def application_tool(owner, purpose, *, fields=None, result_type=None, context=(),
                     input_model=None, output_model=None, local_handle_result=False,
                     descriptions=None, result_description=None):
    """Decorator equivalent for native managed Agents API and local tools.

    The regular Python signature remains compatible with existing callers.
    Validation never coerces the arguments passed to the original handler.
    """
    def decorate(function):
        name = function.__name__
        if name in TOOL_REGISTRY:
            raise ValueError("Duplicate application tool.")
        sig = signature(function)
        data_names = set(sig.parameters) - set(context)
        model = input_model
        if model is None:
            if set(fields or {}) != data_names:
                raise ValueError("Tool input contract does not cover its signature.")
            entries = {}
            for key, annotation in (fields or {}).items():
                param = sig.parameters[key]
                default = ... if param.default is Parameter.empty else param.default
                entries[key] = (annotation, Field(default=default, description=(descriptions or {}).get(key, key.replace("_", " ").capitalize() + ".")))
            model = create_model(name.title().replace("_", "") + "Input", __base__=ToolModel, **entries)
        elif set(model.model_fields) != data_names:
            raise ValueError("Explicit tool contract does not cover its data arguments.")
        out = output_model
        if out is None:
            # RootModel preserves primitive/container result shape, including null.
            out = type(name.title().replace("_", "") + "Output",
                       (RootModel[result_type],), {"__doc__": result_description or purpose,
                                                 "model_config": ConfigDict(strict=True, hide_input_in_errors=True)})
        spec = ToolSpec(name=name, owner=owner, purpose=purpose, input_model=model,
                        output_model=out, context_parameters=tuple(context), local_handle_result=local_handle_result)
        @wraps(function)
        def invoke(*args, **kwargs):
            bound = sig.bind(*args, **kwargs)
            # Only supplied data is validated; defaults belong to the trusted signature.
            spec.validate_input({key: value for key, value in bound.arguments.items() if key in data_names})
            result = function(*args, **kwargs)
            spec.validate_output(result)
            return result
        spec._handler = invoke
        invoke.tool_spec = spec
        TOOL_REGISTRY[name] = spec
        return invoke
    return decorate
