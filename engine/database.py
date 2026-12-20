import os

from contextlib import asynccontextmanager
from typing import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from engine.config import get_settings
from engine.models_sqlalchemy import Base


from sqlalchemy import event


def _configure_sqlite_pragmas(dbapi_connection, connection_record):
    """Enforces Write-Ahead Logging (WAL) and busy timeout on SQLite connections."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA synchronous=NORMAL")
    except Exception:
        pass
    finally:
        cursor.close()


def _normalize_db_url(db_url: str) -> str:
    """Ensures cloud PostgreSQL URLs use the asyncpg driver."""
    if not db_url:
        return db_url
    if db_url.startswith("postgres://"):
        return db_url.replace("postgres://", "postgresql+asyncpg://", 1)
    if db_url.startswith("postgresql://") and "+asyncpg" not in db_url:
        return db_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    return db_url


class DatabaseManager:
    def __init__(self):
        self._engine: AsyncEngine | None = None
        self._session_factory: async_sessionmaker[AsyncSession] | None = None

    def initialize(self, force_sqlite: bool = False) -> None:
        global _sync_engine, _sync_engine_url
        settings = get_settings()
        db_url = _normalize_db_url(settings.database_url)
        if settings.environment == "production":
            if force_sqlite or not db_url or "localhost:5432" in db_url:
                raise RuntimeError(
                    "CRITICAL CONFIGURATION ERROR: Production environment requires a valid production DATABASE_URL. "
                    "Silent fallback to SQLite is prohibited in production."
                )

        if force_sqlite or "localhost:5432" in db_url or not db_url:
            db_url = "sqlite+aiosqlite:///./algorise_prod.db"

        if self._engine is not None:
            try:
                self._engine.sync_engine.dispose()
            except Exception:
                pass
        if _sync_engine is not None:
            try:
                _sync_engine.dispose()
            except Exception:
                pass
            _sync_engine = None
            _sync_engine_url = None

        if db_url.startswith("sqlite"):
            self._engine = create_async_engine(
                db_url,
                connect_args={"check_same_thread": False, "timeout": 15},
                echo=False,
            )
            event.listen(self._engine.sync_engine, "connect", _configure_sqlite_pragmas)
        else:
            self._engine = create_async_engine(
                db_url,
                pool_size=settings.database_pool_size,
                max_overflow=settings.database_max_overflow,
                pool_timeout=settings.database_pool_timeout,
                pool_pre_ping=True,
                echo=False,
            )
        self._session_factory = async_sessionmaker(
            self._engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )

    async def close(self) -> None:
        if self._engine:
            await self._engine.dispose()
            self._engine = None
            self._session_factory = None

    @property
    def engine(self) -> AsyncEngine:
        if self._engine is None:
            self.initialize()
        return self._engine

    @property
    def session_factory(self) -> async_sessionmaker[AsyncSession]:
        if self._session_factory is None:
            self.initialize()
        return self._session_factory

    @asynccontextmanager
    async def session(self) -> AsyncGenerator[AsyncSession, None]:
        async with self.session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise
            finally:
                await session.close()

    async def create_tables(self) -> None:
        try:
            async with self.engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
        except Exception:
            if get_settings().environment.lower() in {"production", "prod"}:
                raise
            self.initialize(force_sqlite=True)
            async with self.engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)

    async def drop_tables(self) -> None:
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)


db_manager = DatabaseManager()


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    async with db_manager.session() as session:
        yield session


# --- sync engine for analytics and audit recording ---------------------------
_sync_engine = None
_sync_engine_url: str | None = None


ASYNC_TO_SYNC_DRIVERS = {
    "sqlite+aiosqlite": "sqlite",
    "postgresql+asyncpg": "postgresql+psycopg",
    "mysql+aiomysql": "mysql+pymysql",
}


def _database_url() -> str:
    """The synchronous equivalent of the configured database URL."""
    override = os.getenv("VEDIC_TEST_DB")
    if override:
        return override if "://" in override else f"sqlite:///{override}"

    from engine.config import get_settings

    raw_url = getattr(get_settings(), "database_url", "") or ""
    url = _normalize_db_url(raw_url)
    if not url or "localhost:5432" in url:
        url = "sqlite+aiosqlite:///./algorise_prod.db"

    for async_drv, sync_drv in ASYNC_TO_SYNC_DRIVERS.items():
        if url.startswith(async_drv + "://"):
            return url.replace(async_drv + "://", sync_drv + "://", 1)
    return url


def sync_engine():
    global _sync_engine, _sync_engine_url
    url = _database_url()
    if _sync_engine is None or _sync_engine_url != url:
        from sqlalchemy import create_engine

        if _sync_engine is not None:
            try:
                _sync_engine.dispose()
            except Exception:
                pass
        connect_args = {"check_same_thread": False, "timeout": 15} if url.startswith("sqlite") else {}
        _sync_engine = create_engine(url, connect_args=connect_args)
        if url.startswith("sqlite"):
            event.listen(_sync_engine, "connect", _configure_sqlite_pragmas)
        _sync_engine_url = url
    return _sync_engine


def sync_session():
    """A synchronous Session bound to the same database."""
    from sqlalchemy.orm import sessionmaker

    return sessionmaker(bind=sync_engine(), expire_on_commit=False)()
