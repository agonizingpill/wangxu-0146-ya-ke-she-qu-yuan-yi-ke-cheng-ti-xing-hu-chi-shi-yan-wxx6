"""Receipt-batch compatibility module.

The canonical implementation is :mod:`domain.receipts` (one row per signed
household receipt, grouped into consecutive ten-household batches). This
module re-exports its public surface so callers using the ``receipt_batches``
name see the same commands and semantics.
"""
from domain.receipts import (  # noqa: F401
    ALIASES,
    BATCH_SIZE,
    FUSE_MIN_DELIVERED,
    FUSE_MIN_DISTURBED,
    FUSE_RATE,
    FIELDS,
    MEMORY_BUDGET_BYTES,
    TABLE,
    WINDOW_MINUTES,
    browse,
    build_report,
    current,
    dispatch_decision,
    disturbance_status,
    evaluate,
    fused_for_trial,
    ingest_batch,
    materialize,
    reconcile,
    receipt_fused,
    register,
    remember,
    resolve_numbering,
    revise,
    revisions,
    values_for,
    withdraw,
)
