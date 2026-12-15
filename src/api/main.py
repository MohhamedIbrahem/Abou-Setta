"""FastAPI entrypoint for AboSetta BI & Analytics API."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from src.analytics.kpis import BranchNotFoundError
from src.analytics.rfm import CustomerNotFoundError
from src.analytics.suppliers import SupplierNotFoundError
from src.api.db import get_db_path, open_readonly_connection
from src.api.routers.ai import router as ai_router
from src.api.routers.alerts import router as alerts_router
from src.api.routers.customers import router as customers_router
from src.api.routers.forecast import router as forecast_router
from src.api.routers.kpis import router as kpis_router
from src.api.routers.sales import router as sales_router
from src.api.routers.suppliers import router as suppliers_router
from src.api.schemas import HealthResponse
from src.api.security import check_api_key

UI_DIR = Path(__file__).resolve().parents[2] / "ui"

app = FastAPI(
    title="AboSetta BI & Analytics API",
    description="Read-only REST API over the AboSetta SQLite star-schema warehouse.",
    version="0.1.0",
)


@app.middleware("http")
async def require_api_key(request: Request, call_next: Any) -> Any:
    """Only when ABOSETTA_API_KEY is set: every API call must send it as X-API-Key (see src/api/security.py)."""
    if not check_api_key(request):
        return JSONResponse(status_code=401, content={"detail": "API key required (X-API-Key header)."})
    return await call_next(request)


@app.exception_handler(BranchNotFoundError)
def handle_branch_not_found(_request: Request, exc: BranchNotFoundError) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(CustomerNotFoundError)
def handle_customer_not_found(_request: Request, exc: CustomerNotFoundError) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(SupplierNotFoundError)
def handle_supplier_not_found(_request: Request, exc: SupplierNotFoundError) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(ValueError)
def handle_value_error(_request: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.get("/health", response_model=HealthResponse, tags=["Health"])
def health(db_path: Path = Depends(get_db_path)) -> dict[str, Any]:
    """Report warehouse database availability, table list, and row counts."""
    if not db_path.exists():
        return {
            "status": "missing_database",
            "database_present": False,
            "tables": [],
            "row_counts": {},
        }

    conn = open_readonly_connection(db_path)
    try:
        tables = [
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            ).fetchall()
        ]
        row_counts = {
            table: int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
            for table in tables
        }
    finally:
        conn.close()

    return {
        "status": "ok",
        "database_present": True,
        "tables": tables,
        "row_counts": row_counts,
    }


app.include_router(kpis_router)
app.include_router(sales_router)
app.include_router(customers_router)
app.include_router(suppliers_router)
app.include_router(forecast_router)
app.include_router(alerts_router)
app.include_router(ai_router)


@app.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    """Send browsers to the dashboard."""
    return RedirectResponse(url="/ui/")


app.mount("/ui", StaticFiles(directory=UI_DIR, html=True), name="ui")
