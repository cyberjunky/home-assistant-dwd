[![GitHub Release][releases-shield]][releases]
[![GitHub Activity][commits-shield]][commits]
[![License][license-shield]](LICENSE)
![Project Maintenance][maintenance-shield]

[![Donate via PayPal](https://img.shields.io/badge/Donate-PayPal-blue.svg?style=for-the-badge&logo=paypal)](https://www.paypal.me/cyberjunkynl/)
[![Sponsor on GitHub](https://img.shields.io/badge/Sponsor-GitHub-red.svg?style=for-the-badge&logo=github)](https://github.com/sponsors/cyberjunky)

# Deutscher Wetterdienst (DWD) Integration

A Home Assistant custom integration for the weather of the German weather service, [Deutscher Wetterdienst](https://www.dwd.de). It combines what a station measures with the 10-day MOSMIX forecast for that station, from the free [DWD open data server](https://opendata.dwd.de). No account or API key is needed.

There are about 5,600 stations: dense in Germany, and spread over the rest of the world. Close to 1,000 of them also provide measurements.

> [!NOTE]
> This project is not affiliated with Deutscher Wetterdienst.
> For official weather warnings, use the [DWD Weather Warnings](https://www.home-assistant.io/integrations/dwd_weather_warnings/) integration that comes with Home Assistant.

## Features

- **Weather entity** with the current weather and an hourly, daily and day/night forecast
- **Sensors** for measurements and forecast values, with long-term statistics for the measurements
- **Station finder**: pick a place on the map and get the best matching station, based on distance, elevation and whether it measures the weather
- **Fills the gaps**: when a station does not measure something, or stops reporting, the forecast for the current hour takes over
- **Extra forecast data** for automations: sunshine, global radiation, and the probability of thunderstorms, fog, freezing rain and snow

## Installation

Requires Home Assistant 2026.12 or newer.

### HACS (Recommended)

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=cyberjunky&repository=home-assistant-dwd&category=integration)

Download the integration and restart Home Assistant.

### Manual Installation

Copy the `custom_components/dwd` folder to your `<config>/custom_components/` directory and restart Home Assistant.

### Coming from hg1337/homeassistant-dwd

Both integrations use the domain `dwd`, so they cannot be installed side by side, and existing entries are not migrated. Remove the old integration's entries and its download first, then install this one.

## Configuration

[![Open your Home Assistant instance and start setting up this integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=dwd)

1. Go to **Settings → Devices & Services → Add Integration** and search for "Deutscher Wetterdienst"
2. Choose the location you want the weather for. This defaults to your home
3. Choose a station. The best match is preselected, and you can also type the ID of any other DWD station

Repeat this to add more stations. Use **Reconfigure** to switch an entry to another station while keeping its entities.

### Options

| Source of the current weather | Meaning |
|---|---|
| Measurements, completed with the forecast (default) | Measurements of up to 3 hours old. The forecast fills in what is missing |
| Only measurements | Nothing is filled in. Measurements are shown for up to 12 hours |
| Only the forecast | Ignores the measurements |

This option only affects the weather entity.

## Entities

### Weather

`weather.<station>` supports hourly, daily and twice-daily forecasts. Every hour is the hour that *starts* at its time. The twice-daily forecast splits at 06:00 and 18:00.

The daily values are calculated from the hourly ones. The forecast of today only covers the hours that remain.

### Sensors

Sensors for measurements are only created when the station reports them. If a station starts to report something later, its sensor is added then.

| Sensor | Based on | Enabled by default |
|---|---|---|
| Temperature, humidity, atmospheric pressure | Measurement | Yes |
| Wind speed, wind gust | Measurement | Yes |
| Ground temperature (5 cm), water temperature | Measurement | Yes |
| Precipitation last hour, snow depth | Measurement | Yes |
| Sunshine last hour, global radiation | Measurement | Yes |
| Dew point, wind direction, cloud coverage, cloud base, visibility | Measurement | No |
| Precipitation last 24 hours | Measurement | No |
| Precipitation probability, thunderstorm probability (current hour) | Forecast | Yes |
| Fog, freezing rain and snow probability (current hour) | Forecast | No |
| Next precipitation | Forecast | Yes |
| Precipitation next 24 hours | Forecast | Yes |
| Last measurement, forecast issued | Diagnostic | Yes |

## Actions

### `dwd.get_forecasts_extra`

Returns forecast values that `weather.get_forecasts` has no room for. Set `type` to `hourly` or `daily`.

| Field | Hourly | Daily |
|---|---|---|
| `sunshine_duration` | Minutes | Minutes, total |
| `global_radiation` | W/m², average of the hour | Wh/m², total |
| `visibility` | km | km, lowest |
| `precipitation_probability`, `thunderstorm_probability`, `fog_probability`, `freezing_rain_probability`, `snow_probability` | % | %, highest hour |

A value is `null` when DWD does not provide it for the station.

This example charges a battery at night when little sun is expected the next day:

```yaml
triggers:
  - trigger: time
    at: "23:00:00"
actions:
  - action: dwd.get_forecasts_extra
    target:
      entity_id: weather.stuttgart_echterdingen
    data:
      type: daily
    response_variable: extra
  - condition: template
    value_template: >
      {{ extra['weather.stuttgart_echterdingen'].forecast[1].global_radiation < 1000 }}
  - action: switch.turn_on
    target:
      entity_id: switch.battery_charge_from_grid
```

## Data Updates

The integration checks for new data every 10 minutes, and only downloads what changed. DWD publishes measurements about once an hour, and new forecasts several times a day.

When only the measurements or only the forecast cannot be fetched, the integration keeps using the last known data. Entities only become unavailable when both fail.

## Known Limitations

- Many stations, mostly outside Germany, report only every 3 or 6 hours, and not every value each time.
- DWD leaves out some forecast values for some stations or seasons. The thunderstorm probability of German stations, for example, can be unknown in winter.
- Measurements are automatic and are not checked by DWD before publication.

## Troubleshooting

- **"DWD has no measurements and no forecast for this station"**: DWD may have closed the station. Use **Reconfigure** to choose another one.
- **The weather does not match what you see outside**: try a station with a more similar elevation, or one that has measurements.
- **Something else**: download the diagnostics from the integration's page, enable debug logging, and [open an issue](https://github.com/cyberjunky/home-assistant-dwd/issues).

## Removal

Delete the entries in **Settings → Devices & Services → Deutscher Wetterdienst (DWD)**, then remove the integration in HACS or delete the `custom_components/dwd` folder, and restart Home Assistant.

## Development

```bash
scripts/setup            # Create a virtual environment with all dependencies
scripts/test             # Run the tests
scripts/lint             # Run all checks
scripts/develop          # Start Home Assistant with the integration
scripts/update_stations  # Regenerate the station list from the DWD catalogs
```

## Credits

- Data: Deutscher Wetterdienst, under [its terms of use](https://www.dwd.de/EN/service/legal_notice/legal_notice_node.html)
- This is a rewrite of [homeassistant-dwd](https://github.com/hg1337/homeassistant-dwd) by [@hg1337](https://github.com/hg1337), and like the original it is licensed under the [Apache License 2.0](LICENSE)

[releases-shield]: https://img.shields.io/github/release/cyberjunky/home-assistant-dwd.svg?style=for-the-badge
[releases]: https://github.com/cyberjunky/home-assistant-dwd/releases
[commits-shield]: https://img.shields.io/github/commit-activity/y/cyberjunky/home-assistant-dwd.svg?style=for-the-badge
[commits]: https://github.com/cyberjunky/home-assistant-dwd/commits/main
[license-shield]: https://img.shields.io/github/license/cyberjunky/home-assistant-dwd.svg?style=for-the-badge
[maintenance-shield]: https://img.shields.io/badge/maintainer-cyberjunky-blue.svg?style=for-the-badge
