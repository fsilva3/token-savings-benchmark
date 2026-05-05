from fastapi import FastAPI

from app.routes import auth, items, users

app = FastAPI(title="Bench Fixture API")
app.include_router(auth.router)
app.include_router(users.router)
app.include_router(items.router)


@app.get("/")
def root() -> dict:
    return {"name": "bench-fixture-api", "version": "0.1.0"}
