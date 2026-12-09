"""Singular alias for :mod:`domain.receipt_batches` / :mod:`domain.receipts`."""
from domain.receipt_batches import *  # noqa: F401,F403
from domain.receipt_batches import (  # noqa: F401
    browse,
    build_report,
    current,
    dispatch_decision,
    disturbance_status,
    evaluate,
    ingest_batch,
    reconcile,
    register,
    revise,
    revisions,
    withdraw,
)
