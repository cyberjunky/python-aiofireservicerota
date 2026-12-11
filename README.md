# aiofireservicerota

Asynchronous Python client for the [FireServiceRota](https://www.fireservicerota.co.uk) and [BrandweerRooster](https://www.brandweerrooster.nl) API, the rostering services used by fire brigades.

> **Unofficial.** An independent project, not affiliated with, endorsed by or sponsored by FireServiceRota or BrandweerRooster. A subscription and an account are required.

## Features

- **Async:** built on aiohttp; bring your own session.
- **Signs in once:** exchange the password for tokens with `login()` and store the tokens. Expired access tokens are refreshed automatically, and the new tokens are passed to your callback.
- **Availability schedule:** read your availability for any period, at each station you belong to, including standby duty (kazernedienst).
- **Change your availability:** make yourself available or unavailable for a period, with a reason (availability code) and comment, or clear a change again.
- **Typed:** dataclasses for every result, and specific exceptions.

For the older, synchronous package with incidents and pagers, see [pyfireservicerota](https://github.com/cyberjunky/python-fireservicerota).

## Installation

```bash
pip install aiofireservicerota
```

## Usage

```python
import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import aiohttp

from aiofireservicerota import (
    BRANDWEERROOSTER,
    FireServiceRota,
    FireServiceRotaScheduleWarningError,
)

AMS = ZoneInfo("Europe/Amsterdam")


def save_tokens(tokens: dict) -> None:
    """Store the tokens: they replace the password."""
    print("New tokens")


async def main() -> None:
    async with aiohttp.ClientSession() as session:
        fsr = FireServiceRota(session, BRANDWEERROOSTER, on_tokens=save_tokens)
        await fsr.login("you@example.com", "password")
        # Next time: FireServiceRota(session, BRANDWEERROOSTER, tokens=stored)

        membership = (await fsr.get_memberships())[0]
        station = await fsr.get_group(membership.group_id)
        print("Station:", station.name)

        for interval in await fsr.get_schedule(
            membership.id,
            datetime(2026, 12, 12, tzinfo=AMS),
            datetime(2026, 12, 19, tzinfo=AMS),
        ):
            print(interval.start, interval.end, interval.available, interval.kind)

        try:
            await fsr.set_availability(
                membership.id,
                datetime(2026, 12, 12, 14, tzinfo=AMS),
                datetime(2026, 12, 12, 18, tzinfo=AMS),
                False,
                comments="Verjaardag",
            )
        except FireServiceRotaScheduleWarningError as err:
            print("Refused, the station would be short:", err)

        # Undo it: the recurring schedule applies again
        await fsr.clear_availability(
            membership.id,
            datetime(2026, 12, 12, 14, tzinfo=AMS),
            datetime(2026, 12, 12, 18, tzinfo=AMS),
        )


asyncio.run(main())
```

All times must have a time zone. `get_schedule()` returns the intervals that overlap the period, sorted, with neighbouring intervals of the same availability joined. `kind` says what decides the availability of an interval: `standby_duty`, `exception` (a change, such as one made with `set_availability()`) or `recurring` (the weekly schedule).

## Methods

| Method | Returns |
|---|---|
| `login(username, password)` | The tokens |
| `refresh_tokens()` | New tokens; normally not needed, requests refresh by themselves |
| `get_current_user()` | The user, as the API returns it |
| `get_memberships()` | `list[Membership]`: one per station |
| `get_group(group_id)` | `Group`: the station's name |
| `get_availability_codes()` | `list[AvailabilityCode]`: reasons such as holiday |
| `get_schedule(membership_id, start, end)` | `list[ScheduleInterval]` |
| `set_availability(membership_id, start, end, available, *, comments, availability_code_id, ignore_schedule_warnings)` | The saved change |
| `clear_availability(membership_id, start, end, *, ignore_schedule_warnings)` | The saved change |

## Exceptions

| Exception | When raised |
|---|---|
| `FireServiceRotaError` | Any failed request. `status` is the HTTP status, or `None` without a response |
| `FireServiceRotaConnectionError` | No connection, a timeout, or a server error (5xx): try again later |
| `FireServiceRotaAuthenticationError` | Wrong credentials, or the tokens no longer work: sign in again |
| `FireServiceRotaScheduleWarningError` | A change would leave the station short of people; pass `ignore_schedule_warnings=True` to save it anyway |

## Development

```bash
uv venv -p 3.14 .venv
uv pip install -p .venv/bin/python -e '.[dev]'
make lint test
```

## License

MIT, see [LICENSE](LICENSE).
