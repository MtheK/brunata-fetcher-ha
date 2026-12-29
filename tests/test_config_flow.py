"""Tests for setup, options and re-authentication."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import date
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from aiohttp.test_utils import TestClient
from freezegun.api import FrozenDateTimeFactory
from homeassistant.auth.models import User
from homeassistant.components.frontend.storage import async_user_store
from homeassistant.components.recorder import Recorder
from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.const import CONF_EMAIL, CONF_LANGUAGE, CONF_PASSWORD, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
import pytest

from custom_components.brunata_fetcher import config_flow
from custom_components.brunata_fetcher.const import (
    COLD_WATER_FAQ_URL,
    CONF_AVAILABLE_EXTRAS,
    CONF_BASE_URL,
    CONF_COST_HISTORY,
    CONF_EXTRAS,
    CONF_IMPORT_HISTORY,
    CONF_LIGHT,
    CONF_METERS,
    CONF_NOTIFY,
    CONF_PORTAL,
    CONF_REWRITE_STATISTICS,
    CONF_SAP_CLIENT,
    CONF_SCAN_INTERVAL_HOURS,
    CONF_SPREAD_MONTHS,
    CONF_UNITS,
    DOMAIN,
)
from custom_components.brunata_fetcher.language import (
    LANGUAGES,
    async_language_labels,
)

from .common import MockConfigEntry
from .conftest import ALL_EXTRAS, ALL_METERS, defaults, in_sections
from .fake_portal import EMAIL, PASSWORD, SECOND_UNIT, UNIT, USER_ID, FakePortal

WITHOUT_HOT_WATER_KEY = "kw01_native_without_hot_water"
CREDENTIALS = {CONF_EMAIL: f" {EMAIL} ", CONF_PASSWORD: PASSWORD}


async def _to_account(hass: HomeAssistant) -> dict[str, Any]:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PORTAL: "munich"}
    )
    assert result["step_id"] == "account"
    return result


async def _configure(
    hass: HomeAssistant, result: dict[str, Any], data: dict[str, Any]
) -> dict[str, Any]:
    result = await hass.config_entries.flow.async_configure(result["flow_id"], data)
    await hass.async_block_till_done()
    return result


async def test_full_setup(hass: HomeAssistant, portal: FakePortal) -> None:
    """The check offers exactly what the account has."""
    result = await _to_account(hass)
    assert portal.logins == 0
    result = await _configure(hass, result, CREDENTIALS)
    assert result["step_id"] == "data"
    placeholders = result["description_placeholders"]
    assert "Heating (kWh): **3,100 kWh**" in placeholders["values"]
    assert "Hot water (m³): **15.83 m³**" in placeholders["values"]
    assert placeholders["periods"] == "3"
    assert placeholders["start"] == "2024-07-01"
    assert defaults(result, {CONF_IMPORT_HISTORY: True}) == {
        CONF_LIGHT: False,
        CONF_METERS: ALL_METERS,
        CONF_EXTRAS: ALL_EXTRAS,
        CONF_LANGUAGE: "auto",
        CONF_IMPORT_HISTORY: True,
        CONF_COST_HISTORY: "off",
        CONF_SPREAD_MONTHS: False,
        CONF_NOTIFY: True,
        CONF_SCAN_INTERVAL_HOURS: 24,
    }

    query = parse_qs(urlsplit(placeholders["issue_url"]).query)
    [report] = query["report"]
    assert "hz01_kwh (kWh): 11 months in kWh" in report
    assert "HZ01 rooms: 0" in report
    for secret in (EMAIL, PASSWORD, USER_ID, UNIT, "Muster", "3100", "33.4"):
        assert secret not in placeholders["issue_url"]

    result = await _configure(
        hass,
        result,
        in_sections(
            {
                CONF_METERS: ["hz01_kwh", "ww01_native"],
                CONF_EXTRAS: ["previous_forecast"],
                CONF_IMPORT_HISTORY: False,
                CONF_SCAN_INTERVAL_HOURS: 12.0,
            }
        ),
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "BRUdirekt"
    assert result["data"] == {
        CONF_BASE_URL: portal.base_url,
        CONF_SAP_CLIENT: "201",
        CONF_EMAIL: EMAIL,
        CONF_PASSWORD: PASSWORD,
        CONF_AVAILABLE_EXTRAS: ALL_EXTRAS,
    }
    assert result["options"] == {
        CONF_UNITS: [UNIT],
        CONF_LIGHT: False,
        CONF_METERS: ["hz01_kwh", "ww01_native"],
        CONF_EXTRAS: ["previous_forecast"],
        CONF_LANGUAGE: "auto",
        CONF_IMPORT_HISTORY: False,
        CONF_COST_HISTORY: "off",
        CONF_SPREAD_MONTHS: False,
        CONF_NOTIFY: True,
        CONF_SCAN_INTERVAL_HOURS: 12,
        CONF_REWRITE_STATISTICS: False,
    }
    assert hass.states.get("sensor.brudirekt_heating").state == "3100.0"

    # The same account cannot be added twice.
    result = await _configure(hass, await _to_account(hass), CREDENTIALS)
    assert result["reason"] == "already_configured"


async def test_groups(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """Both dialogs have the same groups, open at first and with all texts."""
    setup = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    hass.config_entries.async_update_entry(entry, unique_id="host_other")
    setup = await _configure(hass, setup, {CONF_PORTAL: "munich"})
    setup = await _configure(hass, setup, CREDENTIALS)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    options = await hass.config_entries.options.async_init(entry.entry_id)
    sensors = [CONF_LIGHT, CONF_METERS, CONF_EXTRAS, CONF_LANGUAGE]
    history = [CONF_IMPORT_HISTORY, CONF_COST_HISTORY, CONF_SPREAD_MONTHS]
    updates = [CONF_NOTIFY, CONF_SCAN_INTERVAL_HOURS]
    for result, flow, step, statistics in (
        (setup, "config", "data", []),
        (options, "options", "init", [CONF_REWRITE_STATISTICS]),
    ):
        groups = result["data_schema"].schema
        assert {
            str(name): [str(field) for field in group.schema.schema]
            for name, group in groups.items()
        } == {
            "sensors": sensors,
            "history": history + statistics,
            "updates": updates,
        }
        assert not any(group.options["collapsed"] for group in groups.values())
        for language in ("de", "en"):
            path = Path(config_flow.__file__).parent / f"translations/{language}.json"
            texts = json.loads(path.read_text(encoding="utf-8"))[flow]
            sections = texts["step"][step]["sections"]
            assert list(sections) == [str(name) for name in groups]
            for name, group in groups.items():
                fields = [str(field) for field in group.schema.schema]
                assert sections[str(name)]["name"]
                assert list(sections[str(name)]["data"]) == fields
                assert list(sections[str(name)]["data_description"]) == fields
            assert {"no_meter_selected", "nothing_measured"} <= set(texts["error"])


@pytest.mark.parametrize("language", ["de", "en"])
def test_languages_have_names(language: str) -> None:
    """Every language that can be chosen has a name in the dialogs."""
    path = Path(config_flow.__file__).parent / f"translations/{language}.json"
    options = json.loads(path.read_text(encoding="utf-8"))["selector"]["language"]
    assert tuple(options["options"]) == LANGUAGES


@pytest.mark.parametrize(
    ("profile", "browser", "system", "heating"),
    [
        ({"language": "de"}, "en-US,en;q=0.9", "en", "Heizung"),
        ({"language": "en"}, "de", "de", "Heating"),
        ({"language": "fr"}, "de", "de", "Heating"),
        ({"number_format": "comma"}, "de-AT;q=1.0,en;q=0.5", "en", "Heizung"),
        (None, "en-US,en;q=0.9,de;q=0.8", "de", "Heating"),
        (None, "", "de", "Heizung"),
    ],
    ids=[
        "profile de",
        "profile en",
        "no translation",
        "profile without language",
        "browser",
        "nothing known",
    ],
)
async def test_dialog_language(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    hass_client: Callable[..., Awaitable[TestClient]],
    hass_admin_user: User,
    profile: dict[str, str] | None,
    browser: str,
    system: str,
    heating: str,
) -> None:
    """Names in the dialogs have the language of the texts around them."""
    hass.config.language = system
    hass.config_entries.async_update_entry(entry, unique_id="host_other")
    await hass.config_entries.async_setup(entry.entry_id)
    assert await async_setup_component(hass, "config", {})
    await hass.async_block_till_done()
    if profile:
        store = await async_user_store(hass, hass_admin_user.id)
        await store.async_set_item("language", profile)
    client = await hass_client()

    async def _post(path: str, data: dict[str, Any]) -> dict[str, Any]:
        response = await client.post(
            f"/api/config/config_entries/{path}",
            json=data,
            headers={"Accept-Language": browser},
        )
        assert response.status == 200
        return await response.json()

    def _labels(result: dict[str, Any], name: str) -> list[str]:
        [sensors] = [g for g in result["data_schema"] if g["name"] == "sensors"]
        [field] = [f for f in sensors["schema"] if f["name"] == name]
        return [option["label"] for option in field["selector"]["select"]["options"]]

    result = await _post("flow", {"handler": DOMAIN})
    result = await _post(f"flow/{result['flow_id']}", {CONF_PORTAL: "munich"})
    portal.failures["CumuConsumptionMonSet"] = (500, FakePortal.error("X"))
    result = await _post(f"flow/{result['flow_id']}", CREDENTIALS)
    assert result["step_id"] == "data"
    texts = result["description_placeholders"]
    german = heating == "Heizung"
    value = "3.100" if german else "3,100"
    assert f"- {heating} (kWh): **{value} kWh**" in texts["values"]
    assert texts["start"] == ("01.07.2024" if german else "2024-07-01")
    assert texts["end"] == ("30.11.2026" if german else "2026-11-30")
    adjusted = {"Heizung": "witterungsbereinigt", "Heating": "weather adjusted"}
    assert texts["missing"] == f"{heating} (kWh, {adjusted[heating]})"
    options = await _post("options/flow", {"handler": entry.entry_id})
    automatic = "Wie Home Assistant" if german else "Same as Home Assistant"
    example = {"de": "Heizung", "en": "Heating"}[system]
    for dialog in (result, options):
        assert _labels(dialog, CONF_METERS)[0] == f"{heating} (kWh)"
        # The examples have the language of the sensors instead.
        assert _labels(dialog, CONF_LANGUAGE) == [
            f"{automatic} ({example})",
            "Deutsch (Heizung)",
            "English (Heating)",
        ]


@pytest.mark.parametrize("light", [False, True])
async def test_language_example(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry, light: bool
) -> None:
    """The dialog shows the name that the sensor has after it, but not before."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_LIGHT: light}
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    def _name() -> str:
        state = hass.states.get("sensor.brudirekt_heating")
        return state.attributes["friendly_name"].removeprefix("BRUdirekt ")

    options = hass.config_entries.options
    for language, name in (
        ("de", "Heizung"),
        ("auto", "Heating"),
        ("de", "Heizung"),
        ("en", "Heating"),
    ):
        before = _name()
        result = await options.async_init(entry.entry_id)
        [field] = [
            selector
            for field, selector in result["data_schema"]
            .schema["sensors"]
            .schema.schema.items()
            if field == CONF_LANGUAGE
        ]
        [label] = [
            option["label"]
            for option in field.config["options"]
            if option["value"] == language
        ]
        assert label.endswith(f" ({name})")
        assert _name() == before != name
        data = {**defaults(result), CONF_LANGUAGE: language}
        await options.async_configure(result["flow_id"], in_sections(data))
        await hass.async_block_till_done()
        assert _name() == name


