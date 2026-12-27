import sys
import unittest
from pathlib import Path
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import yaml
from jinja2.nativetypes import NativeEnvironment

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "custom_components/epspot"))
from ledger import Ledger

ZONE = ZoneInfo("Europe/Stockholm")
NOW = datetime(2027, 1, 1, 8, tzinfo=ZONE)


class Store:
    data = None
    async def async_save(self, data):
        self.data = data
    async def async_load(self):
        return self.data


def charge(uid, end="2026-12-31T22:59:59Z", energy=2000000, cost=7):
    return dict(id=uid, sessionType="CHARGE", endTime=end,
                totalEnergy=energy, debitedCostSum=cost, notificationToken="PRIVATE")


class Tests(unittest.IsolatedAsyncioTestCase):
    async def test_boundary_and_zero(self):
        ledger = Ledger(Store(), ZONE)
        await ledger.merge([charge("a"), charge("b", "2026-12-31T23:00:00Z"),
                            charge("c", energy=0, cost=0), charge("d", energy=0, cost=1)], NOW)
        last = ledger.stats["months"][-2]
        self.assertEqual((last["count"], last["cost"], last["avg_cost"]), (1, 8, 7))
        self.assertEqual(ledger.stats["year_energy"], 2)

    async def test_restart_and_correction(self):
        store = Store()
        await Ledger(store, ZONE).merge([charge("a"),charge("a"),charge("b")], NOW)
        self.assertNotIn("PRIVATE", str(store.data))
        ledger = Ledger(store, ZONE)
        await ledger.merge([charge("a", cost=6)], NOW)
        self.assertEqual(ledger.stats["months"][-2]["cost"], 13)
        with self.assertRaises(ValueError):
            await ledger.merge([charge("c", cost=None)], NOW)
        self.assertEqual(len(store.data), 2)

    async def test_report(self):
        ledger = Ledger(Store(), ZONE)
        await ledger.merge([charge("a"), charge("b", "2026-10-25T10:00:00Z",cost=5)], NOW)
        config = yaml.safe_load((ROOT/"examples/epspot_manadsrapport.yaml").read_text())["automation"][0]
        env = NativeEnvironment()
        ctx = dict(now=lambda:NOW, timedelta=timedelta, is_state=lambda e,s:s==ledger.stats["month"],
                   states=lambda e:"unknown", state_attr=lambda e,k:ledger.stats[k],
                   as_timestamp=lambda v,*a: (v if isinstance(v,datetime) else datetime.fromisoformat(v)).timestamp())
        def render(s):
            return env.from_string(s).render(**ctx)
        self.assertTrue(render(config["conditions"][0]["value_template"]))
        actions = config["actions"]
        ctx.update({k:render(v) for k,v in actions[0]["variables"].items()})
        self.assertTrue(render(actions[1]["value_template"]))
        self.assertIn("+7,00 kr",render(actions[2]["data"]["message"]))
        ctx["states"]=lambda e:"2026-12"
        self.assertFalse(render(actions[1]["value_template"]))
        ctx["now"]=lambda:NOW+timedelta(hours=1)
        self.assertFalse(render(config["conditions"][0]["value_template"]))
