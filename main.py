"""
Entry point — creates and exposes the FastAPI app.

Run with:
  uvicorn main:app --host 0.0.0.0 --port 8000 --workers 4

Or use:
  ./run.sh
"""

from api.app import create_app

app = create_app()
