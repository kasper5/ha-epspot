"""Account history. Only minimal, normalized records are persisted."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def normalize(row):
    uid = row["id"]
    if not isinstance(uid, (str, int)) or not str(uid).strip():
        raise ValueError("Invalid history ID")
    end = datetime.fromisoformat(row["endTime"].replace("Z", "+00:00"))
    if end.tzinfo is None:
        raise ValueError("Missing timezone")
    energy = row["totalEnergy"]
    cost = row.get("debitedCostSum")
    if cost is None:
        cost = row.get("debitedCost")
    amount = Decimal(str(cost))
    if not amount.is_finite() or not isinstance(energy, int) or energy < 0:
        raise ValueError("Invalid totals")
    return str(uid), [end.astimezone(timezone.utc).isoformat(), energy,
                      int((amount * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))]


def totals(rows):
    n = sum(e > 0 for _, e, _ in rows)
    energy = sum(e for _, e, _ in rows) / 1000000
    cost = sum(c for _, _, c in rows) / 100
    paid = sum(c for _, e, c in rows if e > 0) / 100
    return dict(count=n, energy=energy, cost=cost,
                avg_energy=round(energy/n, 2) if n else None,
                avg_cost=round(paid/n, 2) if n else None,
                per_kwh=round(cost/energy, 2) if energy else None)


def summarize(records, now, zone):
    local = now.astimezone(zone)
    rows = sorted([(datetime.fromisoformat(t).astimezone(zone), e, c)
                   for t, e, c in records.values()], reverse=True)
    months = []
    for offset in range(5, -1, -1):
        year, month = divmod(local.year*12 + local.month-1-offset, 12)
        group = [r for r in rows if (r[0].year, r[0].month) == (year, month+1)]
        months.append(dict(month=f"{year:04}-{month+1:02}", **totals(group)))
    year = totals([r for r in rows if r[0].year == local.year])
    recent = [dict(end=t.strftime("%d/%m %H:%M"), energy=e/1000000, cost=c/100)
              for t, e, c in rows if e or c][:5]
    return dict(months=months, recent=recent, year_cost=year["cost"],
                year_energy=year["energy"], updated_at=now.isoformat(),
                first_date=rows[-1][0].date().isoformat() if rows else None,
                previous_cost=months[-2]["cost"], previous_energy=months[-2]["energy"],
                **months[-1])


class Ledger:
    def __init__(self, store, zone):
        self.store, self.zone = store, zone
        self.records = None
        self.stats = {}

    async def merge(self, items, now):
        if self.records is None:
            self.records = await self.store.async_load() or {}
        merged = self.records.copy()
        if not items and merged:
            raise ValueError("Unexpected empty history")
        for item in items:
            if item.get("sessionType") != "CHARGE":
                continue
            try:
                key, value = normalize(item)
            except (InvalidOperation, KeyError, TypeError, AttributeError, OverflowError) as err:
                raise ValueError("Incomplete history") from err
            merged[key] = value
        stats = summarize(merged, now, self.zone)
        if merged != self.records:
            await self.store.async_save(merged)
        self.records, self.stats = merged, stats
