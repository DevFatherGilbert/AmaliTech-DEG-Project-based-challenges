from email import message

from fastapi import FastAPI

from app.api.payments import router

app = FastAPI(
    title="Idempotency Gateway",
    description="payment project for avoiding duplicate payments using idempotency keys",
)

app.include_router(router)


@app.get("/check_working", tags=["Health"])
async def check_app() -> dict[str, str]:
    """checking if the service is up and running."""
    return {
        "status": "success",
        "message": "Idempotency Gateway is up and running.",
    }
