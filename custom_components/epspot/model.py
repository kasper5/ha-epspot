"""Pure data handling and conservative validation; no network or HA dependency."""
from datetime import datetime, timezone
import math
import re
from uuid import UUID, uuid4

OUTLET_RE = re.compile(r"\d{3}-\d{3}-\d{3}\Z")


def parse_outlets(text):
    result = {}
    labels = set()
    for item in re.split(r"[,\n]+", text):
        item = item.strip()
        if not item:
            continue
        label, sep, outlet_id = item.partition("=")
        if not sep or not label.strip() or not OUTLET_RE.fullmatch(outlet_id.strip()):
            raise ValueError("Use one Label=000-000-000 per line")
        label, outlet_id = label.strip(), outlet_id.strip()
        if len(label) > 40 or outlet_id in result or label.casefold() in labels:
            raise ValueError("Duplicate or invalid outlet")
        labels.add(label.casefold())
        result[outlet_id] = label
    if not 1 <= len(result) <= 30:
        raise ValueError("Configure 1 to 30 outlets")
    return result


def normalized_uuid(value):
    return str(UUID(value.strip()))


def num(value, divisor=1):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value < 0 or value > 1e100 or not math.isfinite(value):
        return None
    return value / divisor


def mapping(value):
    return value if isinstance(value, dict) else {}


def safe_string(value):
    return value if isinstance(value, str) and 0 < len(value) <= 128 else None


def session_summary(session):
    info = mapping(mapping(session.get("moduleRequest")).get("info"))
    tariff = mapping(session.get("tariff"))
    return {
        "status": safe_string(session.get("status")) or "UNKNOWN_SESSION",
        "outlet_id": safe_string(session.get("outletId")),
        "session_id": str(session["id"]) if session.get("id") is not None else None,
        "power": num(info.get("power"), 1_000_000),
        "energy": num(session.get("totalEnergy"), 1_000_000),
        "cost": num(session.get("debitedCostSum")),
        "duration": num(session.get("duration")),
        "tariff": num(tariff.get("feeKwh")),
        "started_at": session.get("startTime"),
    }


def open_sessions(items):
    # Unknown status is deliberately considered an open session.
    return [s for s in items if s.get("status") != "ENDED"]


def active_summary(items):
    sessions = open_sessions(items)
    if not sessions:
        return {"status": "IDLE", "power": 0, "count": 0}
    if len(sessions) != 1:
        return {"status": "MULTIPLE_SESSIONS", "count": len(sessions)}
    return {**session_summary(sessions[0]), "count": 1}


def outlet_summary(record):
    return {
        "status": safe_string(record.get("status")),
        "plugged": record.get("plugInserted") if isinstance(record.get("plugInserted"), bool) else None,
        "status_time": safe_string(record.get("statusTime")),
    }


def recent_status(value, now=None):
    if not isinstance(value, str):
        return False
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if when.tzinfo is None:
            return False
        return -30 <= ((now or datetime.now(timezone.utc)) - when).total_seconds() <= 300
    except (TypeError, ValueError):
        return False


def validate_start(items, record, outlet_id, now=None):
    if open_sessions(items):
        raise ValueError("An account session is already open; check EPspot.")
    if record.get("outletId") != outlet_id:
        raise ValueError("Outlet identity could not be verified.")
    if record.get("status") != "STATUS_AVAILABLE" or record.get("plugInserted") is not True:
        raise ValueError("Outlet is not available with an inserted plug.")
    if not recent_status(record.get("statusTime"), now):
        raise ValueError("Outlet status is stale or unknown; check the EPspot app.")


def find_stop_session(items, username, provider, outlet_id):
    candidates = [
        s for s in open_sessions(items)
        if s.get("outletId") == outlet_id
        and isinstance(s.get("userRef"), str)
        and s["userRef"].casefold() == username.casefold()
        and s.get("providerRef") == provider
        and s.get("allowManualStop") is True
        and s.get("status") in ("ACTIVE", "WAITING_FOR_ACTIVATION")
        and s.get("sessionType", "CHARGE") == "CHARGE"
        and re.fullmatch(r"[0-9]{1,30}", str(s.get("id", "")))
    ]
    if len(candidates) != 1:
        raise ValueError("Exactly one stoppable session on your account could not be verified.")
    return str(candidates[0]["id"])


def latest_history(items):
    # End time is ISO 8601 UTC in the observed EPspot response.
    valid = []
    for item in items:
        try:
            end = datetime.fromisoformat(item["endTime"].replace("Z", "+00:00"))
            if end.tzinfo is not None:
                valid.append((end, item))
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            continue
    if not valid:
        if items:
            raise ValueError("Invalid history timestamps")
        return {}
    s = max(valid, key=lambda pair: pair[0])[1]
    return {
        "energy": num(s.get("totalEnergy"), 1_000_000),
        "cost": num(s.get("debitedCostSum")) if s.get("debitedCostSum") is not None else num(s.get("debitedCost")),
        "duration": num(s.get("duration")),
        "end_time": s.get("endTime"),
        "outlet_id": safe_string(s.get("outletId")),
    }


