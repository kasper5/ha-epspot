"""Serialized, user-confirmed session actions. No automatic replay."""
import time

from .api import ApiError
from .model import (validate_start, find_stop_session, verify_outlet_location_and_name,
                    sole_connection)


async def perform_action(c, service, outlet_id, connection_id=None):
    if outlet_id not in c.outlets:
        raise ValueError("Outlet is not configured in favorites.")
    attempted = False
    try:
        async with c.write_lock:
            if service == "start_charging":
                if time.monotonic() - c.last_start < 60:
                    raise ValueError("Wait and verify the previous action in the EPspot app.")
                if connection_id is not None:
                    if not await c.fresh_garage() or c.data["active"]["count"] != 0:
                        raise ValueError("Could not verify the garage or account.")
                    records = c.data["outlets"]
                    if (sole_connection(records, c.outlets) != outlet_id or
                            records[outlet_id].get("connection_id") != connection_id):
                        raise ValueError("The suggested connection changed. Check the outlet.")
                items = await c.client.sessions()
                status = await c.client.outlet(outlet_id)
                validate_start(items, status, outlet_id)
                if c.location:
                    verify_outlet_location_and_name(status, c.location, c.outlets[outlet_id])
                if connection_id is not None:
                    current = c.data["outlets"]
                    if (not c.last_update_success or sole_connection(current, c.outlets) != outlet_id
                            or current[outlet_id].get("connection_id") != connection_id
                            or time.monotonic() - c.garage_started > 60):
                        raise ValueError("Connection could not be revalidated.")
                c.last_start = time.monotonic()
                attempted = True
                result = await c.client.start(outlet_id)
                if result.get("outletId") != outlet_id or result.get("id") is None:
                    raise ApiError("Unexpected start response")
            elif service == "stop_charging":
                items = await c.client.sessions()
                session_id = find_stop_session(items, c.client.username, c.client.provider, outlet_id)
                now = time.monotonic()
                c.last_stops = {key: t for key, t in c.last_stops.items() if now - t < 60}
                if session_id in c.last_stops:
                    raise ValueError("Stop already requested. Check the EPspot app.")
                c.last_stops[session_id] = now
                c.last_start = now  # Also prevent a rapid restart after a stop.
                attempted = True
                result = await c.client.stop(session_id)
                if str(result.get("id")) != session_id or result.get("status") != "ENDED":
                    raise ApiError("Unexpected stop response")
            else:
                raise ValueError("Unknown charging command.")
    finally:
        if attempted:
            c.invalidate_caches()
            await c.async_request_refresh()
