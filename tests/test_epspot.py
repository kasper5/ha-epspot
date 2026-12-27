import sys
import pathlib
import unittest
from datetime import datetime, timezone, timedelta

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "epspot"))
from api import Client, ApiError
from model import (parse_outlets, validate_start, find_stop_session, active_summary,
                   latest_history, recent_status, location_path, parse_location_status,
                   verify_outlet_location_and_name, outlet_overview)

NOW = datetime(2026, 12, 26, 13, 30, tzinfo=timezone.utc)
OUTLET = "000-000-001"
USER = "test@example.invalid"
PROVIDER = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
PLANT = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
LOCATION = "cccccccc-cccc-cccc-cccc-cccccccccccc"
STATUS = {"outletId": OUTLET, "status": "STATUS_AVAILABLE", "plugInserted": True,
          "statusTime": (NOW - timedelta(seconds=10)).isoformat()}


class ModelTests(unittest.TestCase):
    def test_outlet_config(self):
        self.assertEqual(parse_outlets("P001=000-000-001\nP002=000-000-002"),
                         {"000-000-001": "P001", "000-000-002": "P002"})
        for value in ("", "P1=wrong", "P1=000-000-001,P2=000-000-001", "P1=000-000-001,P1=000-000-002"):
            with self.assertRaises(ValueError):
                parse_outlets(value)

    def test_start_guard(self):
        validate_start([], STATUS, OUTLET, NOW)
        for items, record in [
            ([{"status": "ACTIVE"}], STATUS),
            ([{"status": "WAITING_FOR_ACTIVATION"}], STATUS),
            ([{}], STATUS),
            ([], {**STATUS, "outletId": "000-000-002"}),
            ([], {**STATUS, "status": "STATUS_BUSY"}),
            ([], {**STATUS, "plugInserted": False}),
            ([], {**STATUS, "statusTime": (NOW-timedelta(minutes=6)).isoformat()}),
            ([], {**STATUS, "statusTime": "invalid"}),
        ]:
            with self.assertRaises(ValueError):
                validate_start(items, record, OUTLET, NOW)

    def test_stop_guard(self):
        session = {"status": "ACTIVE", "id": 123, "outletId": OUTLET,
                   "userRef": USER, "providerRef": PROVIDER, "allowManualStop": True}
        self.assertEqual(find_stop_session([session], USER, PROVIDER, OUTLET), "123")
        for changed in ({"userRef": "other@example.invalid"}, {"providerRef": "wrong"},
                        {"allowManualStop": False}, {"id": "../stop"}, {"status": "ENDED"},
                        {"outletId": "000-000-002"}):
            with self.assertRaises(ValueError):
                find_stop_session([{**session, **changed}], USER, PROVIDER, OUTLET)
        with self.assertRaises(ValueError):
            find_stop_session([session, session], USER, PROVIDER, OUTLET)

    def test_model_conversion(self):
        s = {"status": "ACTIVE", "outletId": OUTLET, "id": 123, "totalEnergy": 1931402,
             "debitedCostSum": 6.759907, "duration": 1203, "tariff": {"feeKwh": 3.5},
             "moduleRequest": {"info": {"power": 6019780}}, "notificationToken": "synthetic-secret"}
        result = active_summary([s])
        self.assertAlmostEqual(result["energy"], 1.931402)
        self.assertAlmostEqual(result["power"], 6.01978)
        self.assertNotIn("notificationToken", result)
        self.assertEqual(active_summary([]), {"status": "IDLE", "power": 0, "count": 0})
        self.assertEqual(active_summary([s, s])["status"], "MULTIPLE_SESSIONS")
        self.assertIsNone(active_summary([{**s, "totalEnergy": None}])["energy"])

    def test_latest_history(self):
        first = {"endTime": "2026-12-25T10:00:00Z", "totalEnergy": 1000000, "debitedCostSum": 3.5}
        second = {"endTime": "2026-12-26T10:00:00Z", "totalEnergy": 3000000, "debitedCostSum": 10.5}
        self.assertEqual(latest_history([second, first])["energy"], 3.0)

    def test_outlet_config_expansion(self):
        text = "\n".join(f"P{i:03}=000-000-{i:03}" for i in range(1, 19))
        self.assertEqual(len(parse_outlets(text)), 18)
        with self.assertRaises(ValueError):
            parse_outlets("\n".join(f"P{i:03}=000-000-{i:03}" for i in range(1, 32)))

    def test_location_status_is_scoped_and_normalized(self):
        path = location_path(PROVIDER, PLANT, LOCATION)
        other = location_path(PROVIDER, PLANT, "other")
        status = ["STATUS_AVAILABLE", "STATUS_INSERTED", "STATUS_SESSION_ONGOING",
                  "STATUS_CONTACT_LOST", "STATUS_SOMETHING_NEW"]
        body = {"items": [
            {"locationIdPath": other, "status": [
                {"outletId": "000-000-002", "status": "STATUS_SESSION_ONGOING"},
            ]},
            {"locationIdPath": path, "status": [
                {"outletId": f"000-000-{i:03}", "status": raw}
                for i, raw in enumerate(status, 1)
            ]},
        ]}
        got = parse_location_status(body, path)
        self.assertEqual(got["000-000-001"]["plugged"], False)
        self.assertEqual(got["000-000-002"]["plugged"], True)
        self.assertEqual(got["000-000-002"]["status"], "STATUS_AVAILABLE")
        self.assertEqual(got["000-000-002"]["raw_status"], "STATUS_INSERTED")
        self.assertIsNone(got["000-000-002"]["status_time"])
        self.assertEqual(got["000-000-003"]["status"], "STATUS_BUSY")
        self.assertIsNone(got["000-000-003"]["plugged"])
        self.assertIsNone(got["000-000-004"]["plugged"])
        self.assertIsNone(got["000-000-005"]["plugged"])
        overview = outlet_overview({"000-000-002":"P002","000-000-004":"P004",
                                    "000-000-099":"P099"}, got)
        self.assertEqual([x["label"] for x in overview], ["P002", "P004", "P099"])
        self.assertEqual([x["ready"] for x in overview], [True, False, False])
        self.assertIsNone(overview[2]["status"])
        for bad in ({"items": []}, {"items": [body["items"][1]]*2},
                    {"items": [{"locationIdPath":path,"status":[
                        {"outletId":"000-000-001","status":"STATUS_AVAILABLE"}]*2}]}):
            with self.assertRaises(ValueError):
                parse_location_status(bad,path)

    def test_location_and_name_guard(self):
        rec = {**STATUS, "moduleRequest": {"_locationRef": LOCATION, "_outletName": "Garage K2 P 018"}}
        verify_outlet_location_and_name(rec, LOCATION, "P018")
        verify_outlet_location_and_name(rec, LOCATION, "Garage K2 P 018")
        for record,label,loc in [
            (rec, "P017", LOCATION), (rec, "P018", "wrong"),
            ({**rec,"moduleRequest":{}}, "P018", LOCATION),
            ({**rec,"moduleRequest":{"_locationRef":LOCATION,"_outletName":"Another station"}},
             "P018", LOCATION),
        ]:
            with self.assertRaises(ValueError):
                verify_outlet_location_and_name(record,loc,label)


