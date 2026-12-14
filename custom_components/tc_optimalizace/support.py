"""Připomínka podpory projektu (GitHub Sponsors) jednou za 30 dní.

Stejný soubor používají všechny integrace K4B Labs. Upozornění se dá zavřít a vypnout
volbou „Připomínat podporu projektu“ v nastavení integrace. První se ukáže až 30 dní
po instalaci.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

CONF_SUPPORT_REMINDER = "support_reminder"
SPONSORS_URL = "https://github.com/sponsors/k4b-labs"
REMIND_EVERY = timedelta(days=30)
CHECK_EVERY = timedelta(hours=6)

_TEXT = {
    "cs": (
        "Podpořte {name}",
        "Líbí se vám moje práce na integraci **{name}**? Budu rád za jakoukoli podporu. ❤️\n\n"
        "[![Podpořit na GitHub Sponsors](https://img.shields.io/badge/Podpořit_na-GitHub_Sponsors-ea4aaa"
        "?style=for-the-badge&logo=githubsponsors&logoColor=white)]({url})\n\n"
        "[Podpořit na GitHub Sponsors]({url}) · jednorázově i měsíčně, bez poplatků.\n\n"
        "*Připomínka se ukáže jednou za měsíc. Vypnete ji v Nastavení → Zařízení a služby → "
        "{name} → Nastavit (Připomínat podporu projektu).*",
    ),
    "en": (
        "Support {name}",
        "Do you like my work on **{name}**? Any support is appreciated. ❤️\n\n"
        "[![Sponsor on GitHub Sponsors](https://img.shields.io/badge/Sponsor_on-GitHub_Sponsors-ea4aaa"
        "?style=for-the-badge&logo=githubsponsors&logoColor=white)]({url})\n\n"
        "[Sponsor on GitHub Sponsors]({url}) · one-time or monthly, no fees.\n\n"
        "*This reminder shows once a month. Turn it off in Settings → Devices & services → "
        "{name} → Configure (Remind me about supporting the project).*",
    ),
}


async def async_setup_support(hass: HomeAssistant, domain: str, name: str) -> None:
    """Spustí hlídání připomínky (jednou za běh HA, i při více položkách integrace)."""
    key = f"{domain}_support_reminder"
    if key in hass.data:
        return
    hass.data[key] = True
    store: Store = Store(hass, 1, f"{domain}.support")
    data = await store.async_load() or {}
    if "next" not in data:
        data["next"] = (dt_util.utcnow() + REMIND_EVERY).isoformat()
        await store.async_save(data)

    async def _check(_now: datetime | None = None) -> None:
        entries = hass.config_entries.async_entries(domain)
        if not entries or any(e.options.get(CONF_SUPPORT_REMINDER, True) is False for e in entries):
            return
        due = dt_util.parse_datetime(data.get("next", "")) or dt_util.utcnow()
        if dt_util.utcnow() < due:
            return
        lang = "cs" if (hass.config.language or "").lower().startswith(("cs", "sk")) else "en"
        title, msg = _TEXT[lang]
        persistent_notification.async_create(
            hass, msg.format(name=name, url=SPONSORS_URL), title.format(name=name), f"{domain}_support")
        data["next"] = (dt_util.utcnow() + REMIND_EVERY).isoformat()
        await store.async_save(data)

    @callback
    def _tick(now: datetime) -> None:
        hass.async_create_task(_check(now))

    async_track_time_interval(hass, _tick, CHECK_EVERY)
    hass.async_create_task(_check())
