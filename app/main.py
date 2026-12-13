from contextlib import asynccontextmanager
from fastapi import FastAPI
from app.api.routes.health import router as health_router
from app.api.routes.jobs import router as jobs_router
from app.api.routes.status import router as status_router
from app.api.routes.workers import router as workers_router
from app.api.routes.music import router as music_router
from app.api.routes.review import router as review_router
from app.api.routes.research import router as research_router
from app.api.routes.analytics import router as analytics_router
from app.database.database import initialize

@asynccontextmanager
async def lifespan(app: FastAPI):
    initialize()
    yield

app = FastAPI(title="Anime Content Engine", version="0.6.0", lifespan=lifespan)
app.include_router(health_router)
app.include_router(jobs_router)
app.include_router(status_router)
app.include_router(workers_router)
app.include_router(music_router)
app.include_router(review_router)
app.include_router(research_router)
app.include_router(analytics_router)

@app.get("/")
async def root():
    return {"name": "anime-content-engine", "version": "0.6.0"}
