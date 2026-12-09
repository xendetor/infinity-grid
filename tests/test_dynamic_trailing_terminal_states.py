"""Pure, offline regression coverage for non-successful Kraken sell outcomes."""
from decimal import Decimal

import pytest

from infinity_grid.strategies.trailing_execution import SellIntent, SellPhase


def fresh():
    return SellIntent("buy-1", "dynamic-trailing:buy-1", Decimal("1"))


def test_definitive_rejection_is_terminal():
    rejected = fresh().trigger().begin_submission().reject_submission()
    assert rejected.phase is SellPhase.REJECTED
    assert not rejected.may_submit
    with pytest.raises(ValueError):
        rejected.begin_submission()


def test_timeout_remains_unknown_and_not_retryable():
    uncertain = fresh().trigger().begin_submission().submission_uncertain()
    assert uncertain.phase is SellPhase.UNKNOWN
    assert not uncertain.may_submit
    assert uncertain.confirm_order("kraken-1").phase is SellPhase.OPEN


@pytest.mark.parametrize("terminal", [SellPhase.CANCELED, SellPhase.EXPIRED])
def test_terminal_partial_execution_is_preserved(terminal):
    open_order = fresh().trigger().begin_submission().confirm_order("kraken-1")
    partial = open_order.reconcile_fill(Decimal("0.4"))
    stopped = partial.reconcile_terminal(terminal, Decimal("0.6"))
    assert stopped.executed_volume == Decimal("0.6")
    assert stopped.phase is terminal
    assert not stopped.may_submit
    with pytest.raises(ValueError):
        stopped.reconcile_fill(Decimal("1"))


def test_canceled_full_fill_is_not_mislabeled():
    order = fresh().trigger().begin_submission().confirm_order("kraken-1")
    with pytest.raises(ValueError):
        order.reconcile_terminal(SellPhase.CANCELED, Decimal("1"))


def test_decreasing_partial_volume_is_rejected():
    order = fresh().trigger().begin_submission().confirm_order("kraken-1")
    partial = order.reconcile_fill(Decimal("0.5"))
    with pytest.raises(ValueError):
        partial.reconcile_terminal(SellPhase.EXPIRED, Decimal("0.4"))
