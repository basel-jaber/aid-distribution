from typing import Literal

import psycopg
from fastapi import FastAPI, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from common.database import connect


class HealthStatus(BaseModel):
    service: str
    status: Literal["ready", "unavailable"]


def create_app(title: str, service_name: str) -> FastAPI:
    app = FastAPI(title=title)

    @app.exception_handler(psycopg.OperationalError)
    def database_unavailable(_request: Request, _error: psycopg.OperationalError) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": "Database unavailable"})

    @app.get(
        "/health",
        responses={503: {"model": HealthStatus, "description": "Database unavailable"}},
    )
    def health(response: Response) -> HealthStatus:
        try:
            with connect() as connection:
                connection.execute("SELECT 1")
        except psycopg.Error:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return HealthStatus(service=service_name, status="unavailable")

        return HealthStatus(service=service_name, status="ready")

    return app
