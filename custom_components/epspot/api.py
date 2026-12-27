"""Minimal client for observed EPspot web-app endpoints."""
import asyncio
from urllib.parse import quote

import aiohttp


BASE = "https://infrastructure.epspot.com/infrastructure"
HEADERS = {
    "Accept": "application/json",
    "Content-Type": "application/json",
    "Com-Epspot-Version": "0.1.70",
    "Origin": "https://power.epspot.com",
}


class ApiError(Exception):
    def __init__(self, message, retry_after=0):
        super().__init__(message)
        self.retry_after = retry_after


class AuthError(ApiError):
    pass


class Client:
    def __init__(self, http, username, password, provider, plant):
        self.http = http
        self.username = username
        self.password = password
        self.provider = provider
        self.plant = plant
        self.token = None
        self.login_lock = asyncio.Lock()

    async def _request(self, method, path, *, payload=None, authenticated=True):
        headers = dict(HEADERS)
        if authenticated:
            if not self.token:
                raise AuthError("Not authenticated")
            headers["Authorization"] = f"Bearer {self.token}"
        kwargs = {"headers": headers, "allow_redirects": False,
                  "timeout": aiohttp.ClientTimeout(total=15)}
        if payload is not None:
            kwargs["json"] = payload
        try:
            async with self.http.request(method, BASE + path, **kwargs) as result:
                if result.status == 401:
                    raise AuthError("EPspot authentication rejected (401)")
                if not 200 <= result.status < 300:
                    delay = getattr(result, "headers", {}).get("Retry-After", "")
                    seconds = int(delay) if delay.isascii() and delay.isdigit() and len(delay) <= 6 else 0
                    raise ApiError(f"EPspot returned HTTP {result.status}", seconds)
                body = await result.json()
                if not isinstance(body, dict):
                    raise ApiError("Unexpected EPspot response")
                return body
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise ApiError("EPspot request failed or response was invalid") from None

    async def login(self, stale_token=None):
        async with self.login_lock:
            if self.token and self.token != stale_token:
                return
            body = await self._request(
                "POST", "/user/login", authenticated=False,
                payload={"userName": self.username, "password": self.password},
            )
            if not isinstance(body.get("token"), str) or not body["token"]:
                raise AuthError("No authentication token returned")
            self.token = body["token"]

    async def _read(self, method, path, *, payload=None):
        # Only for read-only endpoints, including the map-status POST.
        await self.login()
        used = self.token
        try:
            return await self._request(method, path, payload=payload)
        except AuthError:
            await self.login(stale_token=used)
            return await self._request(method, path, payload=payload)

    async def get(self, path):
        return await self._read("GET", path)

    async def location_status(self, location):
        return await self._read("POST", "/locations/status", payload={"locations": [
            ["V2Provider", self.provider, "V2Plant", self.plant, "V2Location", location]
        ]})

    async def _items(self, path):
        data = await self.get(path)
        items = data.get("items")
        if not isinstance(items, list) or not all(isinstance(s, dict) for s in items):
            raise ApiError("EPspot session list is invalid")
        return items

    async def sessions(self):
        return await self._items(f"/user/{quote(self.username, safe='@')}/sessionsv2")

    async def history(self):
        return await self._items(f"/user/{quote(self.username, safe='@')}/endedsessions")

    async def outlet(self, outlet_id):
        return await self.get(f"/provider/{self.provider}/plant/{self.plant}/outlet/{outlet_id}/status")

    async def start(self, outlet_id):
        # The owner's v0.1.0 test worked without a push token.
        # No paid operation is retried automatically.
        return await self._request("POST", "/session/start", payload={
            "outletId": outlet_id, "autoOffType": "NONE", "sessionType": "CHARGE",
            "notificationLanguage": "sv", "paymentMethod": None,
        })

    async def stop(self, session_id):
        return await self._request("POST", f"/provider/{self.provider}/session/{session_id}/stop")
