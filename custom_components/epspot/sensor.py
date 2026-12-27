"""EPspot sensor entities."""
from homeassistant.const import EntityCategory
from homeassistant.components.sensor import SensorEntity, SensorDeviceClass, SensorStateClass
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .const import DOMAIN
from .model import outlet_overview

# Active session values can reset at session boundaries, so no cumulative state class.
DESCRIPTIONS = (
    ("active", "status", "Status", None, None, None),
    ("active", "outlet_id", "Active outlet", None, None, None),
    ("active", "count", "Open sessions", None, None, None),
    ("active", "power", "Power", "kW", SensorDeviceClass.POWER, SensorStateClass.MEASUREMENT),
    ("active", "energy", "Session energy", "kWh", SensorDeviceClass.ENERGY, None),
    ("active", "cost", "Session cost", "SEK", SensorDeviceClass.MONETARY, None),
    ("active", "duration", "Session duration", "s", SensorDeviceClass.DURATION, None),
    ("active", "tariff", "Session tariff", "SEK/kWh", None, None),
    ("history", "energy", "Last charge energy", "kWh", SensorDeviceClass.ENERGY, None),
    ("history", "cost", "Last charge cost", "SEK", SensorDeviceClass.MONETARY, None),
    ("history", "duration", "Last charge duration", "s", SensorDeviceClass.DURATION, None),
    ("history", "outlet_id", "Last charge outlet", None, None, None),
)


def account_device(entry_id):
    return {"identifiers": {(DOMAIN, entry_id)}, "name": "EPspot", "manufacturer": "EPspot"}


async def async_setup_entry(hass, entry, async_add_entities):
    c = entry.runtime_data
    entities = [Metric(c, entry.entry_id, *spec) for spec in DESCRIPTIONS]
    entities.append(OutletsOverview(c, entry.entry_id))
    entities.append(Statistics(c, entry.entry_id, "stats", "month", "Charge statistics", None, None, None))
    for key, name, unit in (
        ("cost", "Month cost", "SEK"), ("energy", "Month energy", "kWh"),
        ("count", "Month charges", None), ("avg_cost", "Average charge cost", "SEK"),
        ("avg_energy", "Average charge energy", "kWh"), ("per_kwh", "Month price", "SEK/kWh"),
        ("previous_cost", "Previous month cost", "SEK"), ("previous_energy", "Previous month energy", "kWh"),
        ("year_cost", "Year cost", "SEK"), ("year_energy", "Year energy", "kWh"),
    ):
        entities.append(Metric(c, entry.entry_id, "stats", key, name, unit, None, None))
    entities.extend(OutletStatus(c, entry.entry_id, outlet_id, label)
                    for outlet_id, label in c.outlets.items())
    for key, name, unit, device_class in (
        ("api_status", "API status", None, None),
        ("last_update", "Last session update", None, SensorDeviceClass.TIMESTAMP),
        ("garage_update", "Last garage update", None, SensorDeviceClass.TIMESTAMP),
        ("response_ms", "Response time", "ms", SensorDeviceClass.DURATION),
        ("failures", "Consecutive errors", None, None),
        ("monitored", "Monitored outlets", None, None),
    ):
        entities.append(Diagnostic(c, entry.entry_id, "diagnostic", key, name, unit, device_class, None))
    async_add_entities(entities)


class Metric(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    def __init__(self, coordinator, entry_id, scope, key, name, unit, device_class, state_class):
        super().__init__(coordinator)
        self.scope, self.key = scope, key
        self._attr_unique_id = f"{entry_id}_{scope}_{key}"
        self._attr_name = name
        self._attr_device_info = account_device(entry_id)
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device_class
        self._attr_state_class = state_class

    @property
    def available(self):
        if self.scope == "history" and self.coordinator.data:
            return bool(self.coordinator.data.get("history")) or super().available
        return super().available

    @property
    def native_value(self):
        return self.coordinator.data.get(self.scope, {}).get(self.key)


class OutletStatus(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    def __init__(self, coordinator, entry_id, outlet_id, label):
        super().__init__(coordinator)
        self.outlet_id = outlet_id
        self._attr_unique_id = f"{entry_id}_{outlet_id}_status"
        self._attr_name = f"{label} status"
        self._attr_device_info = account_device(entry_id)

    @property
    def available(self):
        return super().available and self.outlet_id in self.coordinator.data.get("outlets", {})

    @property
    def native_value(self):
        return self.coordinator.data.get("outlets", {}).get(self.outlet_id, {}).get("status")

    @property
    def extra_state_attributes(self):
        record = self.coordinator.data.get("outlets", {}).get(self.outlet_id, {})
        return {"outlet_id": self.outlet_id, "status_time": record.get("status_time"),
                "raw_status": record.get("raw_status", record.get("status")),
                "source": record.get("source", "individual" if record else None)}


class OutletsOverview(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    _attr_name = "Outlets"
    _attr_icon = "mdi:ev-station"

    def __init__(self, coordinator, entry_id):
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_outlets_overview"
        self._attr_device_info = account_device(entry_id)

    @property
    def native_value(self):
        return len(self.coordinator.outlets)

    @property
    def extra_state_attributes(self):
        records = outlet_overview(self.coordinator.outlets, self.coordinator.data.get("outlets", {}))
        return {"outlets": records, "ready_count": sum(r["ready"] for r in records),
                "available_count": sum(r["status"] == "STATUS_AVAILABLE" and r["plugged"] is False for r in records),
                "busy_count": sum(r["status"] == "STATUS_BUSY" for r in records),
                "offline_count": sum(r["raw_status"] == "STATUS_CONTACT_LOST" for r in records),
                "unknown_count": sum(r["status"] is None or r["status"] not in
                    ("STATUS_AVAILABLE", "STATUS_BUSY", "STATUS_CONTACT_LOST") for r in records),
                "polling_mode": "location" if self.coordinator.location else "individual"}


class Diagnostic(Metric):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self):
        return True

    @property
    def native_value(self):
        return self.coordinator.diagnostics[self.key]


class Statistics(Metric):
    _attr_icon = "mdi:chart-bar"

    @property
    def extra_state_attributes(self):
        return self.coordinator.data.get("stats", {})
