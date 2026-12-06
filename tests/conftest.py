from __future__ import annotations

from pathlib import Path
import pytest

from living_hermes.config import LivingHermesConfig
from living_hermes.storage.db import DatabaseManager
from living_hermes.storage.repositories import StorageRepository


@pytest.fixture
def tmp_db(tmp_path: Path) -> DatabaseManager:
    db = DatabaseManager(db_path=tmp_path / "living_hermes.db")
    db.init_schema()
    return db


@pytest.fixture
def repo(tmp_db: DatabaseManager) -> StorageRepository:
    return StorageRepository(tmp_db)


@pytest.fixture
def default_config() -> LivingHermesConfig:
    return LivingHermesConfig()
