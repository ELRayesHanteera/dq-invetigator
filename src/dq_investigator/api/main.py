"""FastAPI application factory, lifespan management, CORS, and route registration."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from dq_investigator.agent.prompts import PROMPT_VERSION
from dq_investigator.api.deps import (
    AppContainer,
    RunnerFactory,
    SettingsDep,
    StoreDep,
    resolve_available_models,
)
from dq_investigator.api.event_bus import RunEventBus
from dq_investigator.api.routes import analytics, feedback, incidents, investigations
from dq_investigator.api.schemas import HealthResponse
from dq_investigator.config import Settings
from dq_investigator.repositories.base import DataReliabilityRepository
from dq_investigator.storage.database import check_database_health, create_app_engine, init_db
from dq_investigator.storage.store import AuditStore


def create_app(
    *,
    settings: Settings | None = None,
    repo: DataReliabilityRepository | None = None,
    store: AuditStore | None = None,
    event_bus: RunEventBus | None = None,
    runner_factory: RunnerFactory | None = None,
    init_storage_immediately: bool = True,
) -> FastAPI:
    """Create and wire a configured FastAPI application instance.

    Args:
        settings: Optional `Settings` override (defaults to environment/dotenv configuration).
        repo: Optional read-only `DataReliabilityRepository` override.
        store: Optional `AuditStore` override.
        event_bus: Optional `RunEventBus` override.
        runner_factory: Optional `InvestigationRunner` factory override (useful for deterministic
            tests using `pydantic-ai` `FunctionModel`).
        init_storage_immediately: When True, creates database tables immediately during app
            construction; when False, defers table creation to ASGI lifespan startup.
    """
    resolved_settings = settings if settings is not None else Settings()

    if store is None:
        engine = create_app_engine(resolved_settings.app_database_url)
        resolved_store = AuditStore(engine, auto_init=init_storage_immediately)
    else:
        resolved_store = store

    container = AppContainer.build(
        settings=resolved_settings,
        repo=repo,
        store=resolved_store,
        event_bus=event_bus,
        runner_factory=runner_factory,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        init_db(container.store.engine)
        try:
            yield
        finally:
            pending = list(container.background_tasks)
            for task in pending:
                if not task.done():
                    task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            container.store.engine.dispose()

    application = FastAPI(
        title="DQ Investigator — Intelligent Data Reliability Command Center",
        description=(
            "Evidence-verified AI Incident Investigator API with deterministic anti-hallucination "
            "gating, live SSE trace streaming, persistent audit logs, and human-in-the-loop "
            "remediation approvals."
        ),
        version="0.1.0",
        lifespan=lifespan,
    )
    application.state.container = container

    application.add_middleware(
        CORSMiddleware,
        allow_origins=container.settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.get("/api/health", response_model=HealthResponse, tags=["system"])
    def health_check(
        app_settings: SettingsDep,
        audit_store: StoreDep,
    ) -> HealthResponse:
        """Report backend health, active data backend, configured LLM model, and DB status."""
        return HealthResponse(
            status="ok",
            data_backend=app_settings.data_backend,
            llm_provider=app_settings.llm_provider,
            llm_model=app_settings.llm_model,
            prompt_version=PROMPT_VERSION,
            available_models=resolve_available_models(app_settings),
            database_ok=check_database_health(audit_store.engine),
            timestamp=datetime.now(UTC),
        )

    application.include_router(incidents.router)
    application.include_router(investigations.router)
    application.include_router(feedback.router)
    application.include_router(analytics.router)

    return application


# Module-level ASGI app for `uvicorn dq_investigator.api.main:app --reload`.
# Table creation is deferred to lifespan startup to avoid DB file side effects on import.
app = create_app(init_storage_immediately=False)
