"""Entry point for Vercel, which runs the app as a serverless function.

vercel.json sends every request here. Vercel may start the app without running
FastAPI's startup step, so the database is prepared here when the function loads.
"""

from app.main import app, prepare_database

prepare_database()

__all__ = ["app"]
