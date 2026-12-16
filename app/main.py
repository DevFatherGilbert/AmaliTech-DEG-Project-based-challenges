from fastapi import FastAPI

from app.api.payments import router

app = FastAPI(
    title="Idempotency Gateway",
    description="payment project for avoiding duplicate payments using idempotency keys",
)

app.include_router(router)


@app.get("/health", tags=["Health"])
async def health_check() -> dict[str, str]:
    """Report whether the web process is running."""
    return {"status": "ok"}
