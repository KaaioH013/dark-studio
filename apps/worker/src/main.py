from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from .config import settings
from .routers import health, projects, jobs, sources, research_packs, scripts


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield


app = FastAPI(
    title="dark-studio API",
    version="0.1.0",
    lifespan=lifespan,
    description=(
        "Marco 2 API. No authentication — intended for local/trusted environments only. "
        "Do not expose research extraction endpoints publicly."
    ),
)

_cors_origins = [
    o.strip()
    for o in (settings.cors_origins or "").split(",")
    if o.strip()
] or [
    "http://localhost:3000",
    "http://localhost:3001",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(projects.router)
app.include_router(jobs.router)
app.include_router(sources.router)
app.include_router(research_packs.router)
app.include_router(scripts.router)
