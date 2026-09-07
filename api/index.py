"""Vercel serverless entry point. Re-exports the FastAPI app."""
from api.app import create_app

app = create_app()
