"""Per-outlet physical connection state (not proof of your vehicle identity)."""
from homeassistant.components.binary_sensor import BinarySensorEntity, BinarySensorDeviceClass
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .sensor import account_device


async def async_setup_entry(hass, entry, async_add_entities):
    c = entry.runtime_data
    async_add_entities([Plugged(c, entry.entry_id, oid, label) for oid, label in c.outlets.items()])


class Plugged(CoordinatorEntity, BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.PLUG
    def __init__(self, coordinator, entry_id, outlet_id, label):
        super().__init__(coordinator)
        self.outlet_id = outlet_id
        self._attr_unique_id = f"{entry_id}_{outlet_id}_plugged"
        self._attr_name = f"{label} plugged"
        self._attr_device_info = account_device(entry_id)

    @property
    def available(self):
        return super().available and self.is_on is not None

    @property
    def is_on(self):
        return self.coordinator.data.get("outlets", {}).get(self.outlet_id, {}).get("plugged")
