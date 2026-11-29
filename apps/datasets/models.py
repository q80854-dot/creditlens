"""Business tables. Every table carries workspace_id (FK) and is protected by FORCE RLS
(migration datasets/0002). Amounts NUMERIC(18,2), rates NUMERIC(9,6) (0.05 == 5%)."""
import uuid

from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import Workspace

AMOUNT = {"max_digits": 18, "decimal_places": 2}
RATE = {"max_digits": 9, "decimal_places": 6}


class Product(models.TextChoices):
    PERSONAL_LOAN = "PERSONAL_LOAN", "個人信貸"
    CREDIT_CARD = "CREDIT_CARD", "信用卡"
    MORTGAGE = "MORTGAGE", "房貸"


class RateType(models.TextChoices):
    FIXED = "FIXED"
    FLOATING = "FLOATING"
    UNKNOWN = "UNKNOWN"


class AccountState(models.TextChoices):
    OPEN = "OPEN"
    CLOSED = "CLOSED"
    CHARGED_OFF = "CHARGED_OFF"


class Dataset(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=models.PROTECT)
    source_type = models.CharField(max_length=24, default="SYNTHETIC", choices=[("SYNTHETIC", "SYNTHETIC")])
    name = models.CharField(max_length=80)
    version = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    seed = models.IntegerField(null=True, blank=True)
    schema_version = models.CharField(max_length=16)
    status = models.CharField(max_length=16, default="PUBLISHED",
                              choices=[("PUBLISHED", "PUBLISHED"), ("ARCHIVED", "ARCHIVED")])
    as_of_date = models.DateField()
    first_month_end = models.DateField()
    imported_by = models.CharField(max_length=64)
    row_count = models.PositiveIntegerField()
    row_counts = models.JSONField(default=dict)
    file_hashes = models.JSONField(default=dict)
    source_declaration = models.CharField(max_length=200)
    notes = models.JSONField(default=list)  # transformations applied by field-mapping import (shown to users)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "dataset"
        constraints = [
            models.UniqueConstraint(fields=["workspace", "source_type", "sha256", "schema_version"], name="uniq_dataset_content"),
            models.UniqueConstraint(fields=["workspace", "name", "version"], name="uniq_dataset_version"),
        ]

    @property
    def short_hash(self):
        return self.sha256[:12]


# ---------------------------------------------------------------- shared column sets
class CustomerCols(models.Model):
    workspace = models.ForeignKey(Workspace, on_delete=models.PROTECT)
    customer_key = models.CharField(max_length=16)
    monthly_verified_income = models.DecimalField(null=True, **AMOUNT)
    income_as_of_date = models.DateField(null=True)
    unsecured_balance = models.DecimalField(null=True, **AMOUNT)
    monthly_debt_payment = models.DecimalField(null=True, **AMOUNT)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        abstract = True


class LoanCols(models.Model):
    workspace = models.ForeignKey(Workspace, on_delete=models.PROTECT)
    loan_key = models.CharField(max_length=16)
    customer_key = models.CharField(max_length=16)
    product = models.CharField(max_length=16, choices=Product.choices)
    origination_date = models.DateField()
    original_amount = models.DecimalField(**AMOUNT)
    annual_rate = models.DecimalField(null=True, **RATE)
    rate_type = models.CharField(max_length=10, choices=RateType.choices)
    term_months = models.PositiveSmallIntegerField(null=True)
    collateral_value = models.DecimalField(null=True, **AMOUNT)
    collateral_valuation_date = models.DateField(null=True)
    currency = models.CharField(max_length=3, default="TWD")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        abstract = True


