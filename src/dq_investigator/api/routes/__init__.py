"""FastAPI route modules for the Reliability Command Center."""

from dq_investigator.api.routes import analytics, feedback, incidents, investigations

__all__ = ["analytics", "feedback", "incidents", "investigations"]
