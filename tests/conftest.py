from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from amte.api.app import create_app
from amte.config import Settings
from amte.seed import seed_demo_items
from amte.store import Store

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(db_path=tmp_path / "test.db", frontend_dir=tmp_path / "no-frontend", code_timeout_seconds=3.0)


@pytest.fixture()
def store(settings: Settings) -> Store:
    return Store(settings.db_path)


@pytest.fixture()
def seeded_store(store: Store) -> Store:
    seed_demo_items(store)
    return store


@pytest.fixture()
def app(settings: Settings):
    return create_app(settings)


@pytest.fixture()
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def seeded_client(client: TestClient) -> TestClient:
    res = client.post("/api/seed")
    assert res.status_code == 200
    return client
