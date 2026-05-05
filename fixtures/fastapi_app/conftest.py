import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# Ensure the fixture's app/ package is importable when pytest runs from repo root.
sys.path.insert(0, str(Path(__file__).parent))

from app import storage  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(autouse=True)
def reset_storage():
    storage.reset()
    yield
    storage.reset()


@pytest.fixture
def client():
    return TestClient(app)
