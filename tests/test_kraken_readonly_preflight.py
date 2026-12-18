"""Exercise the no-write preflight without a network or Kraken credentials."""

import json
import runpy
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

module = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts/kraken_readonly_preflight.py'))
KrakenReadOnly = module['KrakenReadOnly']
PreflightError = module['PreflightError']


class FakeTransport:
    def __init__(self, permissions, unexpected_orders=False):
        self.calls = []
        self.responses = {
            'GetApiKeyInfo': {'permissions': permissions},
            'SystemStatus': {'status': 'online'},
            'AssetPairs': {'XXBTZUSD': {'altname': 'XBTUSD', 'status': 'online', 'ordermin': '0.0001', 'lot_decimals': 8}},
            'Ticker': {'XXBTZUSD': {'c': ['50000']}},
            'BalanceEx': {},
            'OpenOrders': {'open': {'unexpected': {}} if unexpected_orders else {}},
            'ClosedOrders': {'closed': {}, 'count': 0},
        }

    def open(self, request, timeout):
        url = urlsplit(request.full_url)
        assert url.netloc == 'api.kraken.com'
        self.calls.append(request)
        return BytesIO(json.dumps({'error': [], 'result': self.responses[url.path.rsplit('/', 1)[-1]]}).encode())


def client(extra=(), unexpected_orders=False):
    api = KrakenReadOnly('offline-unit-test', 'dGVzdA==')
    transport = FakeTransport(sorted(module['READ_SCOPES']) + list(extra), unexpected_orders)
    api._opener = transport
    return api, transport.calls


def test_readonly_success_uses_only_allowed_endpoints():
    api, calls = client()
    assert module['run_checks'](api, 'BTC', 'USD') == 'XBTUSD'
    assert [urlsplit(r.full_url).path.rsplit('/', 1)[-1] for r in calls] == [
        'GetApiKeyInfo', 'SystemStatus', 'AssetPairs', 'Ticker', 'BalanceEx', 'OpenOrders', 'ClosedOrders',
    ]
    assert all(r.get_header('Api-key') is None for r in calls[1:4])
    assert parse_qs(calls[-2].data.decode())['cl_ord_id'] == parse_qs(calls[-1].data.decode())['cl_ord_id']


@pytest.mark.parametrize('permission', ['modify-trades', 'close-trades', 'withdraw-funds', 'unknown'])
def test_extra_permission_is_rejected_before_account_reads(permission):
    api, calls = client([permission])
    with pytest.raises(PreflightError, match='permissions'):
        module['run_checks'](api, 'BTC', 'USD')
    assert len(calls) == 1


def test_mutations_are_blocked_even_after_key_verification():
    api, calls = client()
    api.verify_key()
    for endpoint in ('AddOrder', 'CancelOrder', 'AmendOrder'):
        with pytest.raises(PreflightError, match='allowlist'):
            api._request(endpoint)
    assert len(calls) == 1


def test_nonempty_negative_lookup_is_no_go():
    api, _ = client(unexpected_orders=True)
    with pytest.raises(PreflightError, match='OpenOrders'):
        module['run_checks'](api, 'BTC', 'USD')
