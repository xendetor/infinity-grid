"""Stable Kraken references derived solely from durable submission keys."""
import json
from uuid import NAMESPACE_URL, uuid5


def trailing_client_order_id(side: str, userref: int, source_txid: str) -> str:
    key = json.dumps(["infinity-grid-native-trailing-v1", side, userref, source_txid])
    return uuid5(NAMESPACE_URL, key).hex
