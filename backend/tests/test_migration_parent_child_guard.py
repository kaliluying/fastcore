"""Regression tests for 20261231_knowledge_parent_child empty-DB migration guard."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import patch

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "app"
    / "alembic"
    / "versions"
    / "20261231_knowledge_parent_child.py"
)


def _load_migration():
    spec = importlib.util.spec_from_file_location("migration_parent_child", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_parent_child_migration_skips_when_prerequisite_tables_missing(tmp_path):
    """Empty DB (before create_all) must not fail trying to create FKs to sys_user."""
    migration = _load_migration()
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    try:
        with engine.begin() as connection:
            context = MigrationContext.configure(connection)
            with patch.object(migration, "op", Operations(context)):
                migration.upgrade()
        assert sa.inspect(engine).get_table_names() == []
    finally:
        engine.dispose()


def test_parent_child_migration_skips_when_only_partial_prerequisite_tables_exist(tmp_path):
    """Missing any referenced table (e.g. ai_knowledge_document) must also skip cleanly."""
    migration = _load_migration()
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'partial.db'}")
    try:
        with engine.begin() as connection:
            connection.execute(sa.text("CREATE TABLE sys_user (id INTEGER PRIMARY KEY)"))
            context = MigrationContext.configure(connection)
            with patch.object(migration, "op", Operations(context)):
                migration.upgrade()
        assert sa.inspect(engine).get_table_names() == ["sys_user"]
    finally:
        engine.dispose()


def test_parent_child_migration_upgrades_idempotently_and_downgrades(tmp_path):
    """Existing DB with prerequisite tables creates table/column idempotently and downgrades cleanly."""
    migration = _load_migration()
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'existing.db'}")
    try:
        with engine.begin() as connection:
            connection.execute(sa.text("PRAGMA foreign_keys=ON"))
            connection.execute(sa.text("CREATE TABLE sys_user (id INTEGER PRIMARY KEY)"))
            connection.execute(sa.text("CREATE TABLE ai_knowledge_base (id INTEGER PRIMARY KEY)"))
            connection.execute(sa.text("CREATE TABLE ai_knowledge_document (id INTEGER PRIMARY KEY)"))
            connection.execute(sa.text("CREATE TABLE ai_knowledge_chunk (id INTEGER PRIMARY KEY)"))
            context = MigrationContext.configure(connection)
            with patch.object(migration, "op", Operations(context)):
                migration.upgrade()
                migration.upgrade()

        inspector = sa.inspect(engine)
        assert "ai_knowledge_parent_chunk" in inspector.get_table_names()
        chunk_columns = {col["name"] for col in inspector.get_columns("ai_knowledge_chunk")}
        assert "parent_chunk_id" in chunk_columns

        with engine.begin() as connection:
            context = MigrationContext.configure(connection)
            with patch.object(migration, "op", Operations(context)):
                migration.downgrade()
                migration.downgrade()

        inspector = sa.inspect(engine)
        assert "ai_knowledge_parent_chunk" not in inspector.get_table_names()
        chunk_columns = {col["name"] for col in inspector.get_columns("ai_knowledge_chunk")}
        assert "parent_chunk_id" not in chunk_columns
    finally:
        engine.dispose()
