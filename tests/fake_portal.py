"""A portal that behaves like the real one, with synthetic data.

The rules were observed at the real portal in December 2026: wrong headers give
HTTP 500, validating the credentials does not create a session, ``InKwh`` is not
allowed for rooms, months without data have an empty string.
"""

from __future__ import annotations

import asyncio
import base64
from calendar import monthrange
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, tzinfo
import json
import re
from typing import Any

from aiohttp import web

ODATA = "/sap/opu/odata/bme"
EMAIL = "erika@example.com"
PASSWORD = "geheim-äöü"
USER_ID = "900000000001"
UNIT = "2000000001"
SECOND_UNIT = "2000000002"

# Consumption per month in a normal year: January to December
HEATING = [700, 600, 500, 300, 100, 20, 10, 10, 60, 300, 500, 650]
HOT_WATER = [100, 90, 95, 90, 85, 80, 75, 70, 80, 90, 95, 100]
HOT_WATER_M3 = [1.83, 1.5, 1.6, 1.5, 1.4, 1.3, 1.2, 1.1, 1.3, 1.5, 1.6, 1.7]
COLD_WATER = [3.0, 2.5, 3.1, 3.0, 3.2, 3.3, 3.4, 3.2, 3.0, 2.9, 2.8, 3.0]

ENERGY = {"KWH": "kWh", "MWH": "MWh"}
SERIES = {
    ("HZ01", True): (HEATING, "KWH", "kWh"),
    ("HZ01", False): ([value / 1000 for value in HEATING], "MWH", "MWh"),
    ("WW01", True): (HOT_WATER, "KWH", "kWh"),
    ("WW01", False): (HOT_WATER_M3, "MTQ", "m³"),
    ("KW01", True): (COLD_WATER, "MTQ", "m³"),
    ("KW01", False): (COLD_WATER, "MTQ", "m³"),
}
OFFERED = [
    ("HZ01", "KWH", "kWh"),
    ("HZ01", "MWH", "MWh"),
    ("KW01", "MTQ", "m³"),
    ("WW01", "KWH", "kWh"),
    ("WW01", "MTQ", "m³"),
]

# How a single request can go wrong: status and body
WRONG_ANSWERS = {
    "http_500": (500, "<html>"),
    "http_503": (503, "<html>"),
    "http_401": (401, "<html>"),
    "http_302": (302, ""),
    "login_page": (200, "<!doctype html><html>"),
    "nothing": (200, ""),
    "null": (200, "null"),
    "no_results": (200, '{"d": {}}'),
    "null_results": (200, '{"d": {"results": null}}'),
    "null_row": (200, '{"d": {"results": [null]}}'),
    "empty_row": (200, '{"d": {"results": [{}]}}'),
    "no_rows": (200, '{"d": {"results": []}}'),
}
NETWORK_PROBLEMS = ("timeout", "disconnect", "cut_off", "bad_encoding")


def sap_date(day: date, zone: tzinfo = UTC) -> str:
    """Encode a day like SAP."""
    moment = datetime(day.year, day.month, day.day, tzinfo=zone)
    return f"/Date({int(moment.timestamp()) * 1000})/"


def month_end(year: int, month: int) -> date:
    """Return the last day of a month."""
    return date(year, month, monthrange(year, month)[1])


