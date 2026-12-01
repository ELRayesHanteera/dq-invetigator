"""Model-agnostic LLM factory supporting Gemini API, Vertex AI, and OpenAI-compatible endpoints."""

from __future__ import annotations

from pydantic_ai.models import Model
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.providers.google_cloud import GoogleCloudProvider
from pydantic_ai.providers.openai import OpenAIProvider

from dq_investigator.config import LLMProvider, Settings

# Approximate list pricing in USD per 1,000,000 tokens: (input_per_1m, output_per_1m).
# Local OpenAI-compatible models (Ollama / llama.cpp) default to $0.00.
MODEL_PRICING_PER_MILLION_USD: dict[str, tuple[float, float]] = {
    "gemini-4-hydrogen": (0.15, 0.60),
    "gemini-3.8-flash": (0.15, 0.60),
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-3.1-flash-lite": (0.10, 0.40),
    "gemini-4-argon": (1.25, 5.00),
    "gemini-4-neon": (2.50, 10.00),
    "gemini-4-carbon": (3.50, 14.00),
}


def build_model(
    settings: Settings,
    *,
    model_name: str | None = None,
    provider: LLMProvider | None = None,
) -> Model:
    """Instantiate a pydantic-ai Model from application settings and optional overrides.

    Args:
        settings: Application configuration containing provider, model, and credentials.
        model_name: Optional model ID override (e.g., from CLI `--model` or API request).
        provider: Optional provider override (`gemini_api`, `vertex_enterprise`, or
            `openai_compatible`).

    Returns:
        Configured pydantic-ai `Model` instance ready for `Agent(...)`.

    Raises:
        ValueError: If model name is blank, provider is unsupported, or required endpoint
            configuration (such as `openai_base_url`) is missing.
    """
    selected_provider: LLMProvider = provider or settings.llm_provider
    selected_model = (model_name if model_name is not None else settings.llm_model).strip()
    if not selected_model:
        raise ValueError("LLM model name must not be blank.")

    if selected_provider == "gemini_api":
        google_provider = GoogleProvider(api_key=settings.gemini_api_key)
        return GoogleModel(selected_model, provider=google_provider)

    if selected_provider == "vertex_enterprise":
        cloud_provider = GoogleCloudProvider(
            project=settings.vertex_project,
            location=settings.vertex_location,
        )
        return GoogleModel(selected_model, provider=cloud_provider)

    if selected_provider == "openai_compatible":
        base_url = (settings.openai_base_url or "").strip()
        if not base_url:
            raise ValueError(
                "OPENAI_BASE_URL must be configured when llm_provider='openai_compatible'."
            )
        openai_provider = OpenAIProvider(
            base_url=base_url,
            api_key=settings.openai_api_key or "local",
        )
        return OpenAIChatModel(selected_model, provider=openai_provider)

    raise ValueError(f"Unsupported LLM provider: {selected_provider!r}")


def resolve_model_name(model: Model, fallback: str) -> str:
    """Return a clean model identifier string from a pydantic-ai Model instance."""
    raw_name = getattr(model, "model_name", None)
    if isinstance(raw_name, str) and raw_name.strip():
        return raw_name.strip()
    return fallback


def estimate_cost_usd(
    model_name: str,
    input_tokens: int,
    output_tokens: int,
    *,
    provider_cost: float | None = None,
) -> float:
    """Estimate USD cost for an investigation run from token usage or provider billing."""
    if provider_cost is not None and provider_cost > 0:
        return round(float(provider_cost), 6)

    normalized = model_name.strip().lower()
    rates = MODEL_PRICING_PER_MILLION_USD.get(normalized)
    if rates is None:
        for prefix, candidate_rates in MODEL_PRICING_PER_MILLION_USD.items():
            if normalized.startswith(prefix):
                rates = candidate_rates
                break

    if rates is None:
        return 0.0

    input_rate, output_rate = rates
    total = (max(0, input_tokens) * input_rate + max(0, output_tokens) * output_rate) / 1_000_000.0
    return round(total, 6)
