"""Offline behavior checks, with only the HA base coordinator stubbed."""
import asyncio
from datetime import datetime, timedelta, timezone
import pathlib
import sys
import types
import unittest
from unittest.mock import AsyncMock, patch


class Failed(Exception):
    pass


class FakeBase:
    def __init__(self, *args, **kwargs):
        self.last_update_success = True
        self.data = {}

    async def async_refresh(self):
        try:
            self.data = await self._async_update_data()
            self.last_update_success = True
        except Failed:
            self.last_update_success = False

    async def async_request_refresh(self):
        await self.async_refresh()


folder = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "epspot"
pkg = types.ModuleType("offline_epspot")
pkg.__path__ = [str(folder)]
fake = {"offline_epspot": pkg, "homeassistant.exceptions": types.SimpleNamespace(
    ConfigEntryAuthFailed=Failed), "homeassistant.helpers.update_coordinator":
    types.SimpleNamespace(DataUpdateCoordinator=FakeBase, UpdateFailed=Failed)}
with patch.dict(sys.modules, fake):
    from offline_epspot.coordinator import Coordinator, RetryWindow
    from offline_epspot.controls import perform_action
    from offline_epspot.api import ApiError, AuthError
    from offline_epspot.model import active_summary, location_path


def now():
    return datetime.now(timezone.utc)


def oid(i):
    return f"000-000-{i:03}"


def garage(*inserted):
    return {"items": [{"locationIdPath": location_path("provider", "plant", "location"),
                       "status": [{"outletId": oid(i), "status":
                                "STATUS_INSERTED" if i in inserted else
                                "STATUS_CONTACT_LOST" if i == 3 else "STATUS_AVAILABLE"}
                                  for i in range(1, 19)]}]}