@pytest.mark.parametrize(
    ("key", "examples"),
    [
        ("kw02_native", ["Cold water 2", "Kaltwasser 2"]),
        ("xy01_native", ["Consumption XY01", "Verbrauch XY01"]),
        (None, None),
    ],
)
async def test_language_labels(
    hass: HomeAssistant, key: str | None, examples: list[str] | None
) -> None:
    """The example is a meter of the account, if there is any."""
    labels = await async_language_labels(hass, "en", key)
    assert tuple(labels) == LANGUAGES
    names = ["Same as Home Assistant", "Deutsch", "English"]
    if examples:
        english, german = examples
        names = [
            f"{name} ({example})"
            for name, example in zip(names, (english, german, english), strict=True)
        ]
    assert list(labels.values()) == names


async def test_light_mode(hass: HomeAssistant, portal: FakePortal) -> None:
    """It needs a measured value and remembers the additional sensors."""
    result = await _configure(hass, await _to_account(hass), CREDENTIALS)
    data = defaults(result, {CONF_LIGHT: True})
    adjusted = in_sections({**data, CONF_METERS: ["hz01_kwh_adjusted"]})
    result = await _configure(hass, result, adjusted)
    assert result["errors"] == {"sensors": "nothing_measured"}
    assert defaults(result)[CONF_LIGHT] is True
    assert defaults(result, {CONF_LIGHT: False})[CONF_EXTRAS] == ALL_EXTRAS
    result = await _configure(hass, result, in_sections(data))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"][CONF_METERS] == ALL_METERS
    assert result["options"][CONF_EXTRAS] == ALL_EXTRAS
    assert set(hass.states.async_entity_ids("sensor")) == {
        "sensor.brudirekt_heating",
        "sensor.brudirekt_hot_water",
        "sensor.brudirekt_hot_water_m3",
        "sensor.brudirekt_cold_water",
        "sensor.brudirekt_cold_water_without_hot_water",
        "sensor.brudirekt_data_as_of",
        "sensor.brudirekt_last_successful_update",
    }

    # The options work the same way.
    [entry] = hass.config_entries.async_entries(DOMAIN)
    options = hass.config_entries.options
    result = await options.async_init(entry.entry_id)
    data = defaults(result)
    assert (data[CONF_LIGHT], data[CONF_EXTRAS]) == (True, ALL_EXTRAS)
    adjusted = in_sections({**data, CONF_METERS: ["hz01_kwh_adjusted"]})
    result = await options.async_configure(result["flow_id"], adjusted)
    assert result["errors"] == {"sensors": "nothing_measured"}
    data = {**data, CONF_LIGHT: False, CONF_EXTRAS: ["previous_forecast"]}
    await options.async_configure(result["flow_id"], in_sections(data))
    await hass.async_block_till_done()
    assert hass.states.get("sensor.brudirekt_heating_forecast")
    assert hass.states.get("sensor.brudirekt_heating_weather_adjusted")

    # The dialog does not send hidden fields.
    result = await options.async_init(entry.entry_id)
    data = {**defaults(result), CONF_LIGHT: True}
    del data[CONF_EXTRAS]
    await options.async_configure(result["flow_id"], in_sections(data))
    await hass.async_block_till_done()
    assert entry.options[CONF_LIGHT] is True
    assert entry.options[CONF_EXTRAS] == ["previous_forecast"]


