"""CrowdRaise AI service: hosts every LLM call, agent and RAG pipeline; reachable only with a Core service JWT."""

from typing import Annotated

from fastapi import Depends, FastAPI, Response

from app import service_jwt
from app.auth import RequestContext, request_context, require_service_jwt
from app.config import Settings
from app.errors import install_error_handlers
from app.gateway.routes import router as llm_router
from app.gateway.service import Gateway
from app.graphs.routes import router as graphs_router
from app.logging import configure_logging
from app.mcp.routes import router as mcp_router
from app.middleware import RequestIdMiddleware
from app.providers.embeddings import adapter_name, get_embedder
from app.routers.assistant import router as assistant_router
from app.routers.embeddings import router as embeddings_router
from app.routers.mentor import router as mentor_router
from app.routers.rag_answer import router as rag_answer_router
from app.routers.rag_index import router as rag_index_router
from app.service_jwt import Claims
from app.vectorstore import MEMORY_URL, VectorStore


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the app. Bad key configuration stops startup with a message that never contains key material."""
    settings = settings or Settings()
    configure_logging(settings.log_level)
    service_jwt.configure(settings.service_jwt_keys, settings.service_jwt_active_kid)

    app = FastAPI(title="CrowdRaise AI service", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.gateway = Gateway(settings)
    app.state.vectorstore = VectorStore(settings.chroma_url, lambda: get_embedder(settings))
    app.add_middleware(RequestIdMiddleware)
    install_error_handlers(app)

    app.include_router(llm_router)
    app.include_router(graphs_router)
    app.include_router(mcp_router)
    app.include_router(embeddings_router)
    app.include_router(rag_index_router)
    app.include_router(rag_answer_router)
    app.include_router(mentor_router)
    app.include_router(assistant_router)

    @app.get("/health/live")
    def health_live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    def health_ready(response: Response) -> dict[str, object]:
        status = "ok"
        checks = {"config": "ok", "embeddings": adapter_name(settings)}
        if settings.chroma_url != MEMORY_URL:
            alive = app.state.vectorstore.heartbeat()
            checks["chroma"] = "ok" if alive else "unavailable"
            if not alive:
                status, response.status_code = "unavailable", 503
        return {"status": status, "checks": checks}

    @app.get("/v1/whoami")
    def whoami(claims: Annotated[Claims, Depends(require_service_jwt)]) -> dict[str, str | None]:
        return {"iss": claims.iss, "sub": claims.sub, "rid": claims.rid, "task": claims.task}

    @app.post("/v1/context")
    def context(ctx: Annotated[RequestContext, Depends(request_context)]) -> dict[str, str | int | None]:
        return {
            "user_id": ctx.user_id,
            "request_id": ctx.request_id,
            "task": ctx.task,
            "token_budget": ctx.token_budget,
        }

    return app