class Stability(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.api = types.SimpleNamespace(
            username="example", provider="provider", plant="plant",
            sessions=AsyncMock(return_value=[]),
            history=AsyncMock(return_value=[{"endTime": now().isoformat(), "totalEnergy": 1234000}]),
            location_status=AsyncMock(return_value=garage()),
            outlet=AsyncMock(return_value={"outletId": oid(18), "plugInserted": True,
                             "status": "STATUS_AVAILABLE", "statusTime": now().isoformat(),
                             "moduleRequest": {"_locationRef": "location", "_outletName": "K2 P 018"}}),
            start=AsyncMock(return_value={"id": 123, "outletId": oid(18)}),
            stop=AsyncMock(return_value={"id": 123, "status": "ENDED"}))
        self.c = Coordinator(None, None, self.api, {oid(i):f"P{i:03}" for i in range(1,19)}, "location")
        self.own = {"id": 123, "outletId": oid(18), "status":"ACTIVE", "userRef":"example",
                    "providerRef":"provider", "allowManualStop":True}

    async def scan(self, *inserted, event=None):
        self.api.location_status.return_value = garage(*inserted)
        return (await self.c.check_connection(event or now()))["candidate"]

    async def start(self, key=None):
        await perform_action(self.c, "start_charging", oid(18), key)

    async def stop(self):
        await perform_action(self.c, "stop_charging", oid(18))

    async def test_old_p011_then_p018(self):
        self.assertFalse(await self.scan(11))
        self.assertFalse(await self.scan(11))
        self.assertFalse(await self.scan(11, 18))
        self.api.start.assert_not_awaited()

    async def test_unique_new_and_continuous(self):
        await self.scan()
        pick = await self.scan(18)
        self.assertEqual(pick["label"], "P018")
        self.assertEqual(await self.scan(18), pick)
        self.api.start.assert_not_awaited()
        await self.start(pick["connection_id"])
        self.api.start.assert_awaited_once_with(oid(18))

    async def test_delayed_kia_and_old_event(self):
        await self.scan()
        self.assertTrue(await self.scan(18))
        self.assertTrue(await self.scan(18, event=now()-timedelta(seconds=30)))
        self.assertFalse(await self.scan(18, event=now()-timedelta(seconds=155)))
        self.c._outlet_cache[oid(18)]["connected_seen_at"] = (now()-timedelta(seconds=100)).isoformat()
        self.assertFalse(await self.scan(18))

    async def test_reinsert_disarms_old_notification(self):
        await self.scan()
        key = (await self.scan(18))["connection_id"]
        await self.scan()
        self.assertNotEqual(key, (await self.scan(18))["connection_id"])
        with self.assertRaises(ValueError):
            await self.start(key)
        self.api.start.assert_not_awaited()

    async def test_second_cable_during_notification(self):
        await self.scan()
        key = (await self.scan(18))["connection_id"]
        self.api.location_status.return_value = garage(18, 11)
        with self.assertRaises(ValueError):
            await self.start(key)
        self.api.start.assert_not_awaited()

    async def test_immediate_stop_and_double_taps(self):
        await self.start()
        self.api.sessions.return_value = [self.own]
        await self.stop()
        with self.assertRaises(ValueError):
            await self.stop()
        self.api.sessions.return_value = []
        with self.assertRaises(ValueError):
            await self.start()
        self.api.stop.assert_awaited_once_with("123")
        self.api.start.assert_awaited_once()

    async def test_concurrent_starts(self):
        result = await asyncio.gather(self.start(), self.start(), return_exceptions=True)
        self.assertEqual(sum(isinstance(r, ValueError) for r in result), 1)
        self.api.start.assert_awaited_once()

    async def test_timeout_and_duplicate(self):
        self.api.start.side_effect = ApiError("timeout")
        with self.assertRaises(ApiError):
            await self.start()
        with self.assertRaises(ValueError):
            await self.start()
        self.api.start.assert_awaited_once()
        self.api.sessions.return_value = [self.own]
        await self.stop()
        self.api.stop.assert_awaited_once()

    async def test_foreign_or_invalid_session(self):
        for bad in ({"userRef":"other"}, {"status":None}, {"sessionType":"OTHER"}):
            self.api.sessions.return_value = [{**self.own, **bad}]
            with self.assertRaises(ValueError):
                await self.stop()
        self.api.stop.assert_not_awaited()

    async def test_failed_map_erases_continuity(self):
        await self.scan()
        key = (await self.scan(18))["connection_id"]
        self.api.location_status.side_effect = ApiError("timeout")
        with self.assertRaises(ValueError):
            await self.start(key)
        self.api.start.assert_not_awaited()
        self.assertEqual(self.c.data["outlets"], {})
        self.assertEqual(self.c.diagnostics["api_status"], "degraded")
        self.api.location_status.side_effect = None
        self.c.garage_retry.next_try = 0
        self.assertFalse(await self.scan(18))
        self.assertEqual(self.c.diagnostics["api_status"], "online")

    async def test_history_survives_error_and_invalid_timestamp(self):
        await self.scan()
        for error in [ApiError("timeout"), [{"endTime":"bad"}]]:
            self.c._last_history = float("-inf")
            self.c.history_retry.next_try = 0
            self.api.history.side_effect = [error]
            await self.scan()
            self.assertEqual(self.c.data["history"]["energy"], 1.234)
            self.assertEqual(self.c.diagnostics["api_status"], "degraded")

    async def test_session_outage(self):
        await self.scan()
        self.api.sessions.side_effect = ApiError("timeout")
        self.assertFalse(await self.scan(18))
        self.assertEqual(self.c.diagnostics["api_status"], "offline")
        self.assertFalse(self.c.last_update_success)
        self.api.sessions.side_effect = None
        self.assertFalse(await self.scan(18))
        self.assertEqual(self.api.sessions.await_count, 2)
        self.c.session_retry.next_try = 0
        self.assertFalse(await self.scan(18))
        self.assertEqual(self.c.diagnostics["failures"], 0)

    async def test_auth_failure(self):
        self.api.sessions.side_effect = AuthError("rejected")
        self.assertFalse(await self.scan())
        self.assertEqual(self.c.diagnostics["api_status"], "auth_error")

    async def test_gap_and_incomplete_response(self):
        await self.scan()
        self.c._last_outlets -= 130
        self.assertFalse(await self.scan(18))
        self.api.location_status.return_value["items"][0]["status"].pop(0)
        self.assertFalse(await self.c.fresh_garage())

    def test_bad_nested_types(self):
        for bad in ({"moduleRequest": "err"}, {"moduleRequest":{"info":"err"}},
                    {"tariff": "err"}, {"status": []}, {"totalEnergy": 10**400}):
            got = active_summary([bad])
            self.assertIsNone(got["power"])
            self.assertIsNone(got["tariff"])
            self.assertNotEqual(got["status"], "IDLE")

    def test_backoff(self):
        w = RetryWindow()
        with patch("time.monotonic", return_value=100):
            for delay in [60,120,240,480,900,900]:
                w.fail(ApiError("timeout"))
                self.assertEqual(w.next_try, 100 + delay)
            w.fail(ApiError("rate", 1200))
            self.assertEqual(w.next_try, 1300)
            w.success()
            self.assertFalse(w.blocked())