class FakeResponse:
    def __init__(self, status, body):
        self.status, self.body = status, body
    async def __aenter__(self):
        return self
    async def __aexit__(self, *exc):
        return None
    async def json(self):
        return self.body


class FakeSession:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []
    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return FakeResponse(*self.responses.pop(0))


class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_login_read_and_reauth(self):
        http = FakeSession((200, {"token": "token1"}), (401, {}),
                           (200, {"token": "token2"}), (200, {"items": []}))
        c = Client(http, USER, "test-password", PROVIDER, PLANT)
        self.assertEqual(await c.sessions(), [])
        self.assertEqual([x[0] for x in http.calls], ["POST","GET","POST","GET"])
        self.assertTrue(http.calls[1][1].endswith("/user/test@example.invalid/sessionsv2"))
        self.assertEqual(http.calls[3][2]["headers"]["Authorization"], "Bearer token2")
        self.assertTrue(all(not call[2]["allow_redirects"] for call in http.calls))

    async def test_paid_start_no_retries(self):
        http = FakeSession((200, {"token":"token1"}), (503, {}))
        c = Client(http, USER, "test-password", PROVIDER, PLANT)
        await c.login()
        with self.assertRaises(ApiError):
            await c.start(OUTLET)
        self.assertEqual(len(http.calls), 2)
        self.assertTrue(http.calls[1][1].endswith("/session/start"))
        self.assertIsNone(http.calls[1][2]["json"]["paymentMethod"])
        self.assertNotIn("notificationToken", http.calls[1][2]["json"])

    async def test_stop_no_payload_or_retry(self):
        http = FakeSession((200, {"token":"token1"}), (401, {}))
        c = Client(http, USER, "test-password", PROVIDER, PLANT)
        await c.login()
        with self.assertRaises(ApiError):
            await c.stop("123")
        self.assertEqual(len(http.calls), 2)
        self.assertTrue(http.calls[1][1].endswith("/session/123/stop"))
        self.assertNotIn("json", http.calls[1][2])

    async def test_bulk_read_and_reauth(self):
        path = location_path(PROVIDER, PLANT, LOCATION)
        body = {"items": [{"locationIdPath":path,"status":[]}]}
        http = FakeSession((200, {"token":"token1"}), (401, {}),
                           (200, {"token":"token2"}), (200, body))
        c = Client(http, USER, "test-password", PROVIDER, PLANT)
        self.assertEqual(await c.location_status(LOCATION), body)
        self.assertEqual([x[0] for x in http.calls], ["POST","POST","POST","POST"])
        self.assertTrue(http.calls[1][1].endswith("/locations/status"))
        self.assertEqual(http.calls[1][2]["json"], {"locations":[path]})
        self.assertEqual(http.calls[3][2]["headers"]["Authorization"], "Bearer token2")
        self.assertFalse(any("/session/start" in x[1] for x in http.calls))
