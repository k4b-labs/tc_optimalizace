"""Propojení jádra (Tracker, Optimizer) s Home Assistant: čtení entit, zápisy do TČ, ukládání."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_CALL_SERVICE, EVENT_HOMEASSISTANT_STOP, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Context, Event, HomeAssistant, State, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_BIV_KW, CONF_EL_POWER, CONTROL_KEYS, DEFAULTS, DOMAIN, INPUTS, MODE_MEASURE, MODE_NAMES, NAME,
    SAVE_SECONDS, STORAGE_VERSION, TICK_SECONDS,
)
from . import dhw as dhw_obs
from . import dyn as dyn_obs
from . import insight
from . import report
from . import score
from . import night as night_obs
from .optimizer import LEVERS, lever_label, STATUS_NAMES, Optimizer, band_of
from .tracker import summarize

_LOGGER = logging.getLogger(__name__)
WRITE_GAP = timedelta(seconds=90)      # nejdřív za tolik znovu zapsat stejnou entitu
WRITE_TIMEOUT = 180
OWN_TAIL = timedelta(minutes=2)        # tak dlouho po vlastním zápisu můžou dobíhat mezihodnoty
JOB_MAX = timedelta(hours=1)           # déle se při obnovení nečeká na nedostupnou entitu
NOTIFY_ID = f"{DOMAIN}_navrh"


def store_for(hass: HomeAssistant, entry_id: str) -> Store:
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}")


# v záloze jsou vidět, ale obnovením se nikdy nepřepnou
NO_RESTORE = ("tc_provoz", "tc_nouzovy_provoz")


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


def same_value(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(a - b) < 0.05
    return a == b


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
        self.ctx = Context()                     # podle něj se poznají vlastní volání služeb
        self.write_end: dict[str, datetime] = {}
        self.ha_calls: dict[str, tuple[datetime, str]] = {}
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
            self.tracker.set(now, key, self._parse(key, self.hass.states.get(eid)))
        rev = {eid: k for k, eid in self.ents.items()}

        @callback
        def _changed(event: Event) -> None:
            key = rev.get(event.data["entity_id"])
            if key and self.opt.st["enabled"]:
                self.tracker.set(dt_util.utcnow(), key, self._parse(key, event.data.get("new_state")))
                if key in ("power", "dhw", "pump") and self.desired is not None:
                    self._tick(dt_util.utcnow())          # hystereze: reagovat hned na start / stop

        self.unsubs.append(async_track_state_change_event(self.hass, list(self.ents.values()), _changed))
        self._watch_settings(now)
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

    # ------------------------------------------------------------ změny, které neudělala integrace
    def _watch_settings(self, now: datetime) -> None:
        eids = self.plc_entities()
        watched = set(eids)

        @callback
        def _setting(event: Event) -> None:
            self._observe(dt_util.utcnow(), event.data["entity_id"], event.data.get("new_state"))

        @callback
        def _called(event: Event) -> None:
            if event.context.id == self.ctx.id:
                return
            ids = (event.data.get("service_data") or {}).get("entity_id") or []
            for eid in [ids] if isinstance(ids, str) else ids:
                if eid in watched:
                    self.ha_calls[eid] = (dt_util.utcnow(), "ha" if event.context.user_id else "auto")

        for eid in eids:
            self._observe(now, eid, self.hass.states.get(eid))
        self.unsubs.append(async_track_state_change_event(self.hass, eids, _setting))
        self.unsubs.append(self.hass.bus.async_listen(EVENT_CALL_SERVICE, _called))

    def _observe(self, now: datetime, eid: str, st: State | None) -> None:
        v = parse_state(st)
        if v is None:                                        # nedostupná: poslední známá hodnota zůstává
            return
        known = self.opt.st["known"]
        first, old = eid not in known, known.get(eid)
        known[eid] = v
        if first or same_value(old, v) or self._own_change(now, eid, v):
            return
        t, by = self.ha_calls.get(eid, (None, ""))
        self.opt.note_manual(now, {
            "eid": eid, "name": st.name, "unit": st.attributes.get("unit_of_measurement") or "", "from": old, "to": v,
            "by": by if t and now - t < timedelta(seconds=WRITE_TIMEOUT) else "plc"})

    def _own_change(self, now: datetime, eid: str, v: Any) -> bool:
        """Je nová hodnota výsledkem (nebo mezikrokem) zápisu integrace?"""
        if eid in self.inflight or any(self.ents.get(k) == eid for k in self.inflight):
            return True
        rec = next((w for w in reversed(self.opt.st["writelog"]) if w["eid"] == eid), None)
        man = next((m for m in reversed(self.opt.st["manlog"]) if m["eid"] == eid), None)
        if not rec or man and man["t"] > rec["t"]:
            return False
        if same_value(v, rec["to"]):
            return True
        end, a, b = self.write_end.get(eid), rec["from"], rec["to"]
        return (end is not None and now - end < OWN_TAIL and isinstance(v, float) and isinstance(a, (int, float))
                and min(a, b) < v < max(a, b))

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
        """Topení a ohřev TUV dočasně vypnuté integrací se při jejím zastavení hned zapnou zpět."""
        now = dt_util.utcnow()
        if self.opt.blocking(now) and "korekce" in self.ents:      # stání v bloku má sníženou korekci
            eid, kor = self.ents["korekce"], float(self.opt.base_korekce(self.tracker.out_avg(now)))
            rec = self._note(now, eid, kor, "Integrace se zastavuje: vrací se dočasný zásah")
            try:
                await asyncio.wait_for(self._call(eid, kor), WRITE_TIMEOUT)
                rec["ok"] = True
            except Exception as err:
                rec.update(ok=False, err=(str(err) or type(err).__name__)[:200])
                _LOGGER.warning("TČ Optimalizace: vrácení korekce při zastavení selhalo: %s", err)
        for st, key, hold in ((self.opt.st["pump"], "heat", "pause"), (self.opt.st["dhwc"], "dhw_on", "hold")):
            if not st["owned"] or key not in self.ents:
                continue
            rec = self._note(dt_util.utcnow(), self.ents[key], True, "Integrace se zastavuje: vrací se dočasný zásah")
            try:
                await asyncio.wait_for(self._call(self.ents[key], True), WRITE_TIMEOUT)
                st.update({"owned": False, hold: None})
                rec["ok"] = True
            except Exception as err:
                rec.update(ok=False, err=(str(err) or type(err).__name__)[:200])
                _LOGGER.warning("TČ Optimalizace: zapnutí %s při zastavení selhalo: %s", self.ents[key], err)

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
        return {k: self._parse(k, self.hass.states.get(eid)) for k, eid in self.ents.items()}

    @staticmethod
    def _parse(key: str, st: State | None) -> Any:
        if key == "plc_time":                                # text „HH:MM“
            return st.state if st and ":" in st.state else None
        return parse_state(st)

    # ------------------------------------------------------------ hlavní krok
    @callback
    def _tick(self, now: datetime) -> None:
        vals = self.values()
        if self.opt.st["enabled"]:
            self.tracker.advance(now)
        self._auto_backup(now, vals)
        try:
            self.desired = self.opt.tick(now, self.tracker, vals)
        except Exception:                                    # chyba v logice nesmí shodit HA
            _LOGGER.exception("TČ Optimalizace: chyba vyhodnocení")
            self.desired = None
        if self.desired:
            self._apply(now, vals)
        if self.opt.st["job"]:
            self._run_job(now)
        self._events()
        self.snap = self.snapshot(now, vals)
        async_dispatcher_send(self.hass, self.signal)

    def _apply(self, now: datetime, vals: dict) -> None:
        pending = 0
        for key, want in self.desired.items():
            if key not in self.ents:
                continue
            have = vals.get(key)
            if have is None:                                 # nenačtená (start HA, výpadek): nevíme, jestli je co měnit
                pending += 1
                continue
            if key == "korekce":                             # nejnižší povolená korekce se bere z PLC
                st = self.hass.states.get(self.ents[key])
                lo = st.attributes.get("min") if st else None
                want = max(want, float(lo)) if isinstance(lo, (int, float)) else want
            if key in ("korekce", "w_hi", "w_lo", "o_lo", "o_hi"):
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
            rec = self._note(now, self.ents[key], want, self.opt.why(key, want, now))
            self.hass.async_create_background_task(self._write(key, want, rec=rec), f"{DOMAIN}_write_{key}")
        if pending == 0 and self.opt.st["restore"]:
            self.opt.restored()
            self.opt.log(now, "Původní nastavení TČ obnoveno")

    def _run_job(self, now: datetime) -> None:
        """Obnovení ze zálohy: rozdílné hodnoty zapíše po jedné, každou zkusí nejvýš 4×."""
        job = self.opt.st["job"]
        left, failed = 0, []
        for eid, want in job["vals"].items():
            st = self.hass.states.get(eid)
            have = parse_state(st)
            if have == want or isinstance(have, float) and isinstance(want, (int, float)) and abs(have - want) < 0.05:
                continue
            if have is None and st is not None and now - datetime.fromisoformat(job["t"]) < JOB_MAX:
                left += 1                                    # počkat, až se hodnota načte
                continue
            if (have is None or job["tries"].get(eid, 0) >= 4) and eid not in self.inflight:
                failed.append((st.name if st else eid))
                continue
            left += 1
            if eid in self.inflight or now - self.last_write.get(eid, datetime.min.replace(tzinfo=now.tzinfo)) < WRITE_GAP:
                continue
            job["tries"][eid] = job["tries"].get(eid, 0) + 1
            self.inflight.add(eid)
            self.last_write[eid] = now
            rec = self._note(now, eid, want, f"Obnovení ze zálohy „{job['name']}“")
            self.hass.async_create_background_task(self._write(eid, want, eid, rec), f"{DOMAIN}_restore_{eid}")
        if not left:
            self.opt.st["job"] = None
            self.opt.log(now, f"Nastavení ze zálohy „{job['name']}“ obnoveno"
                         + (f"; nepodařilo se: {', '.join(failed)}" if failed else ""), "safety" if failed else "approved")

    def _note(self, now: datetime, eid: str, value: Any, why: str) -> dict:
        """Zápis do přehledu: co, z jaké hodnoty na jakou a proč."""
        st = self.hass.states.get(eid)
        return self.opt.note_write(now, {
            "eid": eid, "name": st.name if st else eid, "unit": (st.attributes.get("unit_of_measurement") if st else "") or "",
            "from": parse_state(st), "to": value, "why": why[:1].upper() + why[1:]})

    async def _write(self, key: str, value: Any, eid: str | None = None, rec: dict | None = None) -> None:
        eid = eid or self.ents[key]
        try:
            async with self.write_lock:
                await asyncio.wait_for(self._call(eid, value), WRITE_TIMEOUT)
            if rec:
                rec["ok"] = True
        except Exception as err:                             # zapíše se znovu při dalším kroku
            _LOGGER.warning("TČ Optimalizace: zápis %s = %s selhal: %s", eid, value, err)
            if rec:
                rec.update(ok=False, err=(str(err) or type(err).__name__)[:200])
        finally:
            self.write_end[eid] = dt_util.utcnow()
            self.inflight.discard(key)

    async def _call(self, eid: str, value: Any) -> None:
        domain = eid.split(".", 1)[0]
        if domain == "number":
            # Teco WEB převede hodnotu na stisky šipek (stejně jako teco_web.step)
            await self.hass.services.async_call("number", "set_value", {"entity_id": eid, "value": float(value)}, blocking=True, context=self.ctx)
        elif domain in ("switch", "input_boolean"):
            await self.hass.services.async_call(domain, "turn_on" if value else "turn_off", {"entity_id": eid}, blocking=True, context=self.ctx)
        elif domain == "select":
            await self.hass.services.async_call("select", "select_option", {"entity_id": eid, "option": value}, blocking=True, context=self.ctx)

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

    def vent(self, hours: float) -> None:
        self.opt.vent(dt_util.utcnow(), hours)
        self._after_mark()

    def unvent(self, vid: str) -> None:
        self.opt.unvent(vid, dt_util.utcnow())
        self._after_mark()

    def dyn_mark(self, t0: str, bad: bool) -> None:
        self.opt.dyn_mark(t0, bad, dt_util.utcnow())
        self._after_mark()

    def resp_again(self) -> None:
        self.opt.resp_again(dt_util.utcnow())
        self._after_mark()

    def _after_mark(self) -> None:
        self._tick(dt_util.utcnow())
        self.schedule_save()

    def set_enabled(self, on: bool) -> None:
        now = dt_util.utcnow()
        was = self.opt.st["enabled"]
        if was:
            self.tracker.advance(now)
        self.opt.set_enabled(on, now, self.tracker.out_avg(now))
        if on and not was:                                   # doba vypnutí se do měření nepočítá
            self.tracker.pause(now)
            for key, eid in self.ents.items():
                self.tracker.set(now, key, self._parse(key, self.hass.states.get(eid)))
        self._tick(now)
        self.schedule_save()

    # ------------------------------------------------------------ zálohy
    def plc_entities(self) -> list[str]:
        """Všechna nastavení z PLC: čísla, výběry a vypínače ze stejné integrace (Teco WEB) jako korekce ekvitermy."""
        from homeassistant.helpers import entity_registry as er
        mine = [e for e in self.ents.values() if e.split(".", 1)[0] in ("number", "select", "switch") and e != self.ents.get("circ2")]
        try:
            reg = er.async_get(self.hass)
            ref = reg.async_get(self.ents.get("korekce", ""))
        except Exception:                                    # registr není k dispozici
            return mine
        if not ref or not ref.config_entry_id:
            return mine
        return [e.entity_id for e in er.async_entries_for_config_entry(reg, ref.config_entry_id)
                if e.domain in ("number", "select", "switch") and not e.disabled_by]

    def current_items(self, settled: bool = True) -> dict[str, dict]:
        rev = {eid: k for k, eid in self.ents.items()}
        vals = self.values()
        fix = self.opt.settled(vals, self.tracker.out_avg(dt_util.utcnow())) if settled else {}
        out = {}
        for eid in self.plc_entities():
            st = self.hass.states.get(eid)
            v = parse_state(st)
            if v is None:
                continue
            out[eid] = {"v": fix.get(rev.get(eid), v), "name": st.name, "unit": st.attributes.get("unit_of_measurement") or "",
                        "info": eid.split(".", 1)[1] in NO_RESTORE}
        return out

    def _auto_backup(self, now: datetime, vals: dict) -> None:
        """Záloha před optimalizací: jednou, než integrace cokoli změní."""
        st = self.opt.st
        if st["backups"] or st["backup_seq"] or st["phase"] != "baseline" or vals.get("korekce") is None or vals.get("night") is None:
            return
        self.opt.add_backup(now, "Před optimalizací (automatická)", self.current_items(), auto=True)

    def create_backup(self, name: str | None) -> None:
        now = dt_util.utcnow()
        self.opt.add_backup(now, (name or "").strip() or "Ruční záloha", self.current_items())
        self.schedule_save()

    def delete_backup(self, bid: int) -> None:
        self.opt.delete_backup(bid, dt_util.utcnow())
        self.schedule_save()

    def restore_backup(self, bid: int) -> None:
        now = dt_util.utcnow()
        if self.opt.backup(bid):
            self.opt.add_backup(now, "Před obnovením (automatická)", self.current_items())
            self.opt.restore_backup(bid, now, NO_RESTORE)
        self._tick(now)
        self.schedule_save()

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
            "enabled": self.opt.st["enabled"],
            "pending": self.opt.st["pending"], "today": today, "h24": h24, "d7": d7,
            "an": tr.an_stats(now),
            "totals": dict(tr.totals), "last": last, "out24": out24, "band": band_of(out24),
            "korekce_base": self.opt.base_korekce(out24) if self.opt.st["originals"] else None,
            "desired": self.desired,
        }

    def report_data(self, now: datetime) -> dict[str, Any]:
        """Srovnání před a po; počítá se z celých dní, stačí proto přepočet jednou za hodinu nebo při změně stavu hledání."""
        st = self.opt.st
        key = (self.tracker.hkey(now), st["baseline_end"], (st["best"] or {}).get("t"))
        old = getattr(self, "_report", None)
        if not old or old[0] != key:
            old = self._report = (key, report.build(self.tracker, st, now))
        return old[1]

    def panel_data(self) -> dict[str, Any]:
        now = dt_util.utcnow()
        tr, st = self.tracker, self.opt.st
        vals = self.values()
        days = []
        for d, b in list(tr.day_buckets().items())[-90:]:
            s = summarize(b)
            days.append({"date": d, **{k: s[k] for k in (
                "hours", "starts_h", "starts_d", "run_h_avg", "pump_duty", "house_mean", "dev_mean", "out_mean",
                "dd", "e_h", "e_d", "e_tot", "q_h", "starts_per_dd", "e_per_dd", "kor_mean", "cap_frac",
                "biv_h_min", "tank_min", "tank_max", "target_mean", "real", "an_per_day", "an_h", "an_run_avg", "an_starts", "tuv_starts")}})
        hours = []
        for k in tr.hour_keys(now - timedelta(hours=47), now):
            s = summarize(tr.hours[k])
            hours.append({"h": k, "starts_h": s["starts_h"], "starts_d": s["starts_d"],
                          "comp_frac": s["comp_frac"], "pump_duty": s["pump_duty"], "tank_min": s["tank_min"],
                          "tank_max": s["tank_max"], "house": s["house_mean"], "out": s["out_mean"],
                          "pct": s["pct_avg"], "an_starts": s["an_starts"], "tuv_starts": s["tuv_starts"], "an_frac": s["an_frac"], "e": s["e_tot"]})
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
        recent = summarize(tr.last_hours(now, 24 * 7))
        levers = [{"key": k, "name": LEVERS[k], "value": v["value"], "now": self.opt._value(k, now),
                   "label": lever_label(k, int(v["value"] or 0), vals.get("dhw_set")), "status": v["status"], "status_name": STATUS_NAMES.get(v["status"], v["status"]),
                   "result": v.get("result")} for k, v in st["levers"].items()]
        return {
            "now": now.isoformat(), "mode": self.opt.mode, "modes": MODE_NAMES, "status": self.opt.status_text,
            "phase": st["phase"], "pending": st["pending"], "levers": levers, "curve": st["curve"],
            "cap_min_out": self.opt.cap_min_out(), "safe_until": st["safe_until"], "exp": st["exp"],
            "exp_arm": self.opt.exp_arm(now), "originals": st["originals"], "writes": self.opt.writes_today(now), "writelog": st["writelog"][-150:][::-1],
            "manual": st["manlog"][-150:][::-1],
            "report": self.report_data(now), "wx": self.opt._weather(now, tr),
            "baseline": base, "baseline_start": st["baseline_start"], "baseline_end": st["baseline_end"],
            "recent": recent, "today": self.snap.get("today"),
            "h24": self.snap.get("h24"), "days": days, "hours": hours, "log": st["log"][-80:][::-1],
            "values": vals, "desired": self.desired, "out24": tr.out_avg(now),
            "band": band_of(tr.out_avg(now)), "entities": self.ents, "settings": self.cfg,
            "has_real_power": "el_power" in self.ents,
            "enabled": st["enabled"], "backups": st["backups"][::-1], "now_items": self.current_items(False), "job": st["job"],
            "plan": self.opt.plan(now, tr), "insight": insight.findings(tr, now, vals, st["dyn"]),
            "progress": self.opt.progress(now, tr), "round": st["round"], "best": st["best"],
            "steps": st["steps"][::-1], "step_now": self.opt.exp_metrics(now, tr),
            "base_m": st["baseline_m"] or (score.metrics(base) if base and base["hours"] >= 6 else None),
            "recent_m": score.metrics(recent),
            "dyn": dyn_obs.stats(st["dyn"]), "dyn_findings": dyn_obs.findings(st["dyn"]), "dyn_events": self.opt.dyn_rows(now),
            "resp": st["resp"], "vents": [{"t": v, "note": st["vnote"].get(v)} for v in st["vents"][-5:][::-1]],
            "by_out": tr.by_out(now), "circ_stats": dhw_obs.circ_stats(st["dhw"]),
            "night": {k: v for k, v in self.opt._night().items() if k != "obs"},
            "cfit": self.opt.st["cfit"], "curve_verified": self.opt.curve_verified(),
            "pump": self.opt.st["pump"],
            "an": {"on": tr.an_on, "since": tr.an_run["t0"] if tr.an_run and tr.an_on else None,
                   "helper": self.ents.get("an") if vals.get("an") is not None else None,
                   "stats": tr.an_stats(now), "events": tr.an_recent(now)},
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
    for part, key in (("pump", "heat"), ("dhwc", "dhw_on")):
        if (st.get(part) or {}).get("owned") and ents.get(key):
            orig = {**(orig or {}), key: True}
    if orig:
        for key in (*CONTROL_KEYS, "heat", "dhw_on"):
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