@dataclass
class FakePortal:
    """State of the portal. Tests change it to simulate events."""

    periods: list[tuple[date, date]] = field(
        default_factory=lambda: [
            (date(2026, 1, 1), date(2026, 11, 30)),
            (date(2025, 1, 1), date(2025, 12, 31)),
            (date(2024, 7, 1), date(2024, 12, 31)),
        ]
    )
    units: list[str] = field(default_factory=lambda: [UNIT])
    offered: list[tuple[str, str, str]] = field(default_factory=lambda: list(OFFERED))
    # Years whose period does not list all meters
    offered_in: dict[int, list[tuple[str, str, str]]] = field(default_factory=dict)
    # Time zone in which days start
    zone: tzinfo = UTC
    series: dict[tuple[str, bool], tuple[list[float], str, str]] = field(
        default_factory=lambda: dict(SERIES)
    )
    corrections: dict[tuple[str, int, int], float] = field(default_factory=dict)
    weather_adjustable: set[str] = field(default_factory=lambda: {"HZ01"})
    ignores_weather: bool = False
    # Months after the last reading have estimates marked with "E".
    estimates: bool = False
    rooms: dict[str, list[tuple[str, str, str]]] = field(default_factory=dict)
    password: str = PASSWORD
    # Entity set or step -> (status, body) to answer instead
    failures: dict[str, tuple[int, str]] = field(default_factory=dict)
    supported: bool = True
    sap_client: str = "201"
    service_host: str | None = None
    # Accounts with rooms get the heating values for every cost type.
    rooms_ignore_cost_type: bool = False
    years_without_rooms: set[int] = field(default_factory=set)
    # Year and room -> percentage, or year, month and room
    shares: dict[tuple[int | str, ...], str] = field(default_factory=dict)
    # End the session after some comparisons
    logout_after: int = 0
    logout_after_rooms: int = 0
    comparison_calls: int = 0
    # Year and month -> factor for comparisons that do not follow the meter
    comparison_factors: dict[tuple[int, int], float] = field(default_factory=dict)
    # Years without remotely read meters
    years_without_data: set[int] = field(default_factory=set)
    # Cost types whose newest month is published later
    delayed: set[str] = field(default_factory=set)
    calls: Counter[str] = field(default_factory=Counter)
    # Number of requests, the one to disturb and how. "wait" answers it after
    # ``release`` is set.
    requests: int = 0
    disturb: tuple[int, str] | None = None
    waiting: asyncio.Event = field(default_factory=asyncio.Event)
    release: asyncio.Event = field(default_factory=asyncio.Event)
    base_url: str = ""
    _sessions: set[str] = field(default_factory=set)

    def app(self) -> web.Application:
        """Create the web application."""
        app = web.Application(middlewares=[self._disturb])
        app.router.add_get("/np_anmeldung/index.html", self._login_page)
        app.router.add_get("/np_dienste/index.html", self._create_session)
        app.router.add_get(
            f"{ODATA}/NP_REG_LOGON_SRV_01/$metadata", self._logon_metadata
        )
        app.router.add_post(f"{ODATA}/NP_REG_LOGON_SRV_01/CredentialSet", self._logon)
        app.router.add_get(f"{ODATA}/NP_APPLAUNCHER_SRV/UserContextSet", self._context)
        app.router.add_get(ODATA + "/NP_DASHBOARD_SRV/{set}", self._dashboard)
        app.router.add_get(ODATA + "/NP_UVI_SRV/{set}", self._dashboard)
        return app

    @web.middleware
    async def _disturb(
        self,
        request: web.Request,
        handler: Callable[[web.Request], Awaitable[web.StreamResponse]],
    ) -> web.StreamResponse:
        """Let one request go wrong."""
        number = self.requests
        self.requests += 1
        if not self.disturb or self.disturb[0] != number:
            return await handler(request)
        kind = self.disturb[1]
        if kind in WRONG_ANSWERS:
            status, body = WRONG_ANSWERS[kind]
            return web.Response(status=status, text=body)
        if kind == "wait":
            self.waiting.set()
            await self.release.wait()
            return await handler(request)
        if kind == "bad_encoding":
            return web.Response(body=b"x", headers={"Content-Encoding": "gzip"})
        if kind == "timeout":
            await asyncio.sleep(1)
        if kind == "cut_off":
            response = web.StreamResponse(headers={"Content-Length": "5000"})
            await response.prepare(request)
            await response.write(b'{"d":')
        assert request.transport
        request.transport.close()
        return web.Response(status=500)

    @property
    def logins(self) -> int:
        """Return how often credentials were sent."""
        return self.calls["CredentialSet"]

    def _failure(self, name: str) -> web.Response | None:
        self.calls[name] += 1
        if name in self.failures:
            status, body = self.failures[name]
            return web.Response(status=status, text=body)
        return None

    @staticmethod
    def error(code: str) -> str:
        """Return an OData error body."""
        return json.dumps(
            {"error": {"code": code, "message": {"lang": "en", "value": "Oh Nein"}}}
        )

    async def _login_page(self, _: web.Request) -> web.Response:
        if failure := self._failure("login_page"):
            return failure
        return web.Response(
            text=f'<head><meta name="sap-client" content="{self.sap_client}"></head>',
            content_type="text/html",
        )

    async def _logon_metadata(self, _: web.Request) -> web.Response:
        if failure := self._failure("metadata"):
            return failure
        if not self.supported:
            return web.Response(text="<!doctype html>", content_type="text/html")
        return web.Response(text='<EntitySet Name="CredentialSet" EntityType="x"/>')

    async def _logon(self, request: web.Request) -> web.Response:
        if failure := self._failure("CredentialSet"):
            return failure
        assert request.query["sap-client"] == self.sap_client
        body = await request.json()
        password = base64.b64decode(body["Password"]).decode("latin-1")
        if body["Email"] != EMAIL or password != self.password:
            return web.Response(status=400, text=self.error("/BME/LOGON/001"))
        host = self.service_host or request.host
        return web.json_response(
            {
                "d": {
                    "Action": body["Action"],
                    "Userid": USER_ID,
                    "Serviceurl": f"{host}/np_dienste",
                    "MessageText": "",
                }
            },
            status=201,
        )

    async def _create_session(self, request: web.Request) -> web.Response:
        if failure := self._failure("session"):
            return failure
        expected = base64.b64encode(f"{USER_ID}:{self.password}".encode("latin-1"))
        if request.headers.get("Authorization") != f"Basic {expected.decode()}":
            return web.Response(status=302, headers={"Location": "/np_anmeldung"})
        session = f"session{len(self._sessions)}"
        self._sessions.add(session)
        response = web.Response(text="<html>")
        response.set_cookie("MYSAPSSO2", session)
        return response

    def _logged_in(self, request: web.Request) -> bool:
        return request.cookies.get("MYSAPSSO2") in self._sessions

    async def _context(self, request: web.Request) -> web.Response:
        if failure := self._failure("UserContextSet"):
            return failure
        if not self._logged_in(request):
            return web.Response(status=401, text="<html>")
        return self._results(
            [
                {
                    "UserUnitID": unit,
                    "Partner": f"30{unit[-6:]}",
                    "Street": "Musterstraße",
                    "HouseNo": "1",
                    "FloorDescription": f"{number}. OG",
                    "City": "Musterstadt",
                }
                for number, unit in enumerate(self.units, 1)
            ]
        )

    @staticmethod
    def _results(rows: list[dict[str, Any]]) -> web.Response:
        return web.json_response({"d": {"results": rows}})

    async def _dashboard(self, request: web.Request) -> web.Response:
        name = request.match_info["set"]
        if failure := self._failure(name):
            return failure
        if not self._logged_in(request):
            return web.Response(status=401, text="<html>")
        unit = request.headers.get("UserUnitID", "")
        expression = request.query["$filter"]
        if (
            unit not in self.units
            or request.headers.get("ContactPerson") != f"30{unit[-6:]}"
            or f"Nutzein eq '{unit}'" not in expression
        ):
            return web.Response(status=500, text=self.error("/BME/KP_MSG_CORE/224"))
        if name == "DatesSet":
            assert request.query["$expand"] == "Units"
            return self._results([self._period(unit, *item) for item in self.periods])

        end = date.fromisoformat(
            re.search(r"Bis eq datetime'(\S+)T00:00:00'", expression)[1]
        )
        cost_type = re.search(r"Kotyp eq '(\w+)'", expression)[1]
        in_kwh = re.search(r"InKwh eq (true|false)", expression)
        start, last = next(
            item for item in self.periods if item[0] <= end and item[1].year == end.year
        )
        if name == "CumuConsumptionRoomSet":
            if in_kwh:
                return web.Response(status=400, text=self.error("005056A509B1"))
            if 0 < self.logout_after_rooms < self.calls[name]:
                self._sessions.clear()
                return web.Response(status=401, text="<html>")
            if end.year in self.years_without_rooms:
                return web.Response(status=400, text=self.error("/BME/NP_UVI/001"))
            return self._results(self._rooms(unit, cost_type, end))
        key = (cost_type, in_kwh[1] == "true")
        if (
            name in ("CumuConsMonCompSet", "CumuConsumptionMonSet")
            and end.year in self.years_without_data
        ):
            return web.Response(status=400, text=self.error("/BME/NP_UVI/001"))
        if name == "CumuConsMonCompSet":
            return self._results(self._months(key, start, end))
        if name == "CumuConsumptionMonSet":
            assert "/NP_UVI_SRV/" in request.path
            assert "IsWeatherAdjusted eq true" in expression
            return self._results(self._adjusted_months(key, start, min(end, last)))
        if name == "CumuConsLGCompSet":
            self.comparison_calls += 1
            if self.logout_after and self.comparison_calls > self.logout_after:
                self._sessions.clear()
                return web.Response(status=401, text="<html>")
            if end.year in self.years_without_data:
                return web.Response(status=400, text=self.error("/BME/NP_UVI/001"))
            return self._results(self._comparison(key, start, end))
        return web.Response(status=404, text="")

    def _encoded(self, day: date) -> str:
        """Encode a day."""
        return sap_date(day, self.zone)

    def _period(self, unit: str, start: date, end: date) -> dict[str, Any]:
        return {
            "Nutzein": unit,
            "Abdatum": self._encoded(start),
            "Bisdatum": self._encoded(end),
            "IsCalendar": False,
            "Units": {
                "results": [
                    {
                        "UserUnitID": unit,
                        "CostType": cost_type,
                        "Unit": code,
                        "UnitLabel": label,
                        "WeatherAdjustable": cost_type in self.weather_adjustable,
                    }
                    for cost_type, code, label in self.offered_in.get(
                        start.year, self.offered
                    )
                ]
            },
        }

    def consumption(self, key: tuple[str, bool], year: int, month: int) -> float:
        """Return the consumption of one month. Older years are 10 % higher."""
        return self.corrections.get(
            (key[0], year, month),
            self.series[key][0][month - 1] * (1 + (2026 - year) / 10),
        )

    def _months(
        self, key: tuple[str, bool], start: date, end: date
    ) -> list[dict[str, Any]]:
        _, code, label = self.series[key]
        rows = []
        if key[0] in self.delayed and start == self.periods[0][0]:
            end = end.replace(day=1) - timedelta(days=1)
        actual = previous = forecast = 0.0
        has_previous = any(first.year == start.year - 1 for first, _ in self.periods)
        for month in range(start.month, 13):
            day = month_end(start.year, month)
            value = self.consumption(key, start.year, month)
            forecast += value
            previous += self.consumption(key, start.year - 1, month)
            if day <= end:
                actual += value
            rows.append(
                {
                    "Datum": self._encoded(day),
                    "Aktuell": f"{actual:.3f}" if day <= end else "",
                    "Vorjahr": f"{previous:.3f}" if has_previous else "",
                    "Prognose": f"{forecast:.3f}",
                    "Massread": code,
                    "MassreadTxt": label,
                    "IsWeatherAdjusted": False,
                }
            )
        return rows

    def _adjusted_months(
        self, key: tuple[str, bool], start: date, end: date
    ) -> list[dict[str, Any]]:
        """Return single months, 10 % below the measured consumption."""
        _, code, label = self.series[key]
        return [
            {
                "Datum": self._encoded(day),
                "Verbrauch": (
                    f"{self.consumption(key, day.year, day.month) * 0.9:.3f}"
                    if day <= end or self.estimates
                    else ""
                ),
                "Vbkz": "" if day <= end else "E",
                "Massread": code,
                "MassreadTxt": label,
                "IsWeatherAdjusted": not self.ignores_weather,
            }
            for month in range(start.month, 13)
            for day in [month_end(start.year, month)]
        ]

    def comparison(
        self, key: tuple[str, bool], start: date, end: date
    ) -> tuple[float, float]:
        """Return the own value and the average since the start of a period."""
        months = range(start.month, end.month + 1)
        own = sum(self.consumption(key, start.year, month) for month in months)
        # The other flats use the same amount every month.
        average = sum(self.series[key][0]) / 12 * len(months)
        factor = self.comparison_factors.get((end.year, end.month), 1)
        own, average = own * factor, average * factor
        if self.series[key][1] == "MTQ" and key[0] == "KW01":
            return round(own, 2), round(average, 2)
        return float(round(own / 60)), float(round(average / 60))

    def _comparison(
        self, key: tuple[str, bool], start: date, end: date
    ) -> list[dict[str, Any]]:
        label = {"HZ01": "kWh/m²", "KW01": "m³/Nutzeinheit"}.get(
            key[0], "kWh/m²" if key[1] else "m³/m²"
        )
        value, average = self.comparison(key, start, end)
        return [
            {
                "KJahr": False,
                "Vbkz": kind,
                "Verbrauch": f"{own}",
                "LgVerbrauch": f"{average}",
                "Refnutzer": "49" if key[1] else "",
                "Massread": self.series[key][1],
                "MassreadTxt": label,
            }
            for kind, own in (("Y", "0.00"), ("I", value), ("Z", "27.40"))
        ]

    def _rooms(self, unit: str, cost_type: str, end: date) -> list[dict[str, Any]]:
        if self.rooms_ignore_cost_type:
            cost_type = "HZ01"
        return [
            {
                "Nutzein": unit,
                "Bis": self._encoded(end),
                "Kotyp": cost_type,
                "Raum": room,
                "RaumTxt": name,
                "Anteil": self.shares.get(
                    (end.year, end.month, room),
                    self.shares.get((end.year, room), "10.0"),
                ),
                "Verbrauch": value,
                "Massread": "VBW",
                "MassreadTxt": "Einh.",
            }
            for room, name, value in self.rooms.get(cost_type, [])
        ]
