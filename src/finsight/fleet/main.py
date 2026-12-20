"""HTTP API and static files."""
import logging
import secrets
from contextlib import asynccontextmanager
from datetime import date
from typing import List, Optional

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from finsight.fleet.config import Config, get_config
from finsight.fleet.models import Policy
from finsight.fleet.service import Service, UserError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
MAX_IMPORT_BYTES = 50 * 1024 * 1024


class BacktestRequest(BaseModel):
    start: date
    end: date


class PaperOpen(BaseModel):
    auto_approve: bool = False


class OrderDecision(BaseModel):
    ids: List[int] = Field(min_length=1, max_length=5000)
    approve: bool


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=500)


class Advance(BaseModel):
    days: int = Field(1, ge=1, le=60)


CONTENT_SECURITY_POLICY = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'"
)


def create_app(config: Optional[Config] = None) -> FastAPI:
    config = config or get_config()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.service = Service(config)
        yield

    app = FastAPI(title="FinSight", version="2.0.0", lifespan=lifespan)
    app.state.config = config
    _add_error_handlers(app)
    app.middleware("http")(_security_headers)

    @app.get("/health")
    def health():
        return {"status": "ok", "mode": config.app_mode}

    app.include_router(api, dependencies=[Depends(_check_token)])
    _serve_frontend(app, config)
    return app


def _check_token(request: Request) -> None:
    """Every /api call needs the bearer token, when one is configured."""
    token = request.app.state.config.api_token
    if not token:
        return
    sent = request.headers.get("authorization", "").removeprefix("Bearer ")
    if not secrets.compare_digest(sent.encode(), token.encode()):
        raise HTTPException(401, "Enter a valid access token")


def _add_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(UserError)
    async def user_error(_, error: UserError):
        return JSONResponse({"detail": str(error)}, status_code=400)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_, error: RequestValidationError):
        """Show the first problem as one readable line, e.g. "days: Input should be less than 60"."""
        first = error.errors()[0]
        field = next((str(p) for p in reversed(first["loc"]) if p != "body"), "")
        message = first["msg"].removeprefix("Value error, ")
        return JSONResponse({"detail": f"{field}: {message}" if field else message}, status_code=422)


async def _security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if not request.url.path.startswith(("/docs", "/openapi")):
        response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
    return response


def _serve_frontend(app: FastAPI, config: Config) -> None:
    """Serve the built React app, if there is one, for every path that is not the API."""
    if not (config.static_dir / "index.html").exists():
        return
    app.mount("/assets", StaticFiles(directory=config.static_dir / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def page(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found")
        return FileResponse(config.static_dir / "index.html", headers={"Cache-Control": "no-cache"})


# Routes. These are plain functions, so FastAPI runs them in worker threads and slow ones do not block others.
api = APIRouter(prefix="/api")


def service(request: Request) -> Service:
    return request.app.state.service


@api.get("/overview")
def overview(s: Service = Depends(service)):
    return s.overview()


@api.get("/servers/{resource_id}/history")
def history(resource_id: str, s: Service = Depends(service)):
    return s.history(resource_id)


@api.get("/insights")
def insights(s: Service = Depends(service)):
    return s.insights()


@api.post("/ask")
def ask(body: Question, s: Service = Depends(service)):
    return s.ask(body.question)


@api.get("/backtest")
def get_backtest(s: Service = Depends(service)):
    return {"range": s.backtest_range(), "result": s.last_backtest()}


@api.post("/backtest")
def run_backtest(body: BacktestRequest, s: Service = Depends(service)):
    return s.backtest(body.start, body.end)


@api.get("/paper")
def paper(s: Service = Depends(service)):
    return s.paper_summary()


@api.post("/paper/open")
def open_paper(body: PaperOpen, s: Service = Depends(service)):
    s.open_paper(body.auto_approve)
    return s.paper_summary()


@api.put("/paper/auto-approve")
def auto_approve(body: PaperOpen, s: Service = Depends(service)):
    if not s.paper.state:
        raise UserError("Paper mode has not been started")
    s.paper.set_auto_approve(body.auto_approve)
    return s.paper_summary()


@api.post("/paper/orders")
def resolve_orders(body: OrderDecision, s: Service = Depends(service)):
    s.resolve_orders(body.ids, body.approve)
    return s.paper_summary()


@api.post("/demo/advance")
def advance_demo(body: Advance, s: Service = Depends(service)):
    s.advance_demo(body.days)
    return s.paper_summary()


@api.post("/demo/reset")
def reset_demo(s: Service = Depends(service)):
    s.reset_demo()
    return s.paper_summary()


@api.get("/sources")
def sources(s: Service = Depends(service)):
    return s.sources()


@api.post("/sources/sync")
def sync(s: Service = Depends(service)):
    return s.sync()


@api.post("/sources/import")
async def import_csv(request: Request, s: Service = Depends(service)):
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_IMPORT_BYTES:
            raise HTTPException(413, "The file is larger than 50 MB. Split it by date")
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        raise UserError("Save the file as UTF-8 CSV and try again")
    return await run_in_threadpool(s.import_csv, text)


@api.get("/policy")
def get_policy(s: Service = Depends(service)):
    return {"policy": s.store.policy().model_dump(), "defaults": Policy().model_dump()}


@api.put("/policy")
def put_policy(policy: Policy, s: Service = Depends(service)):
    s.save_policy(policy)
    return {"policy": policy.model_dump(), "defaults": Policy().model_dump()}