@pytest.mark.skipif(
    config_flow.VisibleOptional is None, reason="needs Home Assistant 2026.11"
)
async def test_extras_hidden_in_light_mode(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """Only the additional sensors disappear, in both dialogs."""
    hass.config_entries.async_update_entry(entry, unique_id="host_other")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    setup = await _configure(hass, await _to_account(hass), CREDENTIALS)
    options = await hass.config_entries.options.async_init(entry.entry_id)
    for result in (setup, options):
        assert {
            str(field): field.visible
            for group in result["data_schema"].schema.values()
            for field in group.schema.schema
            if getattr(field, "visible", None) is not None
        } == {CONF_EXTRAS: {"field": CONF_LIGHT, "value": False}}


async def test_abandoned_dialog(hass: HomeAssistant, portal: FakePortal) -> None:
    """A dialog that was never finished does not block the next one."""
    abandoned = await _configure(hass, await _to_account(hass), CREDENTIALS)
    result = await _configure(hass, await _to_account(hass), CREDENTIALS)
    assert (abandoned["step_id"], result["step_id"]) == ("data", "data")
    result = await _configure(hass, result, in_sections(defaults(result)))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert hass.config_entries.flow.async_progress() == []
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_rooms_only_offered_if_present(
    hass: HomeAssistant, portal: FakePortal
) -> None:
    """Rooms and heat cost allocator units come from the portal."""
    portal.rooms["HZ02"] = [("001", "Bad", "12")]
    portal.offered = [("HZ02", "VBW", "Einh."), ("XY01", "ABC", "Stk")]
    portal.series[("HZ02", False)] = ([10.0] * 12, "VBW", "Einh.")
    portal.series[("XY01", False)] = ([1.0] * 12, "ABC", "Stk")
    result = await _configure(hass, await _to_account(hass), CREDENTIALS)
    assert result["description_placeholders"]["values"] == (
        "- Heating 2 (Einh.): **110.0 Einh.**\n- Consumption XY01 (Stk): **11.0 Stk**"
    )
    result = await _configure(
        hass,
        result,
        in_sections(
            {
                CONF_METERS: ["hz02_native", "xy01_native"],
                CONF_EXTRAS: ["rooms"],
                CONF_IMPORT_HISTORY: True,
                CONF_SCAN_INTERVAL_HOURS: 24,
            }
        ),
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    state = hass.states.get("sensor.brudirekt_heating_2_bad")
    assert (state.state, state.attributes["unit_of_measurement"]) == ("12.0", "Einh.")
    assert "device_class" not in state.attributes
    assert hass.states.get("sensor.brudirekt_consumption_xy01").state == "11.0"


@pytest.mark.parametrize(
    ("step", "status", "body", "error"),
    [
        ("CredentialSet", 400, FakePortal.error("X"), "invalid_auth"),
        ("CredentialSet", 500, FakePortal.error("X"), "login_rejected"),
        ("CredentialSet", 503, "", "cannot_connect"),
        ("DatesSet", 503, "", "cannot_connect"),
    ],
)
async def test_errors_can_be_corrected(
    hass: HomeAssistant,
    portal: FakePortal,
    step: str,
    status: int,
    body: str,
    error: str,
) -> None:
    """The form stays open and keeps the e-mail address."""
    portal.failures[step] = (status, body)
    result = await _configure(hass, await _to_account(hass), CREDENTIALS)
    assert result["errors"] == {"base": error}
    assert portal.logins == 1
    portal.failures.clear()
    result = await _configure(hass, result, CREDENTIALS)
    assert result["step_id"] == "data"
    result = await _configure(
        hass,
        result,
        in_sections(
            {
                CONF_METERS: [],
                CONF_IMPORT_HISTORY: True,
                CONF_SCAN_INTERVAL_HOURS: 24,
            }
        ),
    )
    assert result["errors"] == {"sensors": "no_meter_selected"}


async def test_incomplete_answers(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """The user sees what could not be read and can add it later."""
    await hass.config_entries.async_remove(entry.entry_id)
    portal.rooms["HZ01"] = [("001", "Bad", "12")]
    portal.failures["CumuConsumptionRoomSet"] = (200, "<html>")
    portal.failures["CumuConsLGCompSet"] = (200, "<html>")
    portal.failures["CumuConsumptionMonSet"] = (500, FakePortal.error("X"))
    result = await _configure(hass, await _to_account(hass), CREDENTIALS)
    assert result["step_id"] == "data"
    assert result["errors"] == {"base": "incomplete"}
    assert result["description_placeholders"]["missing"] == (
        "Comparison with the property, Heating (kWh, weather adjusted), "
        "Consumption per room"
    )
    selected = defaults(result)
    assert "hz01_kwh_adjusted" not in selected[CONF_METERS]
    assert not {"rooms", "property_percent"} & set(selected[CONF_EXTRAS])
    result = await _configure(hass, result, in_sections(selected))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]

    async def offered() -> set[str]:
        dialog = await hass.config_entries.options.async_init(entry.entry_id)
        [extras] = [
            selector.config["options"]
            for field, selector in dialog["data_schema"]
            .schema["sensors"]
            .schema.schema.items()
            if field == CONF_EXTRAS
        ]
        hass.config_entries.options.async_abort(dialog["flow_id"])
        return set(extras)

    async def reconfigure() -> dict[str, Any]:
        return await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
        )

    assert "rooms" not in await offered()
    result = await reconfigure()
    result = await _configure(hass, result, CREDENTIALS)
    assert result["reason"] == "reconfigure_incomplete"
    portal.failures = {"CumuConsumptionRoomSet": (503, "")}
    result = await reconfigure()
    result = await _configure(hass, result, CREDENTIALS)
    assert result["errors"] == {"base": "cannot_connect"}
    portal.failures.clear()
    result = await _configure(hass, result, CREDENTIALS)
    assert result["reason"] == "reconfigure_successful"
    assert await offered() == {*ALL_EXTRAS, "rooms", "rooms_adjusted"}
    # It is only offered. The selection of the user stays.
    assert "rooms" not in entry.options[CONF_EXTRAS]

    # A problem does not hide what was found before.
    portal.failures["CumuConsumptionRoomSet"] = (400, FakePortal.error("X"))
    result = await reconfigure()
    result = await _configure(hass, result, CREDENTIALS)
    assert result["reason"] == "reconfigure_successful"
    assert "rooms" in await offered()


async def test_reconfigure_with_a_wrong_answer(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """Nothing is saved, and the problem can be reported."""
    portal.failures["DatesSet"] = (200, "<html>")
    before = dict(entry.data)
    result = await entry.start_reconfigure_flow(hass)
    result = await _configure(hass, result, CREDENTIALS)
    assert result["reason"] == "portal_check_failed"
    assert dict(entry.data) == before


async def test_unexpected_answer_is_reported(
    hass: HomeAssistant, portal: FakePortal
) -> None:
    """The report has the code but no personal data."""
    portal.failures["DatesSet"] = (500, FakePortal.error("/BME/KP_MSG_CORE/224"))
    result = await _configure(hass, await _to_account(hass), CREDENTIALS)
    assert result["reason"] == "portal_check_failed"
    report = result["description_placeholders"]["report"]
    assert "Problem: /BME/KP_MSG_CORE/224" in report
    assert "periods: HTTP 500" in report
    assert UNIT not in report


async def test_setup_in_january(
    hass: HomeAssistant, portal: FakePortal, freezer: FrozenDateTimeFactory
) -> None:
    """A new year that the portal cannot answer for yet does not hide anything."""
    portal.rooms["HZ01"] = [("001", "Bad", "12")]
    portal.periods = [
        (date(2027, 1, 1), date(2027, 1, 31)),
        (date(2026, 1, 1), date(2026, 12, 31)),
    ]
    portal.years_without_data = portal.years_without_rooms = {2027}
    portal.offered_in[2027] = [("HZ01", "KWH", "kWh")]
    freezer.move_to("2027-01-10 12:00:00")
    result = await _configure(hass, await _to_account(hass), CREDENTIALS)
    values = result["description_placeholders"]["values"]
    assert "Heating (kWh): **3,750 kWh**" in values
    assert "Cold water (m³): **36.40 m³**" in values
    selected = defaults(result)
    assert selected[CONF_METERS] == ALL_METERS
    assert {"previous_forecast", "property_percent", "rooms", "rooms_adjusted"} <= set(
        selected[CONF_EXTRAS]
    )
    result = await _configure(hass, result, in_sections(selected))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert hass.states.get("sensor.brudirekt_heating").state == "3750.0"
    assert hass.states.get("sensor.brudirekt_heating_bad").state == "375.0"


async def test_no_meters(hass: HomeAssistant, portal: FakePortal) -> None:
    """An account without readable data cannot be set up."""
    portal.failures["CumuConsMonCompSet"] = (500, FakePortal.error("/BME/X/9"))
    portal.failures["CumuConsumptionMonSet"] = (500, FakePortal.error("/BME/X/9"))
    result = await _configure(hass, await _to_account(hass), CREDENTIALS)
    assert result["reason"] == "no_meters"
    assert "error /BME/X/9" in result["description_placeholders"]["report"]


async def test_other_portal(hass: HomeAssistant, portal: FakePortal) -> None:
    """Another address is checked before credentials are requested."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await _configure(hass, result, {CONF_PORTAL: "other"})
    assert result["step_id"] == "portal_url"
    result = await _configure(hass, result, {CONF_URL: "http://unsafe.example.de"})
    assert result["errors"] == {CONF_URL: "invalid_url"}

    portal.sap_client = "301"
    portal.failures["metadata"] = (503, "")
    with pytest.MonkeyPatch.context() as patcher:
        patcher.setattr(
            "custom_components.brunata_fetcher.config_flow.parse_portal_url",
            lambda _: __import__(
                "custom_components.brunata_fetcher.api", fromlist=["Portal"]
            ).Portal(portal.base_url),
        )
        result = await _configure(hass, result, {CONF_URL: "https://x.example.de"})
        assert result["errors"] == {"base": "cannot_connect"}
        portal.failures.clear()
        result = await _configure(hass, result, {CONF_URL: "https://x.example.de"})
        assert result["step_id"] == "account"
        result = await _configure(hass, result, CREDENTIALS)
        assert result["step_id"] == "data"

        portal.supported = False
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await _configure(hass, result, {CONF_PORTAL: "other"})
        logins = portal.logins
        result = await _configure(hass, result, {CONF_URL: "https://x.example.de"})
    assert result["reason"] == "unsupported_portal"
    assert result["description_placeholders"]["code"] == "no_sap_service"
    assert portal.logins == logins


async def test_known_portal_down(hass: HomeAssistant, portal: FakePortal) -> None:
    """The first step can be repeated."""
    portal.failures["metadata"] = (503, "")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await _configure(hass, result, {CONF_PORTAL: "munich"})
    assert result["errors"] == {"base": "cannot_connect"}
    assert result["step_id"] == "user"


async def test_several_units(hass: HomeAssistant, portal: FakePortal) -> None:
    """Flats can be selected and get devices of their own."""
    portal.units = [UNIT, SECOND_UNIT]
    result = await _configure(hass, await _to_account(hass), CREDENTIALS)
    assert result["step_id"] == "units"
    result = await _configure(hass, result, {CONF_UNITS: []})
    assert result["errors"] == {CONF_UNITS: "nothing_selected"}
    result = await _configure(hass, result, {CONF_UNITS: [UNIT, SECOND_UNIT]})
    assert result["step_id"] == "data"
    result = await _configure(
        hass,
        result,
        in_sections(
            {
                CONF_METERS: ["hz01_kwh"],
                CONF_EXTRAS: [],
                CONF_IMPORT_HISTORY: True,
                CONF_SCAN_INTERVAL_HOURS: 24,
            }
        ),
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert hass.states.get("sensor.brudirekt_001_heating")
    assert hass.states.get("sensor.brudirekt_002_heating")


async def test_dialog_open_for_a_long_time(
    hass: HomeAssistant, portal: FakePortal
) -> None:
    """The session has ended when the user has chosen the flats."""
    portal.units = [UNIT, SECOND_UNIT]
    result = await _configure(hass, await _to_account(hass), CREDENTIALS)
    portal._sessions.clear()
    result = await _configure(hass, result, {CONF_UNITS: [UNIT]})
    assert (result["step_id"], result["errors"]) == ("data", {})
    assert portal.logins == 2
    # There is only one attempt.
    result = await _configure(hass, await _to_account(hass), CREDENTIALS)
    portal.failures["DatesSet"] = (401, "<html>")
    result = await _configure(hass, result, {CONF_UNITS: [UNIT]})
    assert result["reason"] == "portal_check_failed"
    assert portal.logins == 4


async def test_options(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """Changed options are applied and unselected sensors disappear."""
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.brudirekt_cold_water")
    before = len(er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id))

    result = await hass.config_entries.options.async_init(entry.entry_id)
    invalid = await hass.config_entries.options.async_configure(
        result["flow_id"],
        in_sections(
            {
                CONF_METERS: [],
                CONF_IMPORT_HISTORY: True,
                CONF_SCAN_INTERVAL_HOURS: 24,
                CONF_REWRITE_STATISTICS: False,
            }
        ),
    )
    assert invalid["errors"] == {"sensors": "no_meter_selected"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        in_sections(
            {
                CONF_METERS: ["hz01_kwh"],
                CONF_EXTRAS: ["property_average"],
                CONF_IMPORT_HISTORY: False,
                CONF_SCAN_INTERVAL_HOURS: 48,
                CONF_REWRITE_STATISTICS: True,
            }
        ),
    )
    await hass.async_block_till_done()
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "saved")
    assert entry.options[CONF_UNITS] == [UNIT]
    assert hass.states.get("sensor.brudirekt_cold_water") is None
    assert hass.states.get("sensor.brudirekt_heating")
    assert hass.states.get("sensor.brudirekt_heating_forecast") is None
    after = len(er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id))
    assert after < before
    assert entry.runtime_data.update_interval.total_seconds() == 48 * 3600


async def test_option_enabled_later(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """A sensor that is added later has a value immediately."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_EXTRAS: []}
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert portal.logins == 1
    data = {
        CONF_METERS: entry.options[CONF_METERS],
        CONF_EXTRAS: ["property_average"],
        CONF_IMPORT_HISTORY: True,
        CONF_SCAN_INTERVAL_HOURS: 24,
        CONF_REWRITE_STATISTICS: False,
    }
    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        result["flow_id"], in_sections(data)
    )
    await hass.async_block_till_done()
    average = hass.states.get("sensor.brudirekt_heating_property_average")
    assert average.state == "57.0"
    assert portal.logins == 2

    # Another interval does not need new data.
    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        result["flow_id"], in_sections({**data, CONF_SCAN_INTERVAL_HOURS: 48})
    )
    await hass.async_block_till_done()
    assert portal.logins == 2


