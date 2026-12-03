"""Constants for the Ecoforest Modbus integration."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "ecoforest_modbus"

CONF_UNIT_ID = "unit_id"

DEFAULT_PORT = 502
DEFAULT_UNIT_ID = 17
"""The Modbus address the controller has from the factory."""

SCAN_INTERVAL = timedelta(seconds=5)
"""Often, so automations see a change within seconds.

One round is six requests and takes under a second, so the controller has
plenty of time in between. Only values that changed are written to Home
Assistant.
"""
