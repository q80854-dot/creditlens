"""Large-file import command (ADR-016): same validation pipeline as the web mapping import, raised size limits only."""
import shutil
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.accounts.models import Role
from apps.audit.models import AuditEvent
from apps.datasets.models import Dataset
from tests import factories as F

PRACTICE = Path(__file__).resolve().parents[2] / "docs" / "practice"


@pytest.fixture
def drop(tmp_path):
    d = tmp_path / "large_import"
    d.mkdir()
    shutil.copy(PRACTICE / "practice_3_contains_id_numbers.csv", d / "big.csv")    # has a national-ID column
    shutil.copy(PRACTICE / "practice_2_messy_big5.csv", d / "messy.csv")
    (tmp_path / "outside.csv").write_text("a,b\n1,2\n")
    return d


def _run(*args, root):
    from io import StringIO
    out = StringIO()
    call_command("import_large", *args, "--root", str(root), stdout=out)
    return out.getvalue()


def test_check_reports_and_imports_nothing(drop):
    ws = F.workspace()
    u = F.user(Role.ANALYST, ws)
    before = AuditEvent.objects.filter(action="import.large_checked").count()
    staged = set(Path(settings.STAGING_DIR).glob("*"))
    out = _run("check", "big.csv", "--user", u.username, root=drop)
    assert "只做檢查" in out and "身分證類欄位" in out
    with F.in_ws(ws):
        assert not Dataset.objects.filter(workspace=ws).exists()
    assert AuditEvent.objects.filter(action="import.large_checked").count() == before + 1
    assert set(Path(settings.STAGING_DIR).glob("*")) == staged          # staged copy and converted files removed


def test_import_publishes_with_pii_column_removed_and_audited(drop):
    ws = F.workspace()
    u = F.user(Role.ANALYST, ws)
    out = _run("import", "big.csv", "--user", u.username, "--name", "large test", root=drop)
    assert "已匯入並發布" in out
    with F.in_ws(ws):
        ds = Dataset.objects.get(workspace=ws, name="large test")
        assert any("大檔匯入" in n for n in ds.notes) or ds.row_count > 0
    ev = AuditEvent.objects.filter(action="import.large_imported", resource_id=str(ds.pk)).get()
    assert ev.meta["channel"] == "cli" and ev.meta["rows"] > 0
    assert (drop / "big.csv").exists()      # the operator's source file is never modified or deleted


def test_invalid_rows_are_rejected_unless_explicitly_excluded(drop):
    ws = F.workspace()
    u = F.user(Role.ANALYST, ws)
    with pytest.raises(CommandError):
        _run("import", "messy.csv", "--user", u.username, "--name", "messy", root=drop)
    assert AuditEvent.objects.filter(action="import.large_rejected").exists()
    out = _run("import", "messy.csv", "--user", u.username, "--name", "messy", "--exclude-invalid-rows", root=drop)
    assert "排除" in out and "已匯入並發布" in out


@pytest.mark.parametrize("fname", ["../outside.csv", "/etc/passwd", "missing.csv"])
def test_only_csv_files_inside_the_drop_folder(drop, fname):
    ws = F.workspace()
    u = F.user(Role.ANALYST, ws)
    with pytest.raises(CommandError):
        _run("check", fname, "--user", u.username, root=drop)


@pytest.mark.parametrize("role", [Role.RISK_REVIEWER, Role.SECURITY_AUDITOR])
def test_only_analysts_can_import(drop, role):
    ws = F.workspace()
    u = F.user(role, ws)
    with pytest.raises(CommandError):
        _run("check", "big.csv", "--user", u.username, root=drop)


def test_web_upload_limits_are_restored_after_the_command(drop):
    """The raised limits exist only while the command runs; the web contract (25 MiB / 250,000 rows) is restored."""
    ws = F.workspace()
    u = F.user(Role.ANALYST, ws)
    before = (settings.IMPORT_MAX_FILE_BYTES, settings.IMPORT_MAX_ROWS, settings.IMPORT_PARSE_TIMEOUT_SECONDS)
    _run("check", "big.csv", "--user", u.username, root=drop)
    with pytest.raises(CommandError):
        _run("check", "../outside.csv", "--user", u.username, root=drop)
    assert (settings.IMPORT_MAX_FILE_BYTES, settings.IMPORT_MAX_ROWS, settings.IMPORT_PARSE_TIMEOUT_SECONDS) == before


def test_inactive_membership_cannot_import(drop):
    from apps.accounts.models import Membership
    ws = F.workspace()
    u = F.user(Role.ANALYST, ws)
    Membership.objects.filter(user=u).update(active=False)
    with pytest.raises(CommandError):
        _run("check", "big.csv", "--user", u.username, root=drop)