def _water_note(result: dict[str, Any]) -> str:
    """Return the box about the hot water in the cold water."""
    return result["description_placeholders"]["water_note"]


@pytest.mark.parametrize(
    ("language", "title", "choice"),
    [
        ("de", "Kaltwasser enthält auch das Warmwasser", "ohne Warmwasser"),
        ("en", "Cold water includes the hot water", "without hot water"),
    ],
)
async def test_water_note(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    language: str,
    title: str,
    choice: str,
) -> None:
    """Both dialogs warn that hot water could count twice and tell the source."""
    hass.config.language = language
    hass.config_entries.async_update_entry(entry, unique_id="host_other")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    setup = await _configure(hass, await _to_account(hass), CREDENTIALS)
    options = await hass.config_entries.options.async_init(entry.entry_id)
    for result, flow, step in ((setup, "config", "data"), (options, "options", "init")):
        note = _water_note(result)
        assert note.startswith(f'<ha-alert alert-type="warning" title="{title}">')
        assert note.endswith("</ha-alert>")
        assert choice in note
        assert f"]({COLD_WATER_FAQ_URL})" in note
        path = Path(config_flow.__file__).parent / f"translations/{language}.json"
        texts = json.loads(path.read_text(encoding="utf-8"))
        assert "{water_note}" in texts[flow]["step"][step]["description"]
        assert defaults(result)[CONF_METERS] == ALL_METERS


