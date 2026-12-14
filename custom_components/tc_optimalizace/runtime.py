"""Propojení jádra (Tracker, Optimizer) s Home Assistant: čtení entit, zápisy do TČ, ukládání."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_BIV_KW, CONF_EL_POWER, CONTROL_KEYS, DEFAULTS, DOMAIN, INPUTS, MODE_MEASURE, MODE_NAMES, NAME,
    SAVE_SECONDS, STORAGE_VERSION, TICK_SECONDS,
)
from . import dhw as dhw_obs
from . import night as night_obs
from .optimizer import LEVERS, STATUS_NAMES, Optimizer, band_of
from .tracker import summarize

_LOGGER = logging.getLogger(__name__)
WRITE_GAP = timedelta(seconds=90)      # nejdřív za tolik znovu zapsat stejnou entitu
WRITE_TIMEOUT = 180
NOTIFY_ID = f"{DOMAIN}_navrh"


def store_for(hass: HomeAssistant, entry_id: str) -> Store:
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}")


def parse_state(st: State | None) -> Any:
    if st is None or st.state in (STATE_UNAVAILABLE, STATE_UNKNOWN, "", None):
        return None
    if st.domain in ("binary_sensor", "switch", "input_boolean"):
        return st.state == "on"
    if st.domain == "select":
        return st.state
    try:
        return float(st.state)
    except (TypeError, ValueError):
        return None


def entity_map(entry: ConfigEntry) -> dict[str, str]:
    conf = {**entry.data, **entry.options}
    m = {k: conf.get(k, v) for k, v in INPUTS.items()}
    if conf.get(CONF_EL_POWER):
        m["el_power"] = conf[CONF_EL_POWER]
    return {k: v for k, v in m.items() if v}


def settings(entry: ConfigEntry) -> dict:
    conf = {**entry.data, **entry.options}
    return {k: conf.get(k, v) for k, v in DEFAULTS.items()}


class Runtime:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        from .tracker import Tracker
        self.hass = hass
        self.entry = entry
        self.ents = entity_map(entry)
        self.cfg = settings(entry)
        tz = dt_util.get_default_time_zone()
        self.tracker = Tracker(tz, float(self.cfg[CONF_BIV_KW]))
        self.opt = Optimizer(self.cfg, tz)
        self.store = store_for(hass, entry.entry_id)
        self.unsubs: list = []
        self.last_write: dict[str, datetime] = {}
        self.inflight: set[str] = set()
        self.write_lock = asyncio.Lock()
        self.desired: dict | None = None
        self.snap: dict[str, Any] = {}
        self.warned: set[str] = set()
        self.signal = f"{DOMAIN}_{entry.entry_id}_update"

    # ------------------------------------------------------------ start / stop
    async def async_start(self) -> None:
        data = await self.store.async_load() or {}
        self.tracker.load(data.get("tracker"))
        if data.get("opt"):
            self.opt.load(data["opt"])
        else:
            self.opt.mode = self.cfg.get("mode", MODE_MEASURE)
        now = dt_util.utcnow()
        for key, eid in self.ents.items():
            self.tracker.set(now, key, parse_state(self.hass.states.get(eid)))
        rev = {eid: k for k, eid in self.ents.items()}

        @callback
        def _changed(event: Event) -> None:
            key = rev.get(event.data["entity_id"])
            if key:
                self.tracker.set(dt_util.utcnow(), key, parse_state(event.data.get("new_state")))
                if key in ("power", "dhw", "pump") and self.desired is not None:
                    self._tick(dt_util.utcnow())          # hystereze: reagovat hned na start / stop

        self.unsubs.append(async_track_state_change_event(self.hass, list(self.ents.values()), _changed))
        # pozor: obsluha časovače musí být @callback, jinak ji HA spustí v jiném vlákně
        @callback
        def _every_tick(_now: datetime) -> None:
            self._tick(dt_util.utcnow())

        @callback
        def _every_save(_now: datetime) -> None:
            self.schedule_save()

        @callback
        def _on_stop(_event: Event) -> None:
            self.schedule_save()                 # Store zapíše při ukončení HA (final write)

        self.unsubs.append(async_track_time_interval(self.hass, _every_tick, timedelta(seconds=TICK_SECONDS)))
        self.unsubs.append(async_track_time_interval(self.hass, _every_save, timedelta(seconds=SAVE_SECONDS)))
        self.unsubs.append(self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _on_stop))
        self._tick(now)
        self.schedule_save()

    async def async_stop(self) -> None:
        for u in self.unsubs:
            try:
                u()
            except ValueError:                   # posluchač ukončení HA už proběhl
                pass
        self.unsubs.clear()
        await self.release_heating()
        await self.async_save()

    async def release_heating(self) -> None:
        """Topení vypnuté kvůli pauze čerpadla se při zastavení integrace hned zapne zpět."""
        p = self.opt.st["pump"]
        if not p["owned"] or "heat" not in self.ents:
            return
        try:
            await asyncio.wait_for(self._call(self.ents["heat"], True), WRITE_TIMEOUT)
            p.update(owned=False, pause=None)
        except Exception as err:
            _LOGGER.warning("TČ Optimalizace: zapnutí Topení při zastavení selhalo: %s", err)

    def _data(self) -> dict:
        self.tracker.prune(dt_util.utcnow())
        return {"tracker": self.tracker.to_dict(), "opt": self.opt.to_dict()}

    @callback
    def schedule_save(self) -> None:
        self.store.async_delay_save(self._data, 1)

    async def async_save(self) -> None:
        await self.store.async_save(self._data())

    # ------------------------------------------------------------ hodnoty
    def values(self) -> dict[str, Any]:
        return {k: parse_state(self.hass.states.get(eid)) for k, eid in self.ents.items()}

    # ------------------------------------------------------------ hlavní krok
    @callback
    def _tick(self, now: datetime) -> None:
        self.tracker.advance(now)
        vals = self.values()
        try:
            self.desired = self.opt.tick(now, self.tracker, vals)
        except Exception:                                    # chyba v logice nesmí shodit HA
            _LOGGER.exception("TČ Optimalizace: chyba vyhodnocení")
            self.desired = None
        if self.desired:
            self._apply(now, vals)
        self._events()
        self.snap = self.snapshot(now, vals)
        async_dispatcher_send(self.hass, self.signal)

    def _apply(self, now: datetime, vals: dict) -> None:
        pending = 0
        for key, want in self.desired.items():
            if key not in self.ents:
                continue
            have = vals.get(key)
            if key in ("korekce", "w_hi", "w_lo"):
                same = have is not None and abs(have - want) < 0.5
            else:
                same = have == want
            if same:
                continue
            pending += 1
            if key in self.inflight or now - self.last_write.get(key, datetime.min.replace(tzinfo=now.tzinfo)) < WRITE_GAP:
                continue
            if key in ("night_from", "night_to"):
                st = self.hass.states.get(self.ents[key])
                if not st or want not in (st.attributes.get("options") or []):
                    if key not in self.warned:
                        self.warned.add(key)
                        _LOGGER.warning("TČ Optimalizace: %s nemá volbu %s", self.ents[key], want)
                    pending -= 1
                    continue
            self.inflight.add(key)
            self.last_write[key] = now
            self.opt.note_write(now)
            self.hass.async_create_background_task(self._write(key, want), f"{DOMAIN}_write_{key}")
        if pending == 0 and self.opt.st["restore"]:
            self.opt.restored()
            self.opt.log(now, "Původní nastavení TČ obnoveno")

    async def _write(self, key: str, value: Any) -> None:
        eid = self.ents[key]
        try:
            async with self.write_lock:
                await asyncio.wait_for(self._call(eid, value), WRITE_TIMEOUT)
        except Exception as err:                             # zapíše se znovu při dalším kroku
            _LOGGER.warning("TČ Optimalizace: zápis %s = %s selhal: %s", eid, value, err)
        finally:
            self.inflight.discard(key)

    async def _call(self, eid: str, value: Any) -> None:
        domain = eid.split(".", 1)[0]
        if domain == "number":
            # Teco WEB převede hodnotu na stisky šipek (stejně jako teco_web.step)
            await self.hass.services.async_call("number", "set_value", {"entity_id": eid, "value": float(value)}, blocking=True)
        elif domain in ("switch", "input_boolean"):
            await self.hass.services.async_call(domain, "turn_on" if value else "turn_off", {"entity_id": eid}, blocking=True)
        elif domain == "select":
            await self.hass.services.async_call("select", "select_option", {"entity_id": eid, "option": value}, blocking=True)

    def _events(self) -> None:
        from homeassistant.components import persistent_notification
        for e in self.opt.events:
            if e.get("kind") == "suggestion":
                persistent_notification.async_create(
                    self.hass, f"{e['msg']}\n\nSchválit nebo zamítnout můžete v panelu **{NAME}** "
                               "nebo tlačítky integrace.", title=f"{NAME}: návrh", notification_id=NOTIFY_ID)
            else:
                try:
                    from homeassistant.components.logbook import async_log_entry
                    async_log_entry(self.hass, NAME, e["msg"], DOMAIN)
                except Exception:                            # logbook nemusí být načtený
                    pass
                if e.get("kind") == "safety":
                    _LOGGER.warning("TČ Optimalizace: %s", e["msg"])
        self.opt.events.clear()
        if not self.opt.st["pending"]:
            persistent_notification.async_dismiss(self.hass, NOTIFY_ID)

    # ------------------------------------------------------------ ovládání
    def set_mode(self, mode: str) -> None:
        self.opt.set_mode(mode, dt_util.utcnow())
        self._tick(dt_util.utcnow())

    def approve(self) -> None:
        self.opt.approve(dt_util.utcnow())
        self._tick(dt_util.utcnow())

    def reject(self) -> None:
        self.opt.reject(dt_util.utcnow())
        self._tick(dt_util.utcnow())

    def restore(self) -> None:
        self.opt.restore_originals(dt_util.utcnow())
        self._tick(dt_util.utcnow())

    # ------------------------------------------------------------ přehledy
    def snapshot(self, now: datetime, vals: dict) -> dict[str, Any]:
        tr = self.tracker
        local = now.astimezone(tr.tz)
        midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
        today = summarize(tr.window(midnight, now))
        h24 = summarize(tr.last_hours(now, 24))
        d7 = summarize(tr.last_hours(now, 24 * 7))
        last = self.opt.st["log"][-1] if self.opt.st["log"] else None
        out24 = tr.out_avg(now)
        return {
            "status": self.opt.status_text, "mode": self.opt.mode, "phase": self.opt.st["phase"],
            "pending": self.opt.st["pending"], "today": today, "h24": h24, "d7": d7,
            "totals": dict(tr.totals), "last": last, "out24": out24, "band": band_of(out24),
            "korekce_base": self.opt.base_korekce(out24) if self.opt.st["originals"] else None,
            "desired": self.desired,
        }

    def panel_data(self) -> dict[str, Any]:
        now = dt_util.utcnow()
        tr, st = self.tracker, self.opt.st
        days = []
        for d, b in list(tr.day_buckets().items())[-90:]:
            s = summarize(b)
            days.append({"date": d, **{k: s[k] for k in (
                "hours", "starts_h", "starts_d", "run_h_avg", "pump_duty", "house_mean", "dev_mean", "out_mean",
                "dd", "e_h", "e_d", "e_tot", "q_h", "starts_per_dd", "e_per_dd", "kor_mean", "cap_frac",
                "biv_h_min", "tank_min", "tank_max", "target_mean", "real")}})
        hours = []
        for k in tr.hour_keys(now - timedelta(hours=47), now):
            s = summarize(tr.hours[k])
            hours.append({"h": k, "starts_h": s["starts_h"], "starts_d": s["starts_d"],
                          "comp_frac": s["comp_frac"], "pump_duty": s["pump_duty"], "tank_min": s["tank_min"],
                          "tank_max": s["tank_max"], "house": s["house_mean"], "out": s["out_mean"],
                          "pct": s["pct_avg"], "e": s["e_tot"]})
        # srovnání: výchozí stav vs. posledních 7 dní
        base = None
        if st["baseline_start"]:
            bs = datetime.fromisoformat(st["baseline_start"])
            be = datetime.fromisoformat(st["baseline_end"]) if st["baseline_end"] else now
            bb = tr.window(bs, be)
            if bb["s"] > 0:
                base = summarize(bb)
            elif st["baseline_end"]:
                # hodiny výchozího stavu už jsou sloučené do dní
                keys = [d for d in tr.day_buckets() if bs.astimezone(tr.tz).strftime("%Y-%m-%d") <= d <= be.astimezone(tr.tz).strftime("%Y-%m-%d")]
                from .tracker import merge, new_bucket
                agg = new_bucket()
                for d in keys:
                    agg = merge(agg, tr.day_buckets()[d])
                base = summarize(agg)
        levers = [{"key": k, "name": LEVERS[k], "status": v["status"], "status_name": STATUS_NAMES.get(v["status"], v["status"]),
                   "result": v.get("result")} for k, v in st["levers"].items()]
        return {
            "now": now.isoformat(), "mode": self.opt.mode, "modes": MODE_NAMES, "status": self.opt.status_text,
            "phase": st["phase"], "pending": st["pending"], "levers": levers, "curve": st["curve"],
            "cap_min_out": self.opt.cap_min_out(), "safe_until": st["safe_until"], "exp": st["exp"],
            "exp_arm": self.opt.exp_arm(now), "originals": st["originals"], "writes": st["writes"],
            "baseline": base, "baseline_start": st["baseline_start"], "baseline_end": st["baseline_end"],
            "recent": summarize(tr.last_hours(now, 24 * 7)), "today": self.snap.get("today"),
            "h24": self.snap.get("h24"), "days": days, "hours": hours, "log": st["log"][-80:][::-1],
            "values": self.values(), "desired": self.desired, "out24": tr.out_avg(now),
            "band": band_of(tr.out_avg(now)), "entities": self.ents, "settings": self.cfg,
            "has_real_power": "el_power" in self.ents,
            "night": {k: v for k, v in self.opt._night().items() if k != "obs"},
            "cfit": self.opt.st["cfit"], "curve_verified": self.opt.curve_verified(),
            "pump": self.opt.st["pump"],
            "dhw_stats": dhw_obs.stats(self.opt.st["dhw"], now), "dhw_findings": dhw_obs.findings(self.opt.st["dhw"], now),
            "dhw_events": [{k: e.get(k) for k in ("t0", "dur", "temp0", "tmax", "out", "e", "restarts", "biv_s")}
                           for e in self.opt.st["dhw"].get("events", [])[-15:][::-1]],
            "summer": {k: v for k, v in self.opt.st["summer"].items() if k not in ("sdays", "obs")},
            "summer_findings": self.opt.summer_findings(),
            "night_findings": night_obs.findings(self.opt._night()),
            "night_events": (self.opt._night().get("obs", {}).get("events") or [])[-12:][::-1],
        }


async def async_restore_on_remove(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Při odebrání integrace vrátí původní nastavení TČ a smaže uložená data."""
    store = store_for(hass, entry.entry_id)
    data = await store.async_load() or {}
    st = (data.get("opt") or {}).get("st") or {}
    orig = st.get("originals")
    ents = entity_map(entry)
    if (st.get("pump") or {}).get("owned") and ents.get("heat"):
        orig = {**(orig or {}), "heat": True}
    if orig:
        for key in (*CONTROL_KEYS, "heat"):
            want = orig.get(key)
            eid = ents.get(key)
            if want is None or not eid:
                continue
            have = parse_state(hass.states.get(eid))
            if have == want or (key == "korekce" and have is not None and abs(have - want) < 0.5):
                continue
            domain = eid.split(".", 1)[0]
            try:
                if domain == "number":
                    await hass.services.async_call("number", "set_value", {"entity_id": eid, "value": want}, blocking=True)
                elif domain == "switch":
                    await hass.services.async_call("switch", "turn_on" if want else "turn_off", {"entity_id": eid}, blocking=True)
                elif domain == "select":
                    await hass.services.async_call("select", "select_option", {"entity_id": eid, "option": want}, blocking=True)
            except Exception as err:
                _LOGGER.warning("TČ Optimalizace: obnovení %s = %s selhalo: %s", eid, want, err)
    await store.async_remove()
