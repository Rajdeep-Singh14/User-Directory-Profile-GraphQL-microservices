"""FastAPI application entrypoint mounting the Strawberry GraphQL router."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import strawberry
from fastapi import FastAPI
from strawberry.fastapi import GraphQLRouter

from app.context import get_context
from app.database import dispose_db, init_db
from app.resolvers import Mutation, Query

schema = strawberry.Schema(query=Query, mutation=Mutation)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    """Initialize database tables on startup and dispose the engine on shutdown."""
    await init_db()
    try:
        yield
    finally:
        await dispose_db()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    application = FastAPI(
        title="User Directory & Profile GraphQL Microservice",
        description="Async FastAPI + Strawberry GraphQL service backed by PostgreSQL.",
        version="1.0.0",
        lifespan=lifespan,
    )

    graphql_router: GraphQLRouter = GraphQLRouter(
        schema=schema,
        context_getter=get_context,
        graphql_ide="graphiql",
    )
    application.include_router(graphql_router, prefix="/graphql")
    return application


app = create_app()
