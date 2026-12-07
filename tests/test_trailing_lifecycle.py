"""End-to-end state-machine simulation without exchange side effects.

This validates the internal transitions only. It is not a Kraken integration test.
"""
from dataclasses import replace
from decimal import Decimal

from infinity_grid.strategies.trailing_coordinator import TrailingPosition
from infinity_grid.strategies.trailing_execution import SellIntent, SellPhase
from infinity_grid.strategies.trailing_state import TrailingState


def test_buy_activation_peak_market_intent_partial_fill_and_completion():
    position = TrailingPosition(
        TrailingState('buy-fill-123', Decimal('50000'), Decimal('4'), Decimal('0.5')),
        SellIntent('buy-fill-123', 'trail-buy-fill-123', Decimal('0.01')),
    )
    for price in ('51000', '51999', '52000', '53000', '54000', '53731'):
        position, triggered = position.observe(Decimal(price))
        assert not triggered
    assert position.trailing.peak == Decimal('54000')
    assert position.trailing.trigger_price == Decimal('53730.000')

    # Simulate persistence and a restart before the trigger.
    position = replace(position, trailing=replace(position.trailing), sell=replace(position.sell))
    position, triggered = position.observe(Decimal('53730'))
    assert triggered
    assert position.sell.phase is SellPhase.TRIGGERED
    assert position.trailing.sell_pending

    # A caller must persist SUBMITTING before touching the exchange.
    submitting = replace(position, sell=position.sell.begin_submission())
    # A timeout is ambiguous, never automatically retry the market order.
    uncertain = replace(submitting, sell=submitting.sell.submission_uncertain())
    uncertain = replace(uncertain, sell=replace(uncertain.sell))
    assert not uncertain.sell.may_submit
    uncertain, duplicate = uncertain.observe(Decimal('53000'))
    assert not duplicate

    # After reconciling the exchange reference, handle cumulative fills.
    confirmed = replace(uncertain, sell=uncertain.sell.confirm_order('sell-456'))
    partial = replace(confirmed, sell=confirmed.sell.reconcile_fill(Decimal('0.004')))
    assert partial.sell.phase is SellPhase.PARTIALLY_FILLED
    completed = replace(partial, sell=partial.sell.reconcile_fill(Decimal('0.01')))
    assert completed.sell.phase is SellPhase.FILLED
    assert completed.sell.executed_volume == Decimal('0.01')
    assert not completed.sell.may_submit