@pytest.mark.parametrize("language", ["de", "en"])
async def test_prices_note(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry, language: str
) -> None:
    """Both dialogs tell at the historical costs where prices can be entered."""
    hass.config.language = language
    hass.config_entries.async_update_entry(entry, unique_id="host_other")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    path = Path(config_flow.__file__).parent / f"translations/{language}.json"
    texts = json.loads(path.read_text(encoding="utf-8"))
    button = texts["config_subentries"]["prices"]["initiate_flow"]["user"]
    setup = await _configure(hass, await _to_account(hass), CREDENTIALS)
    options = await hass.config_entries.options.async_init(entry.entry_id)
    for result, flow, step in ((setup, "config", "data"), (options, "options", "init")):
        note = result["description_placeholders"]["prices_note"]
        assert note.startswith('<ha-alert alert-type="info" title="')
        assert note.endswith("</ha-alert>")
        assert f"**{button}**" in note
        history = texts[flow]["step"][step]["sections"]["history"]
        assert history["data"]["cost_history"] in note
        assert "{prices_note}" in history["data_description"]["cost_history"]


@pytest.mark.parametrize(
    "offered",
    [
        [("KW01", "MTQ", "m³")],
        [("KW01", "MTQ", "m³"), ("WW01", "KWH", "kWh")],
        [("WW01", "KWH", "kWh"), ("WW01", "MTQ", "m³")],
        # It is not known which ones belong together.
        [("KW01", "MTQ", "m³"), ("WW01", "MTQ", "m³"), ("WW02", "MTQ", "m³")],
    ],
    ids=["cold water", "hot water in kWh", "hot water", "several meters"],
)
async def test_hot_water_not_separable(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    offered: list[tuple[str, str, str]],
) -> None:
    """Without exactly one value of each kind there is nothing to calculate."""
    portal.offered = offered
    portal.series[("WW02", False)] = portal.series[("WW01", False)]
    hass.config_entries.async_update_entry(entry, unique_id="host_other")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    setup = await _configure(hass, await _to_account(hass), CREDENTIALS)
    options = await hass.config_entries.options.async_init(entry.entry_id)
    for result in (setup, options):
        assert _water_note(result) == ""
        assert WITHOUT_HOT_WATER_KEY not in defaults(result)[CONF_METERS]
    assert not hass.states.get("sensor.brudirekt_cold_water_without_hot_water")


