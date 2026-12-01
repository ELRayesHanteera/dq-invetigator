"""FastAPI backend package for the Intelligent Data Reliability Command Center."""

from dq_investigator.api.main import app, create_app

__all__ = ["app", "create_app"]
