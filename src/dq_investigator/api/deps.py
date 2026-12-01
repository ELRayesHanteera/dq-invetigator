"""Dependency injection container and FastAPI dependency providers."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated

from fastapi import Depends, Request

from dq_investigator.agent.model_factory import build_model
from dq_investigator.agent.runner import InvestigationRunner
from dq_investigator.api.event_bus import RunEventBus
from dq_investigator.config import LLMProvider, Settings
from dq_investigator.repositories.base import DataReliabilityRepository
from dq_investigator.repositories.doris_repo import DorisRepository
from dq_investigator.repositories.mock_repo import MockRepository
from dq_investigator.storage.database import create_app_engine
from dq_investigator.storage.store import AuditStore

DEFAULT_AVAILABLE_MODELS: tuple[str, ...] = (
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-4-argon",
    "gemini-4-neon",
    "gemini-4-carbon",
)

RunnerFactory = Callable[
    [Settings, DataReliabilityRepository, str | None, LLMProvider | None],
    InvestigationRunner,
]


def build_repository(settings: Settings) -> DataReliabilityRepository:
    """Create the configured read-only DQ repository (Mock or Apache Doris)."""
    if settings.data_backend == "doris":
        return DorisRepository(settings)
    return MockRepository(settings.resolved_fixtures_dir)


def default_runner_factory(
    settings: Settings,
    repo: DataReliabilityRepository,
    model_name: str | None = None,
    provider: LLMProvider | None = None,
) -> InvestigationRunner:
    """Build a model-agnostic `InvestigationRunner` for an incoming API request."""
    llm_model = build_model(settings, model_name=model_name, provider=provider)
    return InvestigationRunner(
        repo=repo,
        model=llm_model,
        settings=settings,
        provider_name=provider or settings.llm_provider,
    )


def resolve_available_models(settings: Settings) -> list[str]:
    """Return selectable model options, ensuring the configured default model appears first."""
    models: list[str] = []
    if settings.llm_model.strip():
        models.append(settings.llm_model.strip())
    for candidate in DEFAULT_AVAILABLE_MODELS:
        if candidate not in models:
            models.append(candidate)
    return models


@dataclass
class AppContainer:
    """Application-scoped dependency container stored on `app.state.container`."""

    settings: Settings
    repo: DataReliabilityRepository
    store: AuditStore
    event_bus: RunEventBus = field(default_factory=RunEventBus)
    runner_factory: RunnerFactory = default_runner_factory
    background_tasks: set[asyncio.Task[None]] = field(default_factory=set)

    @classmethod
    def build(
        cls,
        *,
        settings: Settings | None = None,
        repo: DataReliabilityRepository | None = None,
        store: AuditStore | None = None,
        event_bus: RunEventBus | None = None,
        runner_factory: RunnerFactory | None = None,
    ) -> AppContainer:
        """Construct a fully wired `AppContainer`, initializing the audit DB schema."""
        resolved_settings = settings if settings is not None else Settings()
        resolved_repo = repo if repo is not None else build_repository(resolved_settings)
        if store is None:
            engine = create_app_engine(resolved_settings.app_database_url)
            resolved_store = AuditStore(engine, auto_init=True)
        else:
            resolved_store = store

        return cls(
            settings=resolved_settings,
            repo=resolved_repo,
            store=resolved_store,
            event_bus=event_bus if event_bus is not None else RunEventBus(),
            runner_factory=(
                runner_factory if runner_factory is not None else default_runner_factory
            ),
        )


def get_container(request: Request) -> AppContainer:
    """Retrieve the active `AppContainer` from FastAPI application state."""
    container: AppContainer = request.app.state.container
    return container


def get_settings_dep(request: Request) -> Settings:
    """Provide application `Settings` via FastAPI dependency injection."""
    return get_container(request).settings


def get_repository_dep(request: Request) -> DataReliabilityRepository:
    """Provide the read-only `DataReliabilityRepository` via FastAPI dependency injection."""
    return get_container(request).repo


def get_audit_store_dep(request: Request) -> AuditStore:
    """Provide the operational `AuditStore` via FastAPI dependency injection."""
    return get_container(request).store


def get_event_bus_dep(request: Request) -> RunEventBus:
    """Provide the in-memory `RunEventBus` via FastAPI dependency injection."""
    return get_container(request).event_bus


def get_runner_factory_dep(request: Request) -> RunnerFactory:
    """Provide the `InvestigationRunner` factory via FastAPI dependency injection."""
    return get_container(request).runner_factory


def get_background_tasks_dep(request: Request) -> set[asyncio.Task[None]]:
    """Provide the set tracking active background investigation tasks."""
    return get_container(request).background_tasks


SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
RepoDep = Annotated[DataReliabilityRepository, Depends(get_repository_dep)]
StoreDep = Annotated[AuditStore, Depends(get_audit_store_dep)]
EventBusDep = Annotated[RunEventBus, Depends(get_event_bus_dep)]
RunnerFactoryDep = Annotated[RunnerFactory, Depends(get_runner_factory_dep)]
BackgroundTasksDep = Annotated[set[asyncio.Task[None]], Depends(get_background_tasks_dep)]
