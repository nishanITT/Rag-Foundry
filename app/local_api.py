"""Local Uvicorn entry point for the environment-composed API."""

from app.services.environment_factory import create_app_from_environment

app = create_app_from_environment()