@pytest.mark.parametrize("light", [False, True])
async def test_without_hot_water_enabled_later(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry, light: bool
) -> None:
    """The sensor is offered after an update and needs no new data."""
    old = [key for key in ALL_METERS if key != WITHOUT_HOT_WATER_KEY]
    if light:
        old.remove("hz01_kwh_adjusted")
    options = {**entry.options, CONF_METERS: old, CONF_LIGHT: light}
    hass.config_entries.async_update_entry(entry, options=options)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entity_id = "sensor.brudirekt_cold_water_without_hot_water"

    async def select(meters: list[str]) -> list[str]:
        result = await hass.config_entries.options.async_init(entry.entry_id)
        before: list[str] = defaults(result)[CONF_METERS]
        data = {
            CONF_LIGHT: light,
            CONF_METERS: meters,
            CONF_IMPORT_HISTORY: True,
            CONF_SCAN_INTERVAL_HOURS: 24,
            CONF_REWRITE_STATISTICS: False,
        }
        if not light:
            data[CONF_EXTRAS] = ALL_EXTRAS
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], in_sections(data)
        )
        # Without the recorder, there is no history.
        assert result["reason"] == "saved"
        await hass.async_block_till_done()
        return before

    def value() -> float:
        return float(hass.states.get(entity_id).state)

    assert not hass.states.get(entity_id)
    calls = portal.calls.copy()
    assert await select([*old, WITHOUT_HOT_WATER_KEY]) == old
    assert value() == pytest.approx(17.57)
    assert (portal.logins, portal.calls) == (1, calls)

    # It does not need the sensors it is calculated from.
    await select([WITHOUT_HOT_WATER_KEY, "ww01_native"])
    assert value() == pytest.approx(17.57)
    assert not hass.states.get("sensor.brudirekt_cold_water")
    assert hass.states.get("sensor.brudirekt_hot_water_m3")
    await select([WITHOUT_HOT_WATER_KEY])
    assert value() == pytest.approx(17.57)
    assert not hass.states.get("sensor.brudirekt_hot_water_m3")
    await entry.runtime_data.async_refresh()
    assert value() == pytest.approx(17.57)
    # Selected when the stored data does not have both meters
    await select(["hz01_kwh"])
    await entry.runtime_data.async_refresh()
    assert not hass.states.get(entity_id)
    await select(["hz01_kwh", WITHOUT_HOT_WATER_KEY])
    assert value() == pytest.approx(17.57)


