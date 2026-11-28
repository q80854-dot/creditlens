"""Workspace (tenant) context for PostgreSQL row-level security.

Every business-table policy is: workspace_id = NULLIF(current_setting('app.workspace_id', true), '')::uuid
A missing context therefore matches nothing (deny by default). set_config(..., is_local=true) is
transaction-scoped, so the value disappears at COMMIT/ROLLBACK and cannot leak to the next request.
"""
from contextlib import contextmanager

from django.db import connections, transaction


@contextmanager
def workspace_context(workspace_id, using: str = "default"):
    with transaction.atomic(using=using):
        with connections[using].cursor() as cur:
            cur.execute("SELECT set_config('app.workspace_id', %s, true)", [str(workspace_id)])
        yield


def current_workspace_setting(using: str = "default"):
    with connections[using].cursor() as cur:
        cur.execute("SELECT NULLIF(current_setting('app.workspace_id', true), '')")
        return cur.fetchone()[0]
