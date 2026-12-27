"""Read-only polling. Never retry a charging command."""
import asyncio
from datetime import datetime, timedelta, timezone
import logging
import time

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import ApiError, AuthError
from .model import (active_summary, latest_history, outlet_summary, location_path,
                    parse_location_status, track_connections, suggestion)

_LOGGER = logging.getLogger(__name__)


def utcnow():
    return datetime.now(timezone.utc)


class RetryWindow:
    """Defer failed polling streams independently, without sleeping in the event loop."""
    def __init__(self):
        self.failures = 0
        self.next_try = 0

    def success(self):
        self.failures = 0
        self.next_try = 0

    def fail(self, error):
        self.failures += 1
        delay = min(900, 60 * 2 ** min(4, self.failures - 1))
        self.next_try = time.monotonic() + max(delay, getattr(error, "retry_after", 0))

    def blocked(self):
        return time.monotonic() < self.next_try


class Coordinator(DataUpdateCoordinator):
    def __init__(self, hass, entry, client, outlets, location=None):
        super().__init__(hass, _LOGGER, config_entry=entry, name="EPspot",
                         update_interval=timedelta(seconds=60))
        self.client = client
        self.outlets = outlets
        self.location = location
        self._outlet_cache = {}
        self._history_cache = {}
        self.ledger = None
        self._last_outlets = float("-inf")
        self._last_history = float("-inf")
        self.write_lock = asyncio.Lock()
        self.verification_lock = asyncio.Lock()
        self._poll_lock = asyncio.Lock()
        self.last_start = float("-inf")
        self.last_stops = {}
        self.session_retry = RetryWindow()
        self.garage_retry = RetryWindow()
        self.history_retry = RetryWindow()
        self.garage_started = float("-inf")
        self.diagnostics = {
            "api_status": "starting", "last_update": None, "garage_update": None,
            "response_ms": None, "failures": 0, "monitored": len(outlets),
        }

    def _drop_garage(self):
        self._outlet_cache = {}
        self._last_outlets = self.garage_started = float("-inf")

    async def _garage(self):
        start = time.monotonic()
        if self.garage_retry.blocked():
            self._drop_garage()
            return
        if not self.location and start - self._last_outlets < 300:
            return
        result = {}
        try:
            if self.location:
                body = await self.client.location_status(self.location)
                records = parse_location_status(body, location_path(
                    self.client.provider, self.client.plant, self.location))
                result = {oid: records[oid] for oid in self.outlets if oid in records}
                if len(result) != len(self.outlets):
                    raise ValueError("Incomplete garage response")
                track_connections(result, self._outlet_cache, utcnow(),
                                  time.monotonic() - self._last_outlets)
            else:
                for oid in self.outlets:
                    record = await self.client.outlet(oid)
                    if record.get("outletId") != oid:
                        raise ValueError("Outlet identity mismatch")
                    result[oid] = outlet_summary(record)
        except AuthError:
            raise
        except (ApiError, ValueError) as err:
            self.garage_retry.fail(err)
            self._drop_garage()
            return
        self.garage_retry.success()
        self.garage_started = start
        self._last_outlets = time.monotonic()
        self.diagnostics["garage_update"] = utcnow()
        self._outlet_cache = result

    async def _history(self):
        if self.history_retry.blocked() or time.monotonic() - self._last_history < 900:
            return
        try:
            items = await self.client.history()
            record = latest_history(items)
            if self._history_cache and (not record or all(
                    record.get(k) is None for k in ("cost", "duration", "energy"))):
                raise ValueError("Missing historical charge data")
        except AuthError:
            raise
        except (ApiError, ValueError) as err:
            self.history_retry.fail(err)
            return
        self._history_cache = record
        if self.ledger is not None:
            try:
                await self.ledger.merge(items, utcnow())
            except Exception as err:
                _LOGGER.warning("EPspot statistics unavailable (%s)", type(err).__name__)
                self.history_retry.fail(err)
                return
        self.history_retry.success()
        self._last_history = time.monotonic()

    async def _async_update_data(self):
        async with self._poll_lock:
            try:
                if self.session_retry.blocked():
                    raise UpdateFailed("EPspot polling paused after a read error")
                start = time.monotonic()
                sessions = await self.client.sessions()
                self.diagnostics["response_ms"] = round((time.monotonic() - start) * 1000)
                self.session_retry.success()
                self.diagnostics["last_update"] = utcnow()
                await self._garage()
                await self._history()
                degraded = self.garage_retry.failures or self.history_retry.failures
                self.diagnostics["api_status"] = "degraded" if degraded else "online"
                return {"active": active_summary(sessions), "outlets": self._outlet_cache,
                        "history": self._history_cache,
                        "stats": self.ledger.stats if self.ledger else {}}
            except AuthError as err:
                self._drop_garage()
                self.diagnostics.update(api_status="auth_error", response_ms=None)
                raise ConfigEntryAuthFailed(str(err)) from None
            except ApiError as err:
                self._drop_garage()
                self.session_retry.fail(err)
                self.diagnostics.update(api_status="offline", response_ms=None)
                raise UpdateFailed(str(err)) from None
            finally:
                self.diagnostics["failures"] = max(self.session_retry.failures,
                    self.garage_retry.failures, self.history_retry.failures)

    async def fresh_garage(self):
        """Require a complete map request initiated after this call."""
        if not self.location:
            return False
        start = time.monotonic()
        await self.async_refresh()
        return (self.last_update_success and self.garage_started >= start
                and time.monotonic() - self.garage_started <= 60
                and bool(self._outlet_cache))

    async def check_connection(self, event_time):
        if not await self.fresh_garage():
            return {"candidate": {}, "reason": "unavailable"}
        if self.data["active"]["count"] != 0:
            return {"candidate": {}, "reason": "session_open"}
        pick = suggestion(self._outlet_cache, self.outlets, event_time, utcnow())
        return {"candidate": pick, "reason": "single_recent" if pick else "manual"}

    def invalidate_caches(self):
        # Break continuity after writes, even when the response was lost.
        self._drop_garage()
        self._last_history = float("-inf")