class SnapshotCols(models.Model):
    workspace = models.ForeignKey(Workspace, on_delete=models.PROTECT)
    loan_key = models.CharField(max_length=16)
    snapshot_month_end = models.DateField()
    principal_balance = models.DecimalField(**AMOUNT)
    remaining_term_months = models.PositiveSmallIntegerField(null=True)
    current_annual_rate = models.DecimalField(null=True, **RATE)
    amount_due = models.DecimalField(**AMOUNT)
    amount_paid = models.DecimalField(**AMOUNT)
    dpd = models.PositiveSmallIntegerField(null=True)  # missing dpd counted separately, never as 0
    account_state = models.CharField(max_length=12, choices=AccountState.choices)
    first_due_date = models.DateField(null=True)
    payment_due_date = models.DateField(null=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        abstract = True


class CustomerSnapshotCols(models.Model):
    workspace = models.ForeignKey(Workspace, on_delete=models.PROTECT)
    customer_key = models.CharField(max_length=16)
    snapshot_month_end = models.DateField()
    verified_monthly_income = models.DecimalField(null=True, **AMOUNT)
    unsecured_balance = models.DecimalField(null=True, **AMOUNT)
    monthly_debt_payment = models.DecimalField(null=True, **AMOUNT)
    card_limit = models.DecimalField(null=True, **AMOUNT)
    card_balance = models.DecimalField(null=True, **AMOUNT)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        abstract = True


def _nonneg(prefix, *fields):
    return [models.CheckConstraint(condition=Q(**{f"{f}__gte": 0}) | Q(**{f"{f}__isnull": True}), name=f"{prefix}_{f}_nonneg")
            for f in fields]


# ---------------------------------------------------------------- published (immutable) tables
class Customer(CustomerCols):
    dataset = models.ForeignKey(Dataset, on_delete=models.PROTECT)

    class Meta:
        db_table = "customer"
        constraints = [models.UniqueConstraint(fields=["dataset", "customer_key"], name="uniq_customer_key"),
                       *_nonneg("cust", "monthly_verified_income", "unsecured_balance", "monthly_debt_payment")]


class Loan(LoanCols):
    dataset = models.ForeignKey(Dataset, on_delete=models.PROTECT)

    class Meta:
        db_table = "loan"
        constraints = [models.UniqueConstraint(fields=["dataset", "loan_key"], name="uniq_loan_key"),
                       *_nonneg("loan", "original_amount", "annual_rate", "collateral_value"),
                       models.CheckConstraint(condition=Q(currency="TWD"), name="loan_currency_twd")]
        indexes = [models.Index(fields=["dataset", "product", "origination_date"], name="loan_ds_prod_orig_idx")]


class MonthlySnapshot(SnapshotCols):
    dataset = models.ForeignKey(Dataset, on_delete=models.PROTECT)

    class Meta:
        db_table = "monthly_snapshot"
        constraints = [models.UniqueConstraint(fields=["dataset", "loan_key", "snapshot_month_end"], name="uniq_snapshot"),
                       *_nonneg("snap", "principal_balance", "amount_due", "amount_paid", "current_annual_rate")]
        indexes = [models.Index(fields=["workspace", "dataset", "snapshot_month_end"], name="snap_ws_ds_month_idx")]


class CustomerMonthlySnapshot(CustomerSnapshotCols):
    dataset = models.ForeignKey(Dataset, on_delete=models.PROTECT)

    class Meta:
        db_table = "customer_monthly_snapshot"
        constraints = [models.UniqueConstraint(fields=["dataset", "customer_key", "snapshot_month_end"], name="uniq_cust_snapshot"),
                       *_nonneg("csnap", "verified_monthly_income", "unsecured_balance", "monthly_debt_payment", "card_limit", "card_balance")]
        indexes = [models.Index(fields=["workspace", "dataset", "snapshot_month_end"], name="csnap_ws_ds_month_idx")]


# ---------------------------------------------------------------- import staging
class ImportJob(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=models.PROTECT)
    dataset = models.ForeignKey(Dataset, null=True, on_delete=models.PROTECT)
    name = models.CharField(max_length=80)
    status = models.CharField(max_length=12, default="STAGING")  # STAGING | PUBLISHED | FAILED | EXPIRED
    schema_version = models.CharField(max_length=16, default="v1")
    safe_error_codes = models.JSONField(default=list)
    received_rows = models.PositiveIntegerField(default=0)
    accepted_rows = models.PositiveIntegerField(default=0)
    rejected_rows = models.PositiveIntegerField(default=0)
    input_hash = models.CharField(max_length=64, blank=True, default="")
    file_hashes = models.JSONField(default=dict)
    file_rows = models.JSONField(default=dict)
    file_bytes = models.JSONField(default=dict)
    seed = models.IntegerField(null=True)
    declared_synthetic = models.BooleanField(default=False)
    transformations = models.JSONField(default=list)
    actor_id = models.CharField(max_length=64)
    started_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True)

    class Meta:
        db_table = "import_job"


class StgCustomer(CustomerCols):
    job = models.ForeignKey(ImportJob, on_delete=models.CASCADE)

    class Meta:
        db_table = "stg_customer"
        indexes = [models.Index(fields=["job", "customer_key"], name="stg_customer_job_key_idx")]


class StgLoan(LoanCols):
    job = models.ForeignKey(ImportJob, on_delete=models.CASCADE)

    class Meta:
        db_table = "stg_loan"
        indexes = [models.Index(fields=["job", "loan_key"], name="stg_loan_job_key_idx")]


class StgMonthlySnapshot(SnapshotCols):
    job = models.ForeignKey(ImportJob, on_delete=models.CASCADE)

    class Meta:
        db_table = "stg_monthly_snapshot"
        indexes = [models.Index(fields=["job", "loan_key", "snapshot_month_end"], name="stg_snap_job_key_idx")]


class StgCustomerMonthlySnapshot(CustomerSnapshotCols):
    job = models.ForeignKey(ImportJob, on_delete=models.CASCADE)

    class Meta:
        db_table = "stg_customer_monthly_snapshot"
        indexes = [models.Index(fields=["job", "customer_key", "snapshot_month_end"], name="stg_csnap_job_key_idx")]


class MappingTemplate(models.Model):
    """Saved field-mapping settings for a recurring external file format. Stores column NAMES and options only,
    never data values. Workspace-scoped (FORCE RLS)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=models.PROTECT)
    name = models.CharField(max_length=60)
    config = models.JSONField(default=dict)
    created_by = models.CharField(max_length=64)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "mapping_template"
        constraints = [models.UniqueConstraint(fields=["workspace", "name"], name="mapping_template_ws_name_uniq")]
