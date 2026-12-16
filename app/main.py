from fastapi import FastAPI

from app.api.payments import router

app = FastAPI(
    title="Idempotency Gateway",
    description="payment project for avoiding duplicate payments using idempotency keys",
)

app.include_router(router)
