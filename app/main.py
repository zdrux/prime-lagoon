from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from app.database import create_db_and_tables

@asynccontextmanager
async def lifespan(app: FastAPI):
    create_db_and_tables()
    # Debug DB Path
    from app.database import DATABASE_URL
    print(f"DEBUG: Active DATABASE_URL = {DATABASE_URL}")
    
    # Recover any report runs left in QUEUED/RUNNING by a previous pod lifecycle
    from app.services.reporting import recover_interrupted_report_runs
    recover_interrupted_report_runs()

    # Start Scheduler
    from app.services.scheduler import start_scheduler
    start_scheduler()

    # Pre-warm global search index in background so the first search is instant
    import threading
    from app.routers.dashboard import warm_search_index
    threading.Thread(target=warm_search_index, name="search-index-warmup", daemon=True).start()
    yield

app = FastAPI(lifespan=lifespan)

app.mount("/static", StaticFiles(directory="app/static"), name="static")

from app.routers import admin, dashboard, views, audit, auth, settings, operators

app.include_router(views.router)
app.include_router(admin.router)
app.include_router(dashboard.router)
app.include_router(audit.router)
app.include_router(auth.router)
app.include_router(auth.router)
app.include_router(settings.router)
app.include_router(operators.router)

from app.routers import namespace_cpu, reports, reporting, tools, redis_fleet, kafka_fleet
app.include_router(reports.router)
app.include_router(reporting.router)
app.include_router(namespace_cpu.router)
app.include_router(tools.router)
app.include_router(redis_fleet.router)
app.include_router(kafka_fleet.router)