async def test_update_from_first_version(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    """Stored data of 0.1.0 is still used and new extras are offered."""
    portal.rooms["HZ01"] = [("BAD", "Bad", "5")]
    portal.rooms_ignore_cost_type = True
    old = ["previous_forecast", "property_average", "property_percent", "rooms"]
    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, CONF_AVAILABLE_EXTRAS: old},
        options={**entry.options, CONF_EXTRAS: old},
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert await hass.config_entries.async_unload(entry.entry_id)
    # Fields that did not exist
    [unit] = hass_storage[f"{DOMAIN}.{entry.entry_id}"]["data"]["units"]
    del unit["room_shares"], unit["comparisons"]
    for meter in unit["meters"].values():
        del meter["month_comparison"], meter["last_month"]
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert portal.logins == 1
    assert hass.states.get("sensor.brudirekt_heating").state == "3100.0"

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert defaults(result)[CONF_EXTRAS] == old
    options = {
        CONF_METERS: entry.options[CONF_METERS],
        CONF_EXTRAS: [*old, "property_percent_month", "rooms_adjusted"],
        CONF_IMPORT_HISTORY: True,
        CONF_SCAN_INTERVAL_HOURS: 24,
        CONF_REWRITE_STATISTICS: False,
    }
    await hass.config_entries.options.async_configure(
        result["flow_id"], in_sections(options)
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    state = hass.states.get("sensor.brudirekt_heating_bad_weather_adjusted")
    assert state.state == "279.0"
    [data] = entry.runtime_data.data.units.values()
    assert len(data.room_shares) == 29
    assert len(data.comparisons["hz01_kwh"]) == 29


async def test_reauth(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """A new password is checked before it is stored."""
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "credentials"
    result = await _configure(hass, result, {CONF_EMAIL: EMAIL, CONF_PASSWORD: "x"})
    assert result["errors"] == {"base": "invalid_auth"}
    portal.password = "neu"
    result = await _configure(hass, result, {CONF_EMAIL: EMAIL, CONF_PASSWORD: "neu"})
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_PASSWORD] == "neu"


async def test_reconfigure_other_account(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """Credentials of another account would mix up the data."""
    hass.config_entries.async_update_entry(entry, unique_id="host_other")
    result = await entry.start_reconfigure_flow(hass)
    result = await _configure(hass, result, CREDENTIALS)
    assert result["reason"] == "wrong_account"


async def test_portal_of_property_managers(
    hass: HomeAssistant, portal: FakePortal
) -> None:
    """Residents who enter this address get the right portal."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await _configure(hass, result, {CONF_PORTAL: "other"})
    result = await _configure(
        hass, result, {CONF_URL: "https://portal.brunata-muenchen.de/anmeldung/"}
    )
    assert result["step_id"] == "account"
    result = await _configure(hass, result, CREDENTIALS)
    assert result["step_id"] == "data"
    assert portal.logins == 1