def location_path(provider, plant, location):
    return ["V2Provider", provider, "V2Plant", plant, "V2Location", location]


def parse_location_status(body, expected_path):
    """Select precisely one requested garage group; never merge other groups."""
    groups = body.get("items")
    if not isinstance(groups, list):
        raise ValueError("Invalid bulk status response")
    matches = [
        group for group in groups
        if isinstance(group, dict) and group.get("locationIdPath") == expected_path
    ]
    if len(matches) != 1 or not isinstance(matches[0].get("status"), list):
        raise ValueError("Requested garage group was missing or duplicated")
    records = {}
    for item in matches[0]["status"]:
        if not isinstance(item, dict):
            raise ValueError("Invalid outlet status item")
        oid = item.get("outletId")
        raw = item.get("status")
        if not isinstance(oid, str) or not OUTLET_RE.fullmatch(oid) or not safe_string(raw):
            raise ValueError("Invalid outlet identity or status")
        if oid in records:
            raise ValueError("Duplicate outlet identity")
        # Translate the map API to the existing per-outlet sensor convention.
        # STATUS_INSERTED is the explicit positive cable-connected candidate.
        if raw == "STATUS_INSERTED":
            status, plugged = "STATUS_AVAILABLE", True
        elif raw == "STATUS_AVAILABLE":
            status, plugged = "STATUS_AVAILABLE", False
        elif raw in ("STATUS_SESSION_ONGOING", "STATUS_BUSY"):
            status, plugged = "STATUS_BUSY", None
        else:
            status, plugged = raw, None
        records[oid] = {
            "status": status, "raw_status": raw, "plugged": plugged,
            "status_time": None, "source": "location_status",
        }
    return records


def verify_outlet_location_and_name(record, location, label):
    """Fail closed before a paid start; never trust an inferred ID/name mapping."""
    module = record.get("moduleRequest")
    if not isinstance(module, dict) or module.get("_locationRef") != location:
        raise ValueError("The outlet garage could not be verified")
    name = module.get("_outletName")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("The outlet name could not be verified")
    if name.strip().casefold() == label.strip().casefold():
        return
    short = re.fullmatch(r"P\s*(\d{1,4})", label.strip(), re.IGNORECASE)
    tail = re.search(r"\bP\s*(\d{1,4})\s*$", name, re.IGNORECASE)
    if not short or not tail or int(short.group(1)) != int(tail.group(1)):
        raise ValueError("The actual outlet name does not match the configured label")


def outlet_overview(configured, data):
    """Expose selected, sanitized status only. Do not expose credentials or modules."""
    result = []
    for oid, label in configured.items():
        record = data.get(oid, {})
        status = record.get("status")
        plug = record.get("plugged")
        result.append({
            "label": label,
            "outlet_id": oid,
            "status": status,
            "raw_status": record.get("raw_status", status),
            "plugged": plug,
            "ready": status == "STATUS_AVAILABLE" and plug is True,
            "connected_seen_at": record.get("connected_seen_at"),
            "source": record.get("source", "individual" if record else None),
        })
    return sorted(result, key=lambda x: x["label"].casefold())


def track_connections(records, previous, observed, gap):
    """Only a witnessed unplugged -> inserted edge is eligible for a prompt."""
    continuous = 0 <= gap <= 100
    for oid, row in records.items():
        old = previous.get(oid, {})
        if not continuous or row.get("raw_status") != "STATUS_INSERTED":
            continue
        if old.get("raw_status") == "STATUS_AVAILABLE":
            row.update(connected_seen_at=observed.isoformat(), connection_id=uuid4().hex)
        elif old.get("raw_status") == "STATUS_INSERTED" and old.get("connection_id"):
            row.update(connected_seen_at=old["connected_seen_at"],
                       connection_id=old["connection_id"])


def sole_connection(records, configured):
    if set(records) != set(configured):
        return None
    ready = []
    for oid, row in records.items():
        raw = row.get("raw_status")
        if raw == "STATUS_INSERTED":
            ready.append(oid)
        elif raw not in ("STATUS_AVAILABLE", "STATUS_BUSY", "STATUS_SESSION_ONGOING",
                         "STATUS_CONTACT_LOST"):
            return None
    if len(ready) == 1 and records[ready[0]].get("connection_id"):
        return ready[0]
    return None


def suggestion(records, configured, event_time, now):
    """Return a suggestion, never a command. Timestamps are local observations."""
    oid = sole_connection(records, configured)
    if not oid or not 0 <= (now - event_time).total_seconds() <= 150:
        return {}
    row = records[oid]
    seen = datetime.fromisoformat(row["connected_seen_at"])
    if not -90 <= (seen - event_time).total_seconds() <= 120:
        return {}
    return {"outlet_id": oid, "label": configured[oid], "connection_id": row["connection_id"]}
