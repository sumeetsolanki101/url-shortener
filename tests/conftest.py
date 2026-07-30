import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

from app.main import app
from app.database import Base, get_db
from app.cache import redirect_cache
from app.rate_limiter import create_limiter, redirect_limiter

SQLALCHEMY_TEST_URL = "sqlite:///:memory:"


@pytest.fixture()
def client():
    """Fresh in-memory DB + cleared caches/rate-limit counters per test,
    so tests are isolated and order-independent.

    StaticPool is required here: SQLite's :memory: DB is per-connection, and
    without it SQLAlchemy's default pooling hands out a *new* connection
    (and therefore a blank, tableless DB) per request within the same test.
    """
    engine = create_engine(
        SQLALCHEMY_TEST_URL,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    redirect_cache.reset_for_testing()
    create_limiter.reset_for_testing()
    redirect_limiter.reset_for_testing()

    with TestClient(app) as c:
        yield c

    app.dependency_overrides.clear()
