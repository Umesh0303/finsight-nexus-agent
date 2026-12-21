"""Implementation-ready Phase 18.1 contracts for ATLAS live aggregate functions.

Defines strict input/output schemas, aggregation rules, authorization, and
read-only transaction requirements for ``merchant_metrics`` and
``customer_segments`` without implementing or executing Supabase SQL.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class MerchantMetricsQuery(BaseModel):
    """Input contract for the future read-only ``gw_get_merchant_analytics`` function."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    category: str | None = Field(default=None, min_length=1, max_length=64)
    merchant_city: str | None = Field(default=None, min_length=1, max_length=64)
    start_date: date | None = None
    end_date: date | None = None
    limit: int = Field(default=50, ge=1, le=200)

    @model_validator(mode="after")
    def _validate_date_range(self) -> MerchantMetricsQuery:
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("start_date must not exceed end_date.")
        return self


class MerchantMetricRow(BaseModel):
    """Non-PII output row contract for ``merchant_metrics``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    merchant_id: str = Field(..., min_length=1, max_length=64)
    merchant_name: str = Field(..., min_length=1, max_length=128)
    category: str = Field(..., min_length=1, max_length=64)
    total_volume: Decimal = Field(..., ge=Decimal("0"))
    tx_count: int = Field(..., ge=0)


class CustomerSegmentsQuery(BaseModel):
    """Input contract for the future read-only ``gw_get_customer_segments`` function."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    segment_name: str | None = Field(default=None, min_length=1, max_length=64)
    start_date: date | None = None
    end_date: date | None = None
    min_cohort_size: int = Field(default=5, ge=5, le=1000)

    @model_validator(mode="after")
    def _validate_date_range(self) -> CustomerSegmentsQuery:
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("start_date must not exceed end_date.")
        return self


class CustomerSegmentRow(BaseModel):
    """Non-PII cohort output row contract for ``customer_segments`` (k-anonymized)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    segment_name: str = Field(..., min_length=1, max_length=64)
    customer_count: int = Field(..., ge=5)
    avg_spend: Decimal = Field(..., ge=Decimal("0"))


ATLAS_AGGREGATE_CONTRACT_METADATA: dict[str, dict[str, object]] = {
    "merchant_metrics": {
        "permitted_roles": ("admin", "business_analyst"),
        "transaction_mode": "READ ONLY",
        "empty_result_behavior": "Return empty list [] with limitation note; never invent rows.",
        "pii_allowed": False,
        "source_tables": ("public.merchants", "public.transactions"),
    },
    "customer_segments": {
        "permitted_roles": ("admin", "business_analyst"),
        "transaction_mode": "READ ONLY",
        "empty_result_behavior": "Return empty list [] with limitation note; never invent rows.",
        "pii_allowed": False,
        "k_anonymity_min_customers": 5,
        "source_tables": ("public.customers", "public.transactions"),
    },
}

AtlasExecutionMode = Literal["synthetic_fixture", "approved_live_aggregate"]
