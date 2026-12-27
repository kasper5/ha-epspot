"""Render notification templates offline. Requires PyYAML and Jinja2."""
import pathlib
import unittest
import yaml
from jinja2 import StrictUndefined
from jinja2.nativetypes import NativeEnvironment

base = pathlib.Path(__file__).resolve().parents[1]
automation = yaml.safe_load((base / "examples/epspot-laddningsnotis-v3.yaml").read_text())
actions = automation["actions"]
env = NativeEnvironment(undefined=StrictUndefined)
pick = dict(label="P018", outlet_id="000-000-018", connection_id="b" * 32)


class Notification(unittest.TestCase):
    def setUp(self):
        self.states = {
          "sensor.epspot_status":"IDLE", "sensor.epspot_open_sessions":"0",
          "binary_sensor.example_car_ev_battery_plug":"on", "device_tracker.example_car_location":"home",
          "binary_sensor.example_car_ev_battery_charge":"off", "sensor.example_car_ev_battery_level":"50",
          "number.example_car_ac_charging_limit":"80"}

    def render(self, template, **kwargs):
        return env.from_string(template).render(states=self.states.get,
          is_state=lambda name, val: self.states.get(name)==val, action_prefix="unique_", **kwargs)

    def test_parse_every_template(self):
        def walk(data):
            if isinstance(data, dict):
                for val in data.values():
                    walk(val)
            elif isinstance(data, list):
                for val in data:
                    walk(val)
            elif isinstance(data, str) and "{" in data:
                env.parse(data)
        walk(automation)
        self.assertEqual(automation["mode"],"restart")
        self.assertFalse(self.render(actions[1]["value_template"]))
        self.assertFalse(self.render(actions[1]["value_template"], trigger={"id":"disconnected"}))
        self.assertTrue(self.render(actions[1]["value_template"], trigger={"id":"connected"}))

    def test_vehicle_guards(self):
        template = actions[4]["wait_template"]
        self.assertTrue(self.render(template))
        for key, value in [(k, "unavailable") for k in list(self.states)[2:]] + [
              ("device_tracker.example_car_location","not_home"), ("sensor.example_car_ev_battery_level","80"),
              ("binary_sensor.example_car_ev_battery_charge","on"), ("binary_sensor.example_car_ev_battery_plug","off")]:
            old = self.states[key]
            self.states[key] = value
            self.assertFalse(self.render(template))
            self.states[key] = old

    def test_manual_fallback(self):
        for kwargs in ({}, {"scan": None}, {"scan":{"candidate":{}}}):
            self.assertTrue(self.render(actions[7]["value_template"], **kwargs))
            selected = self.render(actions[8]["variables"]["selected"], **kwargs)
            buttons = self.render(actions[9]["data"]["data"]["actions"], selected=selected)
            self.assertEqual([x["action"] for x in buttons], ["URI","unique_IGNORE"])
            self.assertFalse(self.render(actions[12]["value_template"], selected=selected,
                                         wait={"trigger":{"id":"start"}}))

    def test_one_button(self):
        selected = self.render(actions[8]["variables"]["selected"], scan={"candidate":pick})
        self.assertEqual(selected, pick)
        buttons = self.render(actions[9]["data"]["data"]["actions"], selected=selected)
        self.assertEqual(buttons[0]["action"],"unique_START")
        self.assertTrue(buttons[0]["authenticationRequired"])
        self.assertEqual(buttons[0]["title"],"Starta P018")
        self.assertEqual(actions[10]["timeout"],"00:05:00")
        self.assertEqual(actions[13]["then"][0]["action"], "epspot.start_charging")
        for trigger,ok in [(None,False),({"id":"ignore"},False),({"id":"start"},True)]:
            self.assertEqual(self.render(actions[12]["value_template"], selected=selected,
                                         wait={"trigger":trigger}),ok)

    def test_open_session(self):
        self.assertFalse(self.render(actions[7]["value_template"], scan={"reason":"session_open"}))
        self.states["sensor.epspot_open_sessions"] = "1"
        self.assertFalse(self.render(actions[7]["value_template"], scan={"candidate":pick}))
