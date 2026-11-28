"""Tests run against a real PostgreSQL test database (scripts/test_db_reset.sh) using the RUNTIME
role, so RLS / grants / triggers are exercised exactly as in the app. Data is committed; every test
uses fresh random workspaces/users, so tests are isolated without TRUNCATE (which the app role cannot do)."""
import pytest


@pytest.fixture(scope="session")
def django_db_setup():
    """DB is created and migrated by scripts/test_db_reset.sh (owner role); nothing to do here."""


@pytest.fixture(autouse=True)
def _db(django_db_blocker):
    with django_db_blocker.unblock():
        yield
