from fastapi import FastAPI

app = FastAPI(
    title="Permission-Aware Multi-Tenant RAG",
    description="A standalone document retrieval service. Stage 1 foundation only.",
    version="0.1.0",
)


@app.get("/health", tags=["operations"])
def health() -> dict[str, str]:
    """Process liveness only. This does not assert database readiness."""
    return {"status": "ok", "stage": "foundation"}
