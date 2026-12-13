"""Builds the fan-out object the broadcast and events-relay handlers share (settings -> clients -> store)."""

from __future__ import annotations

from realtime import clients
from realtime.config import fanout_settings
from realtime.connections import ConnectionStore
from realtime.fanout import Fanout


def build_fanout() -> Fanout:
    settings = fanout_settings()
    store = ConnectionStore(clients.dynamodb(), settings.connections_table, settings.connection_ttl_s)
    return Fanout(clients.management_api(settings.ws_endpoint), store, settings.send_threads)
