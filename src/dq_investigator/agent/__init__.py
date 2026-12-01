"""Model-agnostic AI investigator agent factory, prompts, and verifier-gated runner."""

from dq_investigator.agent.model_factory import (
    MODEL_PRICING_PER_MILLION_USD,
    build_model,
    estimate_cost_usd,
    resolve_model_name,
)
from dq_investigator.agent.prompts import (
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    build_correction_prompt,
    build_user_prompt,
)
from dq_investigator.agent.runner import (
    InvestigationRunner,
    InvestigationRunResult,
    VerificationStatus,
)

__all__ = [
    "InvestigationRunResult",
    "InvestigationRunner",
    "MODEL_PRICING_PER_MILLION_USD",
    "PROMPT_VERSION",
    "SYSTEM_PROMPT",
    "VerificationStatus",
    "build_correction_prompt",
    "build_model",
    "build_user_prompt",
    "estimate_cost_usd",
    "resolve_model_name",
]
