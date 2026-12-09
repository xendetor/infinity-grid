from dataclasses import replace
from decimal import Decimal
import pytest
from infinity_grid.strategies.trailing_execution import SellIntent, SellPhase


def new():
    return SellIntent('buy-1', 'trailing-buy-1', Decimal('0.01'))


def test_full_lifecycle():
    intent = new().trigger()
    assert intent.may_submit
    intent = intent.begin_submission()
    assert not intent.may_submit
    intent = intent.confirm_order('sell-1')
    intent = intent.reconcile_fill(Decimal('0.004'))
    assert intent.phase is SellPhase.PARTIALLY_FILLED
    intent = intent.reconcile_fill(Decimal('0.01'))
    assert intent.phase is SellPhase.FILLED
    assert not intent.may_submit


def test_ambiguous_submission_fails_closed_after_restart():
    intent = new().trigger().begin_submission().submission_uncertain()
    restored = replace(intent)
    assert not restored.may_submit
    with pytest.raises(ValueError):
        restored.begin_submission()
    assert restored.confirm_order('found-on-exchange').phase is SellPhase.OPEN


def test_duplicate_trigger_is_idempotent():
    intent = new().trigger()
    assert intent.trigger() == intent


@pytest.mark.parametrize('value', ['NaN', 'Infinity', '-1', '0'])
def test_bad_volume_rejected(value):
    with pytest.raises(ValueError):
        SellIntent('buy-1', 'ref', Decimal(value))


def test_decreasing_fill_rejected():
    intent = new().trigger().begin_submission().confirm_order('sell-1')
    intent = intent.reconcile_fill(Decimal('0.005'))
    with pytest.raises(ValueError):
        intent.reconcile_fill(Decimal('0.004'))
