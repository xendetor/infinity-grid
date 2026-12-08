"""One-shot Kraken Spot preflight. Does not import or start the bot."""

import base64
import hashlib
import hmac
import json
import os
import re
import sys
import time
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

HOST = 'https://<scrubbed-url-domain>'
PUBLIC = frozenset({'SystemStatus', 'AssetPairs', 'Ticker'})
PRIVATE = frozenset({'GetApiKeyInfo', 'BalanceEx', 'OpenOrders', 'ClosedOrders'})
READ_SCOPES = frozenset({'query-funds', 'query-open-trades', 'query-closed-trades'})


class PreflightError(Exception):
    """Safe to report without any account data."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class KrakenReadOnly:
    def __init__(self, key, encoded_secret):
        if not key or not encoded_secret or key == 'API Public Key':
            raise PreflightError('A dedicated read-only API key is required.')
        try:
            self._secret = base64.b64decode(encoded_secret, validate=True)
        except ValueError:
            raise PreflightError('Invalid API secret format.') from None
        if not self._secret:
            raise PreflightError('Missing API secret.')
        self._key = key
        self._opener = build_opener(NoRedirect())
        self._last_nonce = 0
        self._verified = False

    def _request(self, endpoint, parameters=None):
        params = dict(parameters or {})
        headers = {}
        data = None
        if endpoint in PUBLIC:
            path = f'/0/public/{endpoint}'
            if params:
                path += '?' + urlencode(params)
        elif endpoint in PRIVATE:
            if endpoint != 'GetApiKeyInfo' and not self._verified:
                raise PreflightError('Verify the read-only key before querying account data.')
            path = f'/0/private/{endpoint}'
            self._last_nonce = max(self._last_nonce + 1, time.time_ns() // 1_000_000)
            nonce = str(self._last_nonce)
            data = urlencode({**params, 'nonce': nonce}).encode()
            digest = hashlib.sha256(nonce.encode() + data).digest()
            signature = hmac.new(self._secret, path.encode() + digest, hashlib.sha512).digest()
            headers = {'API-Key': self._key, 'API-Sign': base64.b64encode(signature).decode('ascii'),
                       'Content-Type': 'application/x-www-form-urlencoded'}
        else:
            raise PreflightError('Endpoint not on the read-only allowlist.')
        try:
            with self._opener.open(Request(HOST + path, data=data, headers=headers), timeout=12) as result:
                payload = json.loads(result.read(4_000_001))
        except (OSError, ValueError):
            raise PreflightError(f'{endpoint}: transport or response error.') from None
        if (not isinstance(payload, dict) or payload.get('error') != []
                or not isinstance(payload.get('result'), dict)):
            raise PreflightError(f'{endpoint}: unsuccessful Kraken response.')
        return payload['result']

    def verify_key(self):
        self._verified = False
        permissions = self._request('GetApiKeyInfo').get('permissions')
        if (not isinstance(permissions, list) or not all(isinstance(p, str) for p in permissions)
                or set(permissions) != READ_SCOPES):
            raise PreflightError('Unexpected key permissions; configure only the three required read scopes.')
        self._verified = True


def run_checks(api, base, quote):
    if not all(re.fullmatch(r'[A-Z0-9]{2,12}', s) for s in (base, quote)) or base == quote:
        raise PreflightError('Invalid trading pair configuration.')
    api.verify_key()
    if api._request('SystemStatus').get('status') != 'online':
        raise PreflightError('Kraken Spot is not online.')
    symbol = ('XBT' if base == 'BTC' else base) + quote
    pairs = api._request('AssetPairs', {'pair': symbol})
    pair = next((p for p in pairs.values() if isinstance(p, dict) and p.get('altname') == symbol), None)
    if pair is None or pair.get('status') != 'online' or not pair.get('ordermin') or not isinstance(pair.get('lot_decimals'), int):
        raise PreflightError('Pair is not online or Kraken lot constraints are unavailable.')
    ticker = api._request('Ticker', {'pair': symbol})
    if not ticker:
        raise PreflightError('No ticker received for the configured pair.')
    api._request('BalanceEx')
    # Exercise the exact client-ID shape used by recovery, without creating an order.
    probe = uuid4().hex
    for endpoint, field in (('OpenOrders', 'open'), ('ClosedOrders', 'closed')):
        result = api._request(endpoint, {'cl_ord_id': probe})
        if result.get(field) != {} or (field == 'closed' and result.get('count', 0) != 0):
            raise PreflightError(f'{endpoint}: unexpected result for the absent client order ID.')
    return symbol


def main():
    try:
        api = KrakenReadOnly(os.environ.get('INFINITY_GRID_API_PUBLIC_KEY'),
                             os.environ.get('INFINITY_GRID_API_SECRET_KEY'))
        symbol = run_checks(api, os.environ.get('INFINITY_GRID_RUN_BASE_CURRENCY', ''),
                            os.environ.get('INFINITY_GRID_RUN_QUOTE_CURRENCY', ''))
    except PreflightError as exc:
        print(f'NO-GO: {exc}', file=sys.stderr)
        return 1
    print(f'READ-ONLY PASS: {symbol}, market data, balance and empty client-ID lookups.')
    print('Not verified: positive order recovery or actual order execution. Trading stays locked.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
