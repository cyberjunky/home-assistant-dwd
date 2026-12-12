"""Tests for the config flow."""

import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigFlowResult
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.dwd.const import CONF_CURRENT_WEATHER, CONF_STATION_ID, DOMAIN

from .conftest import FORECAST_URL, OBSERVATION_URL, STATION_ID

HOME = {"location": {"latitude": 48.78, "longitude": 9.18}}


def serve(mock: AiohttpClientMocker, station_id: str, observation: bytes, forecast: bytes) -> None:
    """Serve the reports for another station."""
    mock.get(OBSERVATION_URL.replace(STATION_ID, station_id), content=observation)
    mock.get(FORECAST_URL.replace(STATION_ID, station_id), content=forecast)


async def start(hass: HomeAssistant, location: dict[str, object] = HOME) -> ConfigFlowResult:
    """Start a flow and choose a location."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], location)
    assert result["step_id"] == "station"
    return result


def station_field(result: ConfigFlowResult) -> tuple[str, list[dict[str, str]]]:
    """Return the suggested station and the options."""
    ((key, selector),) = result["data_schema"].schema.items()
    return key.description["suggested_value"], selector.config["options"]


@pytest.mark.usefixtures("mock_dwd")
async def test_create_entry(hass: HomeAssistant) -> None:
    """Test the suggested station is the nearest one that measures the weather."""
    result = await start(hass)
    suggested, options = station_field(result)

    assert suggested == "10739"
    assert len(options) == 50
    labels = {option["value"]: option["label"] for option in options}
    assert labels[STATION_ID] == "Stuttgart-Echterdingen (10738): 11 km, +126 m"
    assert any(label.endswith("forecast only") for label in labels.values())

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_STATION_ID: STATION_ID}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Stuttgart-Echterdingen"
    assert result["data"] == {CONF_STATION_ID: STATION_ID}
    assert result["result"].unique_id == STATION_ID


async def test_other_location_in_miles(hass: HomeAssistant) -> None:
    """Test no elevation is shown elsewhere, as only that of home is known."""
    hass.config.units = US_CUSTOMARY_SYSTEM
    result = await start(hass, {"location": {"latitude": 52.1, "longitude": 5.18}})

    _, options = station_field(result)
    assert {"value": "06260", "label": "De Bilt (06260): 0 mi, forecast only"} in options


@pytest.mark.usefixtures("mock_dwd")
async def test_station_that_is_not_listed(
    hass: HomeAssistant, observation: bytes, forecast: bytes, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test a typed station ID is normalized and gets its name from the forecast."""
    serve(aioclient_mock, "X999", observation, forecast)
    aioclient_mock.get(OBSERVATION_URL.replace(STATION_ID, "X999_"), status=404)
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_STATION_ID: " x999 "}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Stuttgart-Echt."
    assert result["data"] == {CONF_STATION_ID: "X999"}


@pytest.mark.parametrize(
    ("station_id", "statuses", "errors"),
    [
        ("../x", (200, 200), {CONF_STATION_ID: "invalid_station_id"}),
        (STATION_ID, (404, 404), {CONF_STATION_ID: "station_not_found"}),
        (STATION_ID, (500, 404), {"base": "cannot_connect"}),
        (STATION_ID, (404, 500), {"base": "cannot_connect"}),
    ],
)
async def test_errors_and_recovery(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    observation: bytes,
    forecast: bytes,
    station_id: str,
    statuses: tuple[int, int],
    errors: dict[str, str],
) -> None:
    """Test errors are shown and the flow can be completed afterwards."""
    aioclient_mock.get(OBSERVATION_URL, status=statuses[0])
    aioclient_mock.get(FORECAST_URL, status=statuses[1])
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_STATION_ID: station_id}
    )
    assert result["errors"] == errors

    aioclient_mock.clear_requests()
    serve(aioclient_mock, STATION_ID, observation, forecast)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_STATION_ID: STATION_ID}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_already_configured(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    """Test a configured station is not offered, and refused when typed."""
    result = await start(hass)
    _, options = station_field(result)
    assert STATION_ID not in {option["value"] for option in options}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_STATION_ID: STATION_ID}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reconfigure(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    mock_dwd: AiohttpClientMocker,
    observation: bytes,
    forecast: bytes,
) -> None:
    """Test switching to another station keeps the entities."""
    serve(mock_dwd, "10739", observation, forecast)
    result = await setup_entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], HOME)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_STATION_ID: "10739"}
    )
    await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    assert setup_entry.unique_id == "10739"
    assert setup_entry.data == {CONF_STATION_ID: "10739"}
    assert hass.states.get("weather.stuttgart_echterdingen").state == "cloudy"


async def test_options(hass: HomeAssistant, setup_entry: MockConfigEntry) -> None:
    """Test changing the source of the current weather takes effect."""
    result = await hass.config_entries.options.async_init(setup_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_CURRENT_WEATHER: "forecast"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert hass.states.get("weather.stuttgart_echterdingen").state == "rainy"
