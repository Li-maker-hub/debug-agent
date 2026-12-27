"""Compatibility re-export layer for the original agent_contract API."""

from .output_contract import (
    OutputContract,
    derive_output_contract,
    contract_needs_model,
    normalize_cjk_variants,
)

from .contract_text import (
    is_numeric_like,
    prompt_requires_arrow_output,
    is_arrow_numeric_like,
    normalize_arrow_numeric_answer,
    split_requested_fields,
)

from .answer_gate import (
    extract_task_constraints,
    contract_instruction,
    validate_json_schema,
    validate_answer,
    answer_evidence_overlap,
)

from .tool_result import (
    failure_statuses_are_source_only,
    FINALIZER_REQUIRED_KEYS,
    MODEL_CONTRACT_KEYS,
    MODEL_CONTRACT_MODES,
    validate_model_contract_payload,
    contract_from_model_payload,
    parse_model_contract_response,
    parse_finalizer_output,
    validate_finalizer_payload,
    classify_tool_result,
    task_requires_tool,
)

from .uncertainty import (
    evidence_supports_uncertainty,
    classify_uncertainty_state,
    answer_looks_like_process,
)

__all__ = [
    "OutputContract",
    "is_numeric_like",
    "prompt_requires_arrow_output",
    "is_arrow_numeric_like",
    "normalize_arrow_numeric_answer",
    "derive_output_contract",
    "contract_needs_model",
    "split_requested_fields",
    "extract_task_constraints",
    "contract_instruction",
    "normalize_cjk_variants",
    "failure_statuses_are_source_only",
    "evidence_supports_uncertainty",
    "FINALIZER_REQUIRED_KEYS",
    "MODEL_CONTRACT_KEYS",
    "MODEL_CONTRACT_MODES",
    "validate_model_contract_payload",
    "contract_from_model_payload",
    "parse_model_contract_response",
    "parse_finalizer_output",
    "validate_finalizer_payload",
    "validate_json_schema",
    "classify_uncertainty_state",
    "validate_answer",
    "answer_looks_like_process",
    "classify_tool_result",
    "answer_evidence_overlap",
    "task_requires_tool",
]
