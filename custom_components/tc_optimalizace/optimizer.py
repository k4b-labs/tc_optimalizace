"""Rozhodování optimalizace (bez závislosti na Home Assistant).

Postup:
  1. Výchozí stav: několik dní jen měří (nic nemění). Z toho se počítá, o kolik se co zlepšilo.
  2. Odezva domu: jednou nechá podlahu stát a změří, kdy dům začne chladnout a kdy se zase ohřeje.
  3. Kolo zkoušek: mění vždy jen jednu věc (omezení výkonu, hystereze nádrže, četnost ohřevů TUV, pauzy
     podlahy), střídá dny se změnou a bez ní a porovná je přepočtené na počasí (score.py).
     Co pomohlo, zůstane a zkusí se o krok dál; co ne, vrátí se.
  4. Teplota vody: v každém pásmu venkovních teplot ji snižuje po 1 °C, dokud dům drží teplotu; z naučených
     pásem proloží křivku a nastaví její čtyři body.
  5. Když se v kole něco změnilo, začne další (úpravy se navzájem ovlivňují, zkusí se i návrat o krok).
     Kolo bez zlepšení = nejlepší nalezené nastavení; to se hlídá a po čase znovu prověří.
Každá změna se zapisuje do st["steps"] (hodnoty, co je lepší a horší proti předchozí, jestli zůstala).

Změny, které šetří nebo zkoušejí (snížení, zapnutí testu), v režimu „Navrhovat“ čekají na schválení.
Změny k bezpečí (pojistka, návrat, zvýšení teploty) se dělají vždy hned.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from .const import (
    BANDS, CONF_BASELINE_DAYS, CONF_CAP_MIN_OUT, CONF_EXP_HOURS, CONF_GUARD_DROP, CONF_HYST, CONF_KOR_MAX,
    CONF_KOR_MIN, CONF_MAX_WRITES, CONF_SETTLE_DAYS, CONF_WATER_MIN, DEFAULTS, MODE_AUTO, MODE_MEASURE,
    MODE_NAMES, MODE_SUGGEST,
)
from . import dhw as dhw_obs
from . import watch
from . import dyn as dyn_obs
from . import night as night_obs
from . import score
from .tracker import ON_PCT, Tracker, merge, new_bucket, summarize

LEVERS = {
    "cap": "Omezení výkonu TČ (noční režim, max 50 %)",
    "hyst": "Širší hystereze nádrže (korekce ± při běhu / stání)",
    "block": "Topení v blocích (dům má teplotu → podlaha i ohřev AN stojí, zapne se s předstihem)",
    "dhw": "Méně časté ohřevy TUV (požadovaná teplota zůstává)",
    "pump": "Delší pauzy čerpadla podlahy (Topení vypnout, dokud dům neklesne o 0,1 °C)",
}
LEVER_ORDER = ["cap", "hyst", "block", "dhw", "pump"]
LEVER_MAX = {"cap": 1, "hyst": 4, "block": 2, "dhw": 1, "pump": 2}
LEVER_SHORT = {"cap": "menší výkon", "hyst": "širší rozmezí teplot nádrže", "block": "topení v blocích", "pump": "delší pauzy podlahy", "dhw": "méně časté ohřevy TUV"}
CURVE_WAIT = timedelta(days=21)          # nejdéle tak dlouho se čeká na doladění ostatních pásem
MAX_ROUNDS = 5                          # kol zkoušek v jednom hledání
RECHECK = timedelta(days=45)            # po této době se nejlepší nastavení znovu prověří
DHW_DROP, DHW_FLOOR = 5.5, 38.0         # TUV se začne ohřívat až o 5,5 °C pod požadovanou, nikdy ne pod 38 °C
DHW_HOLD_MAX = timedelta(hours=16)
DHW_WARM = (12, 15)                     # v nejteplejší části dne se ohřev TUV neodkládá
DHW_WAIT = timedelta(minutes=25)
RESP_DROP, RESP_MAX, RESP_BACK = 0.2, timedelta(hours=10), timedelta(hours=12)
RESP_WAIT = timedelta(days=5)
VENT = timedelta(hours=6)               # tak dlouho po začátku větrání se dům a podlaha vrací do normálu
VENT_KEEP = timedelta(days=60)
VENT_WIN = timedelta(minutes=40)        # větrání se pozná podle náhlého poklesu teploty v domě: o VENT_DROP během VENT_WIN,
VENT_DROP = 0.3                         # při měření odezvy citlivěji: o VENT_DROP_R během VENT_WIN_R
VENT_WIN_R, VENT_DROP_R = timedelta(minutes=20), 0.2
VENT_HOLD = timedelta(minutes=3)        # pokles musí chvíli vydržet, jedna chybná hodnota čidla nestačí
VENT_AGAIN = timedelta(hours=2)         # další větrání se hlásí nejdřív po této době
SETTLE_H = 3            # hodin po přepnutí větve testu se nehodnotí (setrvačnost)
SAFE_H = 6              # jak dlouho po zásahu pojistky nic nezkouší
GUARD_MIN = 30          # minut pod hranicí, než pojistka zasáhne
EXP_MAX_DAYS = 28
DHW_BLOCK = 3                            # TUV se střídá po 3 dnech: odložený ohřev posouvá i ohřevy dalšího dne
NIGHT_FROM, NIGHT_TO = "00:00", "23:30"
NIGHT_WAIT = timedelta(minutes=20)     # tolik se čeká, než se noční režim po nastavení projeví
PUMP_PAUSE_MAX = timedelta(minutes=60)  # nejdelší pauza čerpadla podlahy, kterou integrace drží
PUMP_RESUME_WAIT = timedelta(minutes=20)
PUMP_DROP = 0.1                        # pauza trvá, dokud dům neklesne o tolik pod požadovanou
BLOCK_KOR = -10                         # korekce během stání v bloku: vypočtená teplota klesne a AN se nenahřívá
BLOCK_LIM = {1: (60, 240), 2: (120, 480)}  # nejkratší a nejdelší stání podle stupně (min)
BLOCK_CUT = (0.25, 1.0)                 # o kolik se smí stání zkrátit podle toho, jak moc dům po blocích klesal
BLOCK_MIN_OUT = -8.0                    # ve větším mrazu se neodkládá
CURVE_REFIT = timedelta(days=7)
EXP_DAY_H = 12                          # den zkoušky topení s méně hodinami se nepočítá (jen večer nebo ráno zkresluje)
IDLE_H = 3                              # od tolika hodin stání ve vyhřátém domě na začátku dne se to stání vynechá
WX_DAYS = 60                            # z kolika dní se bere vliv venkovní teploty na počet startů
SUMMER_REFIT = timedelta(days=14)
SUMMER_MIN = 12.0                      # letní režim nikdy pod 12 °C
SUMMER_GUARD = timedelta(hours=2)
# typická venkovní teplota (průměr 24 h) v pásmu – pro proložení křivky
BAND_X = {n: (hi - 3 if lo < -50 else lo + 3 if hi > 50 else (lo + hi) / 2) for lo, hi, n in BANDS}

MANUAL_JOIN = timedelta(minutes=2)      # ruční změny téže hodnoty rychle po sobě = jeden záznam


def curve_line(pts, o: float) -> float:
    """Teplota vody podle ekvitermy PLC: přímka mezi body (o_lo, w_hi) a (o_hi, w_lo), mimo ně konstantní."""
    o_lo, w_hi, o_hi, w_lo = pts
    o = min(o_hi, max(o_lo, o))
    return w_hi + (w_lo - w_hi) * (o - o_lo) / (o_hi - o_lo)
STATUS_NAMES = {
    "untested": "čeká na test", "testing": "zkouší se", "accepted": "používá se", "rejected": "nepomohlo",
    "skipped": "zamítnuto", "broken": "nefunguje", "not_needed": "není potřeba", "awaiting": "čeká na schválení",
    "waiting": "čeká na teplejší počasí",
}


def band_of(t: float | None) -> str:
    if t is None:
        return BANDS[2][2]
    for lo, hi, name in BANDS:
        if lo <= t < hi:
            return name
    return BANDS[-1][2]


def dhw_threshold(setp: float) -> float:
    return min(setp - 3.0, max(DHW_FLOOR, setp - DHW_DROP))


def lever_label(lever: str, v: int, dhw_set: float | None = None) -> str:
    """Název konkrétní hodnoty úpravy (0 = bez úpravy)."""
    if not v:
        return {"cap": "Bez omezení výkonu", "hyst": "Bez rozšíření hystereze nádrže",
                "block": "Topí se průběžně", "dhw": "Ohřev TUV řídí jen PLC", "pump": "Bez pauz čerpadla podlahy"}[lever]
    if lever == "cap":
        return "Omezení výkonu TČ na 50 % (noční režim)"
    if lever == "hyst":
        return f"Hystereze nádrže širší o ±{v} °C"
    if lever == "block":
        return "Topení v blocích" + (" – delší" if v > 1 else "")
    if lever == "dhw":
        return "Méně časté ohřevy TUV" + (f" (ohřát, až klesne na {dhw_threshold(dhw_set):.1f} °C)".replace(".", ",") if dhw_set else "")
    return "Pauzy čerpadla podlahy" + (" – delší" if v > 1 else "")


def default_state() -> dict[str, Any]:
    return {
        "enabled": True, "release": None, "backups": [], "backup_seq": 0, "job": None,
        "phase": "baseline", "baseline_start": None, "baseline_end": None, "baseline_m": None,
        "originals": None, "restore": False,
        "levers": {k: {"status": "untested", "result": None, "value": 0, "trial": None} for k in LEVER_ORDER},
        # hledání: kolo, co se v něm už zkoušelo, jestli přineslo změnu; nejlepší nalezené nastavení
        "round": {"n": 1, "tried": [], "improved": False}, "best": None, "watch": {"date": None, "hits": 0, "res": None}, "steps": [], "step_seq": 0, "water_ref": None,
        "dyn": dyn_obs.new_state(),
        # řízená zkouška odezvy domu: stage "wait" / "off" (podlaha stojí) / "on" (ohřívá se zpět)
        "resp": {"status": "untested", "stage": None, "t0": None, "h0": None, "on": None,
                 # bad = rušeno větráním; again: "go" = zopakovat hned, jak to půjde, "ask" = znovu navrhnout
                 "bad": False, "again": None, "end": None, "cut": False, "why": None},
        "vents": [],                        # začátky větrání (zadané uživatelem i rozpoznané)
        "vnote": {},                        # podle čeho se větrání rozpoznalo samo
        "vdet": {"s": [], "since": None},   # teploty v domě za poslední chvíli
        # odkládání ohřevu TUV vypínačem (požadovaná teplota se nemění)
        "dhwc": {"arm": None, "prev": None, "hold": None, "owned": False, "resume": None, "fails": 0, "n": 0},
        "cap_min_out": None, "cap_block_date": None, "cap_slow": [], "trips": [], "kept": [], "failed": [], "curve_t": None,
        "exp": None, "curve": {}, "pending": None, "safe_until": None, "below_since": None,
        "writes": {"date": "", "n": 0, "limited": False}, "writelog": [], "log": [], "seq": 0,
        # změny nastavení TČ, které neudělala integrace, a poslední známé hodnoty (pozná se i změna během restartu HA)
        "manlog": [], "known": {},
        # jak se noční režim TČ spouští: "window" = stačí, aby čas byl v okně od–do;
        # "edge" = spustí se až v okamžiku času OD; "broken" = nepodařilo se ho spustit
        "night": {"stage": "window", "method": None, "slot": None, "applied": None, "want": None,
                  "fails": 0, "delay": None, "off_needs_do": False, "off_since": None},
        # ekvitermní křivka: ověření vzorce PLC a proložení naučených pásem
        "cfit": {"n": 0, "ok": 0, "kor_in": 0, "kor_out": 0, "pts": None, "t": None, "result": None},
        # pauzy čerpadla podlahy přes vypínač Topení
        # block = stojí se kvůli topení v blocích; bt = odezva domu, se kterou se bloky plánují (změřená před zkouškou)
        "pump": {"prev": None, "pause": None, "owned": False, "resume": None, "fails": 0, "n": 0, "block": 0, "bt": None,
                 "cut": 1.0, "chk": None},     # cut = naučené zkrácení stání, chk = sledovaný pokles po posledním bloku
        # ohřev TUV – jen statistiky a vyhodnocení
        "dhw": dhw_obs.new_state(),
        # teplota pro letní režim: odhad teploty, nad kterou dům topení nepotřebuje
        "summer": {"value": None, "t": None, "tb": None, "r2": None, "n": 0, "low_since": None,
                   "block_until": None, "sdays": [], "obs": [], "prev": None},
    }


class Optimizer:
    def __init__(self, cfg: dict, tz) -> None:
        self.cfg = {**DEFAULTS, **cfg}
        self.tz = tz
        self.mode = self.cfg.get("mode", MODE_MEASURE)
        self.st = default_state()
        self.wx: dict | None = None          # vliv venkovní teploty na počty startů (score.weather)
        self.events: list[dict] = []       # nové záznamy pro HA (logbook, oznámení)
        self.status_text = ""

    # ------------------------------------------------------------ uložení
    def to_dict(self) -> dict:
        return {"mode": self.mode, "st": self.st}

    def load(self, d: dict | None) -> None:
        if not d:
            return
        self.mode = d.get("mode", self.mode)
        st = default_state()
        st.update(d.get("st", {}))
        # aktualizace na verzi s topením v blocích: i po doladění se vrátit ke zkouškám, ať se vyzkouší
        if "block" not in st["levers"] and st["phase"] != "baseline":
            if st["levers"].get("hyst", {}).get("status") == "not_needed":
                st["levers"]["block"] = {"status": "not_needed", "result": None, "value": 0}
            elif st["phase"] == "curve":
                st["phase"], st["best"] = "levers", None
        for k in LEVER_ORDER:
            lev = st["levers"].setdefault(k, {"status": "untested", "result": None})
            lev.setdefault("trial", None)
            if lev.get("value") is None:            # data ze starší verze: úprava byla jen zapnutá / vypnutá
                lev["value"] = self._first(k) if lev["status"] == "accepted" else 0
                if lev["status"] in ("testing", "awaiting"):
                    lev["trial"] = self._first(k)
        if st["exp"]:
            st["exp"].setdefault("value", self._first(st["exp"]["lever"]))
        for k in ("cfit", "pump", "dhw", "summer", "dyn", "resp", "dhwc", "round"):
            for kk, v in default_state()[k].items():
                st[k].setdefault(kk, v)
        for w in st["writelog"]:                        # rozdělané při ukončení HA: výsledek už nezjistíme
            if w["ok"] is None:
                w["ok"] = "unknown"
        self.st = st

    # ------------------------------------------------------------ pomocné
    def c(self, key: str) -> Any:
        return self.cfg.get(key, DEFAULTS.get(key))

    def ldate(self, now: datetime) -> str:
        return now.astimezone(self.tz).strftime("%Y-%m-%d")

    def log(self, now: datetime, msg: str, kind: str = "info") -> None:
        self.st["seq"] += 1
        e = {"id": self.st["seq"], "t": now.isoformat(), "kind": kind, "msg": msg}
        self.st["log"] = (self.st["log"] + [e])[-300:]
        self.events.append(e)

    def control(self) -> bool:
        return self.mode in (MODE_SUGGEST, MODE_AUTO)

    def safe(self, now: datetime) -> bool:
        su = self.st["safe_until"]
        return bool(su and datetime.fromisoformat(su) > now)

    def cap_min_out(self) -> float:
        v = self.st["cap_min_out"]
        return float(self.c(CONF_CAP_MIN_OUT) if v is None else v)

    # ------------------------------------------------------------ uživatel
    def set_mode(self, mode: str, now: datetime) -> None:
        if mode == self.mode:
            return
        old = self.mode
        self.mode = mode
        if mode == MODE_MEASURE and self.st["originals"]:
            self.st["restore"] = True
        if mode != MODE_MEASURE:
            self.st["restore"] = False
            self.st["job"] = None
        self.log(now, f"Režim: {MODE_NAMES.get(old, old)} → {MODE_NAMES.get(mode, mode)}")

    def _cancel(self, now: datetime) -> None:
        """Zruší rozdělanou zkoušku a návrh (zkouška se později zopakuje)."""
        self.st["pending"] = None
        e = self.st["exp"]
        if e:
            self._settle_lever(e["lever"], "untested")
            self.st["round"]["tried"] = [x for x in self.st["round"]["tried"] if x != [e["lever"], e.get("value", 1)]]
            self._step_close(now, None, "zrušeno", used=False)
            self.st["exp"] = None
            self.st["phase"] = "levers"
        for lev in self.st["levers"].values():          # změřeno, ale neschváleno: návrh se nabídne znovu po zkoušce
            if lev["status"] == "awaiting":
                lev.update(status="accepted" if lev["value"] else "untested", trial=None)
                self.st["round"]["tried"] = [x for x in self.st["round"]["tried"] if x[0] not in self.st["levers"]
                                             or self.st["levers"][x[0]] is not lev]
        if self.st["resp"]["status"] == "running":
            self.st["resp"].update(status="untested", stage=None)

    def set_enabled(self, on: bool, now: datetime, out24: float | None = None) -> None:
        """Hlavní vypínač. Vypnuto = neměří, nevyhodnocuje a nic nemění. Dočasné zásahy (zkouška, hystereze, pauzy)
        se hned vrátí; trvale přijaté nastavení v TČ zůstane (původní vrátí obnovení ze zálohy)."""
        if bool(on) == self.st["enabled"]:
            return
        self.st["enabled"] = bool(on)
        if not on:
            if self.control() and self.st["originals"]:
                testing = self.st["exp"] and self.st["exp"]["lever"] == "cap"
                self.st["release"] = {"korekce": self.base_korekce(out24)}
                if testing or self._value("cap", now):
                    self.st["release"]["night"] = False
            self._cancel(now)
        else:
            self.st["release"] = None
            self.st["below_since"] = None
        self.log(now, "Optimalizace zapnuta" if on else "Optimalizace vypnuta: neměří, nevyhodnocuje a nic nemění", "baseline")

    def _release_switches(self, vals: dict) -> dict:
        """Vypínače, které dočasně vypnula integrace, se musí vrátit na zapnuto."""
        out: dict[str, Any] = {}
        for st, key, hold in ((self.st["pump"], "heat", "pause"), (self.st["dhwc"], "dhw_on", "hold")):
            if st["owned"]:
                st[hold] = None
                if vals.get(key):
                    st["owned"] = False
                else:
                    out[key] = True
        return out

    def _disabled(self, vals: dict) -> dict | None:
        out = self._release_switches(vals)
        r = self.st["release"]
        if r:
            left = {k: v for k, v in r.items() if vals.get(k) is not None and vals[k] != v}
            out.update(left)
            if not left and vals.get("korekce") is not None:
                self.st["release"] = None
        return out or None

    # ------------------------------------------------------------ zálohy
    def settled(self, vals: dict, out24: float | None) -> dict:
        """Hodnoty do zálohy bez dočasných zásahů (hystereze, pauza čerpadla, odložený ohřev TUV)."""
        out = {}
        if self.control() and self.st["enabled"] and self.st["originals"]:
            out["korekce"] = float(self.base_korekce(out24))
            if self.st["exp"] and self.st["exp"]["lever"] == "cap":
                out["night"] = bool(self.st["levers"]["cap"]["value"])
        if self.st["pump"]["owned"]:
            out["heat"] = True
        if self.st["dhwc"]["owned"]:
            out["dhw_on"] = True
        return out

    def learned(self) -> dict:
        return {"levers": {k: int(v["value"] or 0) for k, v in self.st["levers"].items()},
                "curve": {k: dict(b) for k, b in self.st["curve"].items()},
                "pts": self.st["cfit"]["pts"], "summer": self.st["summer"]["value"]}

    def add_backup(self, now: datetime, name: str, items: dict, auto: bool = False) -> dict:
        self.st["backup_seq"] += 1
        b = {"id": self.st["backup_seq"], "t": now.isoformat(), "name": name[:80], "auto": auto, "items": items,
             "learned": self.learned()}
        keep = [x for x in self.st["backups"] if x.get("auto")][:1]         # první automatická zůstává vždy
        rest = [x for x in self.st["backups"] if x not in keep] + [b]
        self.st["backups"] = keep + rest[-25:]
        self.log(now, f"Vytvořena záloha nastavení: {name}")
        return b

    def backup(self, bid: int) -> dict | None:
        return next((b for b in self.st["backups"] if b["id"] == bid), None)

    def delete_backup(self, bid: int, now: datetime) -> bool:
        b = self.backup(bid)
        if not b or b is self.st["backups"][0] and b.get("auto"):
            return False
        self.st["backups"] = [x for x in self.st["backups"] if x["id"] != bid]
        self.log(now, f"Smazána záloha nastavení: {b['name']}")
        return True

    def restore_backup(self, bid: int, now: datetime, skip: tuple[str, ...] = ()) -> bool:
        """Vrátí nastavení ze zálohy: přepne na Jen měřit a hodnoty postupně zapíše runtime (st["job"])."""
        b = self.backup(bid)
        if not b:
            return False
        self._cancel(now)
        self.mode = MODE_MEASURE
        self.st["restore"], self.st["release"] = False, None
        for st, hold in ((self.st["pump"], "pause"), (self.st["dhwc"], "hold")):
            st[hold], st["owned"] = None, False
        lr = b.get("learned") or {}
        for k, v in (lr.get("levers") or {}).items():
            lev = self.st["levers"].get(k)
            if lev and lev["status"] not in ("broken", "not_needed"):
                lev.update(value=v, trial=None, status="accepted" if v else "untested")
        self.st["curve"] = {k: dict(x) for k, x in (lr.get("curve") or {}).items()}
        self.st["cfit"]["pts"] = lr.get("pts")
        self.st["summer"]["value"] = lr.get("summer")
        self.st["best"] = None
        if self.st["phase"] != "baseline":
            self.st["round"] = {"n": 1, "tried": [], "improved": False}
            self.st["phase"] = "levers"
        self.st["job"] = {"t": now.isoformat(), "name": b["name"], "tries": {},
                          "vals": {e: x["v"] for e, x in b["items"].items() if e.split(".", 1)[1] not in skip}}
        self.log(now, f"Obnovuje se nastavení ze zálohy: {b['name']} (režim Jen měřit)", "safety")
        return True

    def restore_originals(self, now: datetime) -> None:
        """Vrátí původní nastavení TČ a přejde do režimu Jen měřit (učení zůstává uložené)."""
        self.mode = MODE_MEASURE
        self.st["restore"] = bool(self.st["originals"])
        self._cancel(now)
        self.log(now, "Obnovuje se původní nastavení TČ, režim Jen měřit", "safety")

    def restored(self) -> None:
        self.st["restore"] = False
        n = self._night()
        n["slot"] = n["applied"] = n["want"] = None

    def capture_originals(self, vals: dict, now: datetime) -> bool:
        if self.st["originals"] is not None:
            o = self.st["originals"]
            if o.get("summer_temp") is None and vals.get("summer_temp") is not None:
                o["summer_temp"] = vals["summer_temp"]
            if o.get("w_hi") is None and vals.get("w_hi") is not None and vals.get("w_lo") is not None:
                o["w_hi"], o["w_lo"] = vals["w_hi"], vals["w_lo"]
                o["o_lo"], o["o_hi"] = vals.get("o_lo"), vals.get("o_hi")
                self.log(now, f"Uložena původní ekvitermní křivka: voda {vals['w_hi']:.0f} / {vals['w_lo']:.0f} °C")
            if o.get("o_lo") is None and vals.get("o_lo") is not None and not (self.st["cfit"]["pts"] or [])[2:]:
                o["o_lo"], o["o_hi"] = vals["o_lo"], vals.get("o_hi")     # starší verze venkovní body neukládala ani neměnila
            return True
        if vals.get("korekce") is None or vals.get("night") is None:
            return False
        self.st["originals"] = {k: vals.get(k) for k in ("korekce", "night", "night_from", "night_to", "w_hi", "w_lo", "o_lo", "o_hi", "summer_temp")}
        self.log(now, "Uloženo původní nastavení: korekce {korekce}, noční režim {n} ({night_from}–{night_to})".format(
            n="zapnut" if vals.get("night") else "vypnut", **self.st["originals"]))
        return True

    def approve(self, now: datetime) -> bool:
        p = self.st["pending"]
        if not p:
            return False
        self.st["pending"] = None
        self.log(now, f"Schváleno: {p['title']}", "approved")
        self._apply(p["kind"], p["data"], now)
        return True

    # ------------------------------------------------------------ větrání a vyřazená měření
    def vent_now(self, now: datetime) -> bool:
        return any(timedelta() <= now - datetime.fromisoformat(v) < VENT for v in self.st["vents"])

    def vent_hours(self, tr: Tracker) -> set[str]:
        n = int(VENT.total_seconds() // 3600)
        return {tr.hkey(datetime.fromisoformat(v) + timedelta(hours=i)) for v in self.st["vents"] for i in range(n + 1)}

    def _dyn_all(self) -> list[dict]:
        d = self.st["dyn"]
        return d["events"] + [e for e in (d["cur"], d.get("nxt")) if e]

    def dyn_rows(self, now: datetime) -> list[dict]:
        """Měření odezvy pro panel, nejnovější první, i to, které ještě běží."""
        d = self.st["dyn"]
        live = [{**e, "live": True} for e in (d["cur"], d.get("nxt"))
                if e and (e["on"] or now - datetime.fromisoformat(e["t0"]) >= timedelta(minutes=dyn_obs.MIN_OFF))]
        return [{**e, "resp": self._resp_event(e)} for e in (d["events"][-8:] + live)[::-1][:8]]

    def _resp_event(self, e: dict) -> bool:
        """Je to událost z posledního řízeného měření odezvy?"""
        t0, on = self.st["resp"]["t0"], self.st["resp"]["on"]
        return bool(t0 and on and e["t0"] <= t0 and (not e.get("on") or t0 <= e["on"]))

    def _resp_repeat(self) -> bool:
        """Dokončené měření odezvy neplatí: znovu ho navrhnout."""
        r = self.st["resp"]
        if r["status"] != "done":
            return False
        r.update(status="untested", stage=None, again="ask")
        return True

    def _resp_unrepeat(self) -> None:
        r = self.st["resp"]
        if r["status"] == "untested" and r["again"] == "ask" and not r["cut"]:
            r.update(status="done", again=None, why=None)
            if self.st["pending"] and self.st["pending"]["kind"] == "resp":
                self.st["pending"] = None

    def _vent_detect(self, now: datetime, vals: dict) -> None:
        """Pozná větrání: dům normálně klesá o 0,1 °C za hodiny, při větrání o několik desetin za desítky minut."""
        d, h = self.st["vdet"], vals.get("house")
        if h is None or vals.get("summer_active"):
            d.update(s=[], since=None)
            return
        d["s"] = [x for x in d["s"] if now - datetime.fromisoformat(x[0]) <= VENT_WIN] + [[now.isoformat(), h]]
        r = self.st["resp"]
        meas = r["status"] == "running" and r["stage"] in ("off", "on")
        d1 = dyn_obs.stats(self.st["dyn"])["d1"]
        hit = None
        for win, need in ((VENT_WIN, VENT_DROP), *(((VENT_WIN_R, VENT_DROP_R),) if meas else ())):
            if d1:                                               # dům, který sám chladne rychle, potřebuje větší skok
                need = max(need, 0.1 + 3 * 0.1 * win.total_seconds() / 60 / d1)
            s = [x for x in d["s"] if now - datetime.fromisoformat(x[0]) <= win]
            top = max(x[1] for x in s)
            if need - 1e-6 <= top - h <= 5:                      # víc než 5 °C je porucha čidla
                hit = hit or (top - h, [x for x in s if x[1] == top][-1][0])
        if not hit:
            d["since"] = None
            return
        d["since"] = d["since"] or now.isoformat()
        if now - datetime.fromisoformat(d["since"]) < VENT_HOLD:
            return
        d.update(s=[], since=None)
        if any(abs(now - datetime.fromisoformat(v)) < VENT_AGAIN for v in self.st["vents"]):
            return
        start = datetime.fromisoformat(hit[1])
        note = f"dům náhle klesl o {hit[0]:.1f} °C za {max(1, (now - start).total_seconds() / 60):.0f} min".replace(".", ",")
        if d1:
            note += f", obvykle klesne o 0,1 °C za {dyn_obs._hm(d1)}"
        self._vent(start, now, note)

    def vent(self, now: datetime, hours: float = 0) -> None:
        """Uživatel hlásí větrání (začalo před `hours` h)."""
        self._vent(now - timedelta(hours=max(0.0, min(48.0, hours))), now)

    def _vent(self, start: datetime, now: datetime, note: str | None = None) -> None:
        """Větrání: ovlivněné hodiny a měření odezvy se nepočítají. note = podle čeho se rozpoznalo samo."""
        end = start + VENT
        vid = start.isoformat()
        self.st["vents"] = sorted([v for v in self.st["vents"] if now - datetime.fromisoformat(v) < VENT_KEEP and v != vid] + [vid])
        self.st["vnote"] = {v: n for v, n in self.st["vnote"].items() if v in self.st["vents"]}
        if note:
            self.st["vnote"][vid] = note
        self.st["trips"] = [t for t in self.st["trips"] if not start <= datetime.fromisoformat(t) <= end]
        when = f"{start.astimezone(self.tz):%d. %m. %H:%M}"
        msg = f"{'Rozpoznáno větrání' if note else 'Větrání'} od {when}{f' ({note})' if note else ''}: {VENT.total_seconds() / 3600:.0f} h se nepočítá do zkoušek topení"
        repeat = False
        for e in self._dyn_all():
            if not e.get("bad") and dyn_obs.overlaps(e, start, end):
                e["bad"] = vid
                repeat = repeat or self._resp_event(e)
        r = self.st["resp"]
        if r["status"] == "running" and r["stage"] in ("off", "on") and end >= datetime.fromisoformat(r["t0"]):
            r.update(bad=True, why=f"Minulé měření přerušilo větrání {when}{f' – {note}' if note else ''}. ")
            msg += "; měření odezvy domu se přeruší a navrhne se znovu"
        elif (repeat or (r["status"] == "done" and r["t0"] and r["on"] and start <= datetime.fromisoformat(r["end"] or r["on"])
                         and end >= datetime.fromisoformat(r["t0"]))) and self._resp_repeat():
            r["why"] = f"Minulé měření ovlivnilo větrání {when}{f' – {note}' if note else ''}. "
            msg += "; měření odezvy domu se vyřadilo a navrhne se znovu"
        self.log(now, msg, "experiment")

    def unvent(self, vid: str, now: datetime) -> None:
        if vid not in self.st["vents"]:
            return
        self.st["vents"].remove(vid)
        self.st["vnote"].pop(vid, None)
        for e in self._dyn_all():
            if e.get("bad") == vid:
                e["bad"] = next((v for v in self.st["vents"] if dyn_obs.overlaps(
                    e, datetime.fromisoformat(v), datetime.fromisoformat(v) + VENT)), None)
                if not e["bad"] and self._resp_event(e):
                    self._resp_unrepeat()
        self.log(now, f"Větrání od {datetime.fromisoformat(vid).astimezone(self.tz):%d. %m. %H:%M} zrušeno, měření zase platí", "experiment")

    def dyn_mark(self, t0: str, bad: bool, now: datetime) -> None:
        """Ruční vyřazení nebo vrácení jednoho měření odezvy."""
        for e in self._dyn_all():
            if e["t0"] != t0 or bool(e.get("bad")) == bad:
                continue
            e["bad"] = "user" if bad else None
            msg = f"Měření odezvy domu z {datetime.fromisoformat(t0).astimezone(self.tz):%d. %m. %H:%M} " + ("vyřazeno" if bad else "zase platí")
            if self._resp_event(e):
                if not bad:
                    self._resp_unrepeat()
                elif self._resp_repeat():
                    self.st["resp"]["why"] = "Minulé měření jste vyřadili. "
                    msg += ", navrhne se znovu"
            self.log(now, msg, "experiment")

    def resp_again(self, now: datetime) -> None:
        """Uživatel chce měření odezvy zopakovat (schválení už nepotřebuje)."""
        r, p = self.st["resp"], self.st["pending"]
        if r["status"] == "running" or not self.st["enabled"] or not self.control() or self.st["phase"] == "baseline":
            return
        r.update(status="untested", stage=None, again="go")
        if p and p["kind"] in ("resp", "start_exp"):             # zkouška se navrhne znovu po měření
            self.st["pending"] = None
        self.log(now, "Měření odezvy domu se zopakuje, jakmile to půjde" + (" (po skončení zkoušky)" if self.st["exp"] else ""), "experiment")

    def reject(self, now: datetime) -> bool:
        p = self.st["pending"]
        if not p:
            return False
        self.st["pending"] = None
        self.log(now, f"Zamítnuto: {p['title']}", "rejected")
        if p["kind"] == "start_exp":
            self._tried(p["data"]["lever"], p["data"].get("value", 1))
            self._settle_lever(p["data"]["lever"], "skipped")
        elif p["kind"] == "resp":
            self.st["resp"].update(status="skipped", again=None)
        elif p["kind"] == "accept_lever":
            self._settle_lever(p["data"]["lever"], "rejected")
            self._step_used(False, "zamítnuto")
            self._next_phase(now)
        elif p["kind"] == "summer":
            self.st["summer"]["t"] = now.isoformat()
        elif p["kind"] == "curve_fit":
            self.st["cfit"]["t"] = now.isoformat()        # další návrh nejdřív za týden
        elif p["kind"] == "curve_step":
            b = self.st["curve"].get(p["data"]["band"])
            if b:
                b["since"] = now.isoformat()          # další návrh až po další periodě
                b["state"] = "found"
        return True

    def note_write(self, now: datetime, info: dict | None = None) -> dict | None:
        """Započítá zápis do PLC. info = co se zapisuje (pro přehled v panelu); vrátí záznam, do kterého se doplní výsledek."""
        rec = None
        if info:
            rec = {"t": now.isoformat(), "ok": None, "err": "", **info}
            self.st["writelog"] = (self.st["writelog"] + [rec])[-300:]
        w = self.st["writes"]
        d = self.ldate(now)
        if w["date"] != d:
            w.update(date=d, n=0, limited=False)
        w["n"] += 1
        if w["n"] >= self.c(CONF_MAX_WRITES) and not w["limited"]:
            w["limited"] = True
            self.log(now, f"Dosažen denní limit zápisů do PLC ({w['n']}): do půlnoci bez přepínání hystereze", "safety")
        return rec

    def note_manual(self, now: datetime, info: dict) -> None:
        """Změna nastavení mimo optimalizaci. Postupné přestavování (šipky po jedné) se spojí do jednoho záznamu."""
        log = self.st["manlog"]
        last = next((x for x in reversed(log) if x["eid"] == info["eid"]), None)
        own = next((x for x in reversed(self.st["writelog"]) if x["eid"] == info["eid"]), None)
        if (last and last["to"] == info["from"] and last["by"] == info["by"]
                and now - datetime.fromisoformat(last["t"]) < MANUAL_JOIN and not (own and own["t"] > last["t"])):
            log.remove(last)
            info = {**info, "from": last["from"]}
            if info["from"] == info["to"]:              # vráceno zpátky, nic se nezměnilo
                return
        self.st["manlog"] = (log + [{"t": now.isoformat(), **info}])[-300:]

    def writes_today(self, now: datetime) -> dict:
        """Počet zápisů za dnešek (uložený počet se nuluje až dalším zápisem, po půlnoci by platil včerejší)."""
        w = self.st["writes"]
        return dict(w) if w["date"] == self.ldate(now) else {"date": self.ldate(now), "n": 0, "limited": False}

    def why(self, key: str, want: Any, now: datetime) -> str:
        """Proč integrace hodnotu zapisuje (pro přehled zápisů)."""
        if not self.st["enabled"]:
            return "Optimalizace vypnutá: vrací se dočasný zásah"
        if self.st["restore"]:
            return "Návrat původního nastavení"
        if not self.control():
            return "Režim Jen měřit: vrací se dočasný zásah"
        e = self.st["exp"]
        if self.blocking(now) and key == "korekce":
            return "Topení v blocích: podlaha stojí, AN se zatím nenahřívá"
        if key == "heat" and self.st["resp"]["status"] != "running" and self._value("block", now):
            return ("Zkouška: " if e and e["lever"] == "block" else "") + "topení v blocích: " + (
                "znovu topí, aby dům nevychladl" if want else "dům má požadovanou teplotu, podlaha stojí")
        test = "Zkouška: " if e and e["lever"] == {"korekce": "hyst", "heat": "pump", "dhw_on": "dhw"}.get(key, "cap") else ""
        if key == "heat":
            if self.st["resp"]["status"] == "running":
                return "Měření odezvy domu: podlaha " + ("se znovu ohřívá" if want else "stojí")
            return test + ("konec pauzy čerpadla podlahy" if want else "pauza čerpadla podlahy (dům má požadovanou teplotu)")
        if key == "dhw_on":
            return test + ("konec odkladu ohřevu TUV" if want else "odložený další ohřev TUV")
        if key == "night":
            if not want and self.safe(now):
                return "Pojistka: bez omezení výkonu"
            return test + ("omezení výkonu zapnuto" if want else "omezení výkonu vypnuto")
        if key in ("night_from", "night_to"):
            return test + "časy, které spouští a ukončují omezení výkonu"
        if key == "korekce":
            if self.safe(now):
                return "Pojistka: teplejší voda, bez širší hystereze"
            h = self._hyst_wanted(now)
            if h:
                return f"{test or 'Širší '}hystereze nádrže ±{h} °C (přepíná se, když TČ začne nebo přestane topit)"
            return "Teplota vody pro současné pásmo venkovní teploty"
        if key in ("w_hi", "w_lo", "o_lo", "o_hi"):
            return "Úprava ekvitermní křivky podle naučených pásem"
        if key == "summer_temp":
            return "Hranice letního režimu podle naměřených dat"
        return ""

    def write_limited(self, now: datetime) -> bool:
        w = self.st["writes"]
        return w["date"] == self.ldate(now) and w["limited"]

    # ------------------------------------------------------------ návrhy
    def _propose(self, now: datetime, kind: str, title: str, detail: str, data: dict) -> None:
        if self.mode == MODE_AUTO:
            self.log(now, f"{title} — {detail}", "auto")
            self._apply(kind, data, now)
            return
        if self.st["pending"]:
            return
        self.st["seq"] += 1
        self.st["pending"] = {"id": self.st["seq"], "kind": kind, "title": title, "detail": detail,
                              "data": data, "created": now.isoformat()}
        self.events.append({"kind": "suggestion", "id": self.st["seq"], "msg": f"{title} — {detail}",
                            "t": now.isoformat()})

    def _apply(self, kind: str, data: dict, now: datetime) -> None:
        if kind == "start_exp":
            lever = data["lever"]
            value = data.get("value", self._first(lever))
            self.st["levers"][lever].update(status="testing", trial=value)
            self._tried(lever, value)
            if lever == "block":
                self.st["pump"]["bt"] = self._block_times()
            self.st["exp"] = {"lever": lever, "value": value, "start": now.isoformat(), "date": self.ldate(now)}
            self.st["phase"] = f"exp_{lever}"
            name = lever_label(lever, value, data.get("set"))
            self._step_open(now, "lever", name, lever)
            self.log(now, f"Změna č. {self.st['step_seq']} – začíná zkouška: {name} (střídají se dny se změnou a bez ní)", "experiment")
        elif kind == "resp":
            self.st["resp"].update(status="running", stage="wait", t0=now.isoformat(), on=None, end=None, bad=False, cut=False, again=None, why=None)
            self.log(now, "Začíná měření odezvy domu: až se podlaha zastaví, nechá se stát, dokud dům neklesne o 0,2 °C", "experiment")
        elif kind == "accept_lever":
            lev = self.st["levers"][data["lever"]]
            lev["value"] = lev["trial"] if lev.get("trial") is not None else lev["value"]
            self._settle_lever(data["lever"], "rejected")
            self._step_used(True, "používá se")
            self.st["kept"] = [k for k in self.st["kept"] if k != data["lever"]] + [data["lever"]]
            self.st["trips"] = []
            self.st["round"]["improved"] = True
            self.log(now, f"{lever_label(data['lever'], lev['value'], data.get('set'))}: používá se trvale", "experiment")
            self._next_phase(now)
        elif kind == "curve_fit":
            old = tuple(data["old"])
            new = (data.get("o_lo", old[0]), data["w_hi"], data.get("o_hi", old[2]), data["w_lo"])
            for name, b in self.st["curve"].items():
                x = BAND_X[name]
                b["base"] = int(round(curve_line(old, x) + b["base"] - curve_line(new, x)))
            cf = self.st["cfit"]
            cf["sig"] = [list(x) for x in sorted((n, b["base"]) for n, b in self.st["curve"].items()
                                                 if b["state"] == "found")]
            cf.update(pts=[new[1], new[3], new[0], new[2]], t=now.isoformat(),
                      result={"t": now.isoformat(), "old": list(old), "new": list(new), "slope": data["slope"]})
            self.log(now, f"Ekvitermní křivka: venku {old[0]:.0f} °C / voda {old[1]:.0f} °C → {new[0]:.0f} / {new[1]:.0f}, "
                          f"venku {old[2]:.0f} °C / voda {old[3]:.0f} °C → {new[2]:.0f} / {new[3]:.0f} (korekce pásem přepočtena)", "curve")
        elif kind == "summer":
            sm = self.st["summer"]
            old = sm["value"] if sm["value"] is not None else data["old"]
            sm.update(value=data["value"], t=now.isoformat())
            self.log(now, f"Teplota pro letní režim: {old:.0f} → {data['value']:.0f} °C", "curve")
        elif kind == "curve_step":
            b = self.st["curve"][data["band"]]
            b["base"] += data["delta"]
            b["since"] = now.isoformat()
            if data["delta"] < 0:
                b["state"] = "descending"
            self._step_open(now, "water", f"Teplota vody {data['delta']:+d} °C (pásmo {data['band']})", data["band"])
            self.st["steps"][-1]["ref"] = self.st["water_ref"]
            self.log(now, f"Teplota vody v pásmu {data['band']}: korekce {b['base'] - data['delta']:+d} → "
                          f"{b['base']:+d} °C", "curve")

    # ------------------------------------------------------------ hlavní krok
    def tick(self, now: datetime, tr: Tracker, vals: dict) -> dict | None:
        """Vyhodnotí stav a vrátí požadované hodnoty ovládaných entit (nebo None = nic neměnit)."""
        if self.st["enabled"]:
            self._vent_detect(now, vals)
        tr.vent = self.vent_hours(tr)
        if not self.st["enabled"]:
            self.status_text = "Optimalizace je vypnutá"
            return self._disabled(vals)
        if self.st["baseline_start"] is None:
            self.st["baseline_start"] = now.isoformat()
        night_obs.observe(self._night(), now, self._plc_tz(now), vals)
        self._verify_curve(vals)
        dhw_obs.observe(self.st["dhw"], now, self.tz, vals)
        own = tr.last_hours(now, 24)                # vlastní průměr venkovní teploty, jen když jsou data za celý den
        dyn_obs.observe(self.st["dyn"], now, self.tz, vals, tr.an_on,
                        own["out_sum"] / own["out_n"] if own["out_n"] > 22 * 3600 else None)
        self._summer_observe(now, vals)
        out24 = tr.out_avg(now)
        if self.mode == MODE_MEASURE:
            tr.profile = "base" if self.st["phase"] == "baseline" else "measure"
            self.status_text = self._status(now)
            out: dict[str, Any] = {}
            if self.st["restore"] and self.st["originals"]:
                out = {k: v for k, v in self.st["originals"].items() if v is not None}
            out.update(self._release_switches(vals))         # topení / TUV vypnuté integrací → zapnout zpět
            if self.st["resp"]["status"] == "running":
                self.st["resp"].update(status="untested", stage=None)
            return out or None
        if not self.capture_originals(vals, now):
            self.status_text = "Čekám na hodnoty z TČ"
            return None

        self._guards(now, tr, vals, out24)
        if not self.safe(now):
            self._strategy(now, tr, vals, out24)
            if not self.st["pending"] and self.st["resp"]["status"] != "running":
                self._summer(now, tr, vals)
        desired = self._desired(now, tr, vals, out24)
        self.status_text = self._status(now)
        return desired

    # ------------------------------------------------------------ pojistky
    def _guards(self, now: datetime, tr: Tracker, vals: dict, out24: float | None) -> None:
        h, sp = vals.get("house"), vals.get("setpoint")
        if h is not None and sp is not None and h < sp - self.c(CONF_GUARD_DROP):
            if self.st["below_since"] is None:
                self.st["below_since"] = now.isoformat()
            elif now - datetime.fromisoformat(self.st["below_since"]) >= timedelta(minutes=GUARD_MIN):
                self.st["below_since"] = None
                self._trip(now, f"teplota v domě {h:.1f} °C je pod požadovanou {sp:.1f} °C", raise_curve=True, out24=out24)
        else:
            self.st["below_since"] = None
        heating_biv = (vals.get("biv") or vals.get("biv2")) and not vals.get("dhw")
        cap_on = bool(vals.get("night")) and self._cap_wanted(now, out24, ignore_safe=True)
        if heating_biv and cap_on:
            new = min(10.0, max(self.cap_min_out(), out24 if out24 is not None else self.cap_min_out()) + 2.0)
            self.st["cap_min_out"] = new
            self.st["cap_block_date"] = self.ldate(now)
            self.log(now, f"Pojistka: při omezení výkonu sepnul elektrokotel → omezení dnes vypnuto, "
                          f"příště až nad {new:.0f} °C venku", "safety")
        # omezení výkonu nestíhá: kompresor topí přes 2 h v kuse a nádrž je pod cílem
        if cap_on and tr.run and not tr.run["dhw"] and vals.get("tank") is not None and vals.get("target") is not None:
            if now - tr.run["t0"] > timedelta(hours=2) and vals["tank"] < vals["target"] - 3:
                self.st["cap_block_date"] = self.ldate(now)
                self.log(now, "Pojistka: s omezeným výkonem se nádrž 2 h nenahřála → omezení dnes vypnuto", "safety")
                slow = self.st["cap_slow"] = [d for d in self.st["cap_slow"]
                                              if now - datetime.fromisoformat(d) < timedelta(days=10)] + [now.isoformat()]
                if len(slow) >= 3 and out24 is not None:
                    self.st["cap_slow"] = []
                    self.st["cap_min_out"] = new = min(10.0, max(self.cap_min_out(), out24) + 1.0)
                    self.log(now, f"Omezený výkon opakovaně nestačí → příště až nad {new:.0f} °C venku", "safety")
        self._night_check(now, vals, cap_on, self._cap_wanted(now, out24))

    # ------------------------------------------------------------ noční režim: jak se spouští
    def _night(self) -> dict:
        n = self.st.setdefault("night", default_state()["night"])
        for k, v in default_state()["night"].items():
            n.setdefault(k, v)
        return n

    def _next_slot(self, now: datetime) -> datetime:
        """Nejbližší čas po 30 min (aspoň 5 min od teď) – nový čas OD pro spuštění hranou."""
        lt = now.astimezone(self._plc_tz(now)) + timedelta(minutes=5)
        base = lt.replace(minute=0, second=0, microsecond=0)
        return base + timedelta(minutes=30 if lt.minute < 30 else 60)

    def _night_times(self, now: datetime, cap: bool, vals: dict) -> tuple[str, str] | None:
        """Časy od/do pro požadované omezení výkonu (None = časy neměnit)."""
        n = self._night()
        if not cap:
            n["slot"] = n["applied"] = n["want"] = None
            if n["off_needs_do"] and vals.get("night_active"):
                if not n.get("off_slot"):
                    n["off_slot"] = self._next_slot(now).astimezone(self._plc_tz(now)).strftime("%H:%M")
                return (vals.get("night_from") or NIGHT_FROM, n["off_slot"])
            n["off_slot"] = None
            return None
        if n["stage"] == "edge":
            if not n["slot"]:
                n["slot"] = self._next_slot(now).isoformat()
                n["applied"] = None
            s = datetime.fromisoformat(n["slot"]).astimezone(self._plc_tz(now))
            want = (s.strftime("%H:%M"), (s - timedelta(minutes=30)).strftime("%H:%M"))
        else:
            want = (NIGHT_FROM, NIGHT_TO)
        n["want"] = list(want)
        return want

    def _night_check(self, now: datetime, vals: dict, cap_on: bool, wanted: bool) -> None:
        """Zjistí, jestli a jak se noční režim po nastavení spustil (okno, nebo až čas OD) a jestli
        ho vypnutí přepínače ukončí."""
        n = self._night()
        if not wanted and vals.get("night") is False and vals.get("night_active"):
            n["off_since"] = n["off_since"] or now.isoformat()
            if not n["off_needs_do"] and now - datetime.fromisoformat(n["off_since"]) > NIGHT_WAIT:
                n["off_needs_do"] = True
                self.log(now, "Zjištěno: vypnutí přepínače noční režim neukončí → ukončuji ho posunutím času DO", "experiment")
            return
        n["off_since"] = None
        want = n.get("want")
        if (not cap_on or not want or vals.get("night_active") is None
                or vals.get("night_from") != want[0] or vals.get("night_to") != want[1]):
            return
        if n["applied"] is None:
            n["applied"] = now.isoformat()
        start = datetime.fromisoformat(n["applied"])
        if n["stage"] == "edge" and n["slot"]:
            start = max(start, datetime.fromisoformat(n["slot"]))
        if vals.get("night_active"):
            if n["method"] != n["stage"]:
                n["method"], n["fails"] = n["stage"], 0
                n["delay"] = max(0, round((now - start).total_seconds() / 60))
                how = ("stačí, aby byl aktuální čas v rozmezí od–do" if n["stage"] == "window"
                       else "spouští se až v okamžiku času OD, integrace ho proto nastavuje na nejbližší půlhodinu")
                self.log(now, f"Zjištěno: noční režim TČ {how} (projevil se asi za {n['delay']} min)", "experiment")
            return
        if now - start < NIGHT_WAIT or (n["stage"] == "window" and self._in_gap(now)):
            return
        if n["stage"] == "window":
            n.update(stage="edge", slot=None, applied=None, want=None, method=None)
            self.log(now, "Noční režim se při časech 00:00–23:30 nespustil → zkouším, jestli se spouští "
                          "až v okamžiku času OD (čas OD posunu na nejbližší půlhodinu)", "experiment")
            return
        n["fails"] += 1
        if n["fails"] < 2:
            n.update(slot=None, applied=None, want=None)
            self.log(now, "Noční režim se v čase OD nespustil, zkouším to ještě jednou", "experiment")
            return
        n["stage"] = "broken"
        self.st["levers"]["cap"].update(status="broken", value=0, trial=None)
        if self.st["exp"] and self.st["exp"]["lever"] == "cap":
            self._step_close(now, None, "noční režim nejde spustit", used=False)
            self._next_phase(now)
        self.log(now, "Noční režim TČ se nepodařilo spustit (ani v okně, ani časem OD) → omezení výkonu "
                      "nepoužívám", "safety")

    def _plc_tz(self, now: datetime) -> timezone:
        """Čas podle hodin PLC (můžou jít jinak než HA, třeba o hodinu kvůli letnímu času)."""
        return timezone((now.astimezone(self.tz).utcoffset() or timedelta()) + timedelta(minutes=dyn_obs.clock_offset(self.st["dyn"])))

    def _in_gap(self, now: datetime) -> bool:
        lt = now.astimezone(self._plc_tz(now))
        return lt.hour == 23 and lt.minute >= 25 or lt.hour == 0 and lt.minute < 5

    def _trip(self, now: datetime, why: str, raise_curve: bool, out24: float | None) -> None:
        if self.safe(now):                      # pojistka už platí: jen prodloužit, nezvedat znovu
            self.st["safe_until"] = (now + timedelta(hours=SAFE_H)).isoformat()
            return
        self.st["safe_until"] = (now + timedelta(hours=SAFE_H)).isoformat()
        msg = f"Pojistka: {why} → {SAFE_H} h bez zkoušek"
        aired = self.vent_now(now)              # vychladlo větráním, za to nastavení nemůže
        if raise_curve and not aired:
            b = self.st["curve"].get(band_of(out24))
            if b and b["base"] < self.c(CONF_KOR_MAX) and b.get("guard", 0) < 2:
                b["guard"] = b.get("guard", 0) + 1
                b["base"] += 1
                b["state"] = "found"
                b["since"] = now.isoformat()
                msg += f", teplota vody v pásmu {band_of(out24)} +1 °C"
                if self._step_running("water"):
                    self._step_close(now, None, "dům nedržel teplotu, vráceno", used=False)
        if aired:
            msg += " (větralo se, nastavení se proto nemění)"
        self.log(now, msg, "safety")
        if not aired:
            self._back_off(now)

    def _back_off(self, now: datetime) -> None:
        """Dům dvakrát za týden nedržel teplotu → skončit zkoušku topení, jinak ubrat naposledy přijatou úpravu topení."""
        trips = self.st["trips"] = [t for t in self.st["trips"]
                                    if now - datetime.fromisoformat(t) < timedelta(days=7)] + [now.isoformat()]
        if len(trips) < 2:
            return
        e = self.st["exp"]
        if e and e["lever"] in score.HEAT_LEVERS:
            self.st["trips"] = []
            self._step_close(now, None, "vráceno: dům nedržel teplotu", used=False)
            self._settle_lever(e["lever"], "rejected")
            self._next_phase(now)
            self.log(now, "Dům během zkoušky opakovaně nedržel teplotu → zkouška končí, vrací se předchozí nastavení", "safety")
            return
        for k in reversed(self.st["kept"]):
            lev = self.st["levers"].get(k)
            if not lev or not lev["value"] or lev["status"] != "accepted":
                continue
            self.st["trips"] = []
            old = lever_label(k, int(lev["value"]))
            self.st["failed"].append([k, int(lev["value"])])
            lev["value"] = int(lev["value"]) - 1
            lev["status"] = "accepted" if lev["value"] else "rejected"
            for s in reversed(self.st["steps"]):
                if s["key"] == k and s["used"]:
                    s.update(used=False, note="vráceno: při trvalém používání dům nedržel teplotu")
                    break
            self.st["best"] = None
            self.log(now, f"Dům opakovaně nedržel teplotu → {old} se vrací na: {lever_label(k, lev['value'])}", "safety")
            return

    # ------------------------------------------------------------ strategie
    # ------------------------------------------------------------ zkoušky jednotlivých úprav
    def _first(self, lever: str) -> int:
        return max(1, min(LEVER_MAX["hyst"], int(self.c(CONF_HYST)))) if lever == "hyst" else 1

    def _value(self, lever: str, now: datetime) -> int:
        """Hodnota úpravy, která má platit teď (během zkoušky podle toho, jestli je den se změnou)."""
        lev = self.st["levers"][lever]
        if lev["status"] in ("broken", "not_needed"):
            return 0
        # u TUV se den se změnou střídá až po skončeném ohřevu, jinak by se odložený ohřev započítal do dne bez změny
        if lev["status"] == "testing" and self.st["exp"] and (self.st["dhwc"]["arm"] if lever == "dhw" else self.exp_arm(now)) == "test":
            return int(lev["trial"] if lev.get("trial") is not None else self._first(lever))
        if lev["status"] == "accepted" and not lev.get("value"):
            return self._first(lever)
        return int(lev.get("value") or 0)

    def _settle_lever(self, lever: str, off: str) -> None:
        lev = self.st["levers"][lever]
        lev.update(status="accepted" if lev["value"] else off, trial=None)

    def _tried(self, lever: str, value: int) -> None:
        self.st["round"]["tried"].append([lever, value])

    def _candidate(self, now: datetime, vals: dict, keys: tuple | None = None) -> tuple[str, int] | None:
        """Další krok, který se v tomto kole ještě nezkoušel: o stupeň víc, jinak o stupeň míň."""
        tried = self.st["round"]["tried"] + self.st["failed"]
        for k in keys or LEVER_ORDER:
            lev = self.st["levers"][k]
            v = int(lev["value"] or 0)
            if lev["status"] in ("broken", "not_needed", "waiting"):
                continue
            if k == "block" and (vals.get("heat") is None or not self._block_times() or not self._block_weather(vals)):
                continue
            if k == "pump" and self.st["levers"]["block"]["value"]:   # bloky dělají totéž a víc
                continue
            if k == "pump" and vals.get("heat") is None or k == "dhw" and not self._dhw_ready(now, vals):
                continue
            up = self._first(k) if v == 0 else v + 1
            opts = [up] if up <= LEVER_MAX[k] else []
            if v == 0 and k == "hyst" and up > 1 and [k, up] in tried:
                opts.append(1)                       # širší nepomohla, zkusit užší
            if v > 0 and self.st["round"]["n"] > 1:
                opts.append(v - 1)                   # ověřit, že je úprava pořád k něčemu
            for o in opts:
                if [k, o] not in tried:
                    return k, o
        return None

    def _dhw_ready(self, now: datetime, vals: dict) -> bool:
        """Ohřev TUV se smí odkládat, až je z dat jasné, kdy běží ochrana proti legionele (aby se neblokovala)."""
        d = self.st["dhw"]
        if vals.get("dhw_on") is None or vals.get("dhw_temp") is None or not vals.get("dhw_set"):
            return False
        if vals["dhw_set"] < DHW_FLOOR + 3:
            return False
        return bool(d.get("legio")) or bool(d.get("first") and now - datetime.fromisoformat(d["first"]) >= timedelta(days=10))

    def _expect(self, lever: str, value: int, tr: Tracker, now: datetime) -> str:
        """Odhad z vlastních měření, co změna nejspíš přinese."""
        s = tr.an_stats(now, 72)
        if lever == "hyst" and s["on_diff"] is not None and s["off_diff"] is not None and s["off_diff"] - s["on_diff"] > 1:
            w = s["off_diff"] - s["on_diff"]
            new = max(1.0, w + 2 * (value - int(self.st["levers"]["hyst"]["value"] or 0)))
            return (f"Nádrž teď kmitá asi o {w:.1f} °C, se změnou by to bylo asi {new:.1f} °C, tedy ohřevů AN "
                    f"přibližně {score.pct(w / new - 1)}. ").replace(".", ",", 2)
        if lever == "cap" and value and s["run"]:
            return f"Jeden ohřev AN teď trvá asi {s['run']:.0f} min; s menším výkonem poběží TČ déle v kuse a účinněji. "
        if lever == "block" and value:
            t = self._block_times()
            m = self._block_max(value, t)
            return (f"Jakmile má dům požadovanou teplotu, podlaha se vypne a sníží se korekce, aby se AN nenahřívala, nejdéle na "
                    f"{dyn_obs._hm(m.total_seconds() / 60)}. Zapne se s předstihem, protože dům klesne o 0,1 °C za {dyn_obs._hm(t['d1'])} "
                    f"a ohřívat se začne až za {dyn_obs._hm(t['r1'])}. ")
        if lever == "dhw" and value:
            d = dhw_obs.stats(self.st["dhw"], now)
            if d.get("per_day"):
                return (f"TUV se teď ohřívá {d['per_day']:.1f}× denně. ".replace(".", ",", 1)
                        + "Požadovaná teplota se nemění, jen se ohřev začne později. ")
        return ""

    # ------------------------------------------------------------ záznam změn
    def _config(self) -> dict:
        """Nastavení platné při změně (pro historii)."""
        return {"levers": {k: int(v["value"] or 0) for k, v in self.st["levers"].items()},
                "curve": {k: b["base"] for k, b in self.st["curve"].items()}, "pts": self.st["cfit"]["pts"]}

    def _step_running(self, kind: str | None = None) -> dict | None:
        s = self.st["steps"][-1] if self.st["steps"] else None
        return s if s and s["state"] == "running" and (kind is None or s["kind"] == kind) else None

    def _step_open(self, now: datetime, kind: str, title: str, key: str) -> None:
        r = self._step_running()
        if r:                                        # snížení vody platí dál, jen se nestihlo vyhodnotit
            self._step_close(now, None, "nevyhodnoceno (změnilo se počasí)", used=r["kind"] == "water")
        self.st["step_seq"] += 1
        self.st["steps"] = (self.st["steps"] + [{
            "id": self.st["step_seq"], "kind": kind, "key": key, "title": title, "round": self.st["round"]["n"],
            "start": now.isoformat(), "end": None, "state": "running", "m": None, "ref": None, "res": None,
            "used": None, "note": "", "vs_prev": None, "config": self._config()}])[-200:]

    def _step_close(self, now: datetime, m: dict | None, note: str, used: bool | None, ref: dict | None = None,
                    res: dict | None = None) -> None:
        s = self._step_running()
        if not s:
            return
        s.update(end=now.isoformat(), state="done", m=m, note=note, used=used, res=res)
        if ref:
            s["ref"] = ref
        prev = next((p for p in reversed(self.st["steps"][:-1]) if p.get("m")), None)
        if m and prev:
            ch = score.changes(m, prev["m"], same_heat=True, wx=self.wx)
            s["vs_prev"] = {"id": prev["id"], "better": score.describe(ch, True), "worse": score.describe(ch, False)}

    def _step_used(self, used: bool, note: str) -> None:
        if self.st["steps"]:
            self.st["steps"][-1].update(used=used, note=note)

    def exp_metrics(self, now: datetime, tr: Tracker) -> dict | None:
        """Průběžné hodnoty běžící zkoušky (dny se změnou)."""
        e = self.st["exp"]
        if not e:
            return None
        s = self._exp_arm(now, tr, "test")
        return score.metrics(s) if s["hours"] >= 6 else None

    @staticmethod
    def _why_not(res: dict) -> str:
        """Proč se zkoušená změna nenechala (do tabulky a historie)."""
        g, se, de = res["gain"], res.get("se"), (res.get("changes") or {}).get("e")
        if g is None:
            return "vráceno: málo dat"
        if not res["comfort"]:
            return "vráceno: v domě chladněji"
        if res.get("short"):
            return "vráceno: TČ by nestačilo dům vytopit"
        if res.get("biv"):
            return "vráceno: častěji elektrokotel"
        if de is not None and de > score.MAX_E_WORSE:
            return "vráceno: vyšší spotřeba"
        if g >= score.MIN_GAIN and se is not None and g < se:
            return "vráceno: výsledek je nejistý"
        return "vráceno: přínos je příliš malý" if g > 0 else "vráceno: nepomohlo"

    def _exp_se(self, now: datetime, tr: Tracker, start: datetime, lever: str) -> float | None:
        """Nejistota výsledku zkoušky z dvojic po sobě jdoucích dnů se změnou a bez ní."""
        full = [[b for _, b in sorted(days.items()) if b["s"] >= 6 * 3600] for days in self._exp_days(now, tr, start, lever).values()]
        return score.uncertainty(list(zip(*full)), lever, self.wx)

    def _exp_days(self, now: datetime, tr: Tracker, start: datetime, lever: str) -> dict[str, dict[str, dict]]:
        """Dny zkoušky, které se hodnotí: {"test": {den: kbelík}, "ctrl": ...}. U topení se vynechají neúplné dny, a kde
        stání nezpůsobuje sama úprava, i stání na začátku dne ve vyhřátém domě: teplo je z předchozího dne, z druhé strany zkoušky."""
        arms: dict[str, dict[str, list[str]]] = {"test": {}, "ctrl": {}}
        for k in tr.hour_keys(start, now):
            for a, days in arms.items():
                if tr.in_profile(f"{lever}_{a}", k, tr.hours[k]):
                    days.setdefault(k[:10], []).append(k)
        if lever in score.HEAT_LEVERS:
            def used(keys: list[str]) -> list[str]:
                n = tr.idle_start(keys) if lever in ("cap", "hyst") else 0
                return keys[n:] if n >= IDLE_H else keys
            arms = {a: {d: used(keys) for d, keys in days.items()
                        if sum(tr.hours[k]["s"] for k in keys) >= EXP_DAY_H * 3600} for a, days in arms.items()}
        return {a: {d: tr.agg_hours(keys) for d, keys in days.items() if keys} for a, days in arms.items()}

    def _exp_arm(self, now: datetime, tr: Tracker, arm: str) -> dict:
        """Součet hodnocených dnů zkoušky se změnou (test) nebo bez ní (ctrl)."""
        e, out = self.st["exp"], new_bucket()
        for b in self._exp_days(now, tr, datetime.fromisoformat(e["start"]), e["lever"])[arm].values():
            out = merge(out, b)
        return summarize(out)

    def _weather(self, now: datetime, tr: Tracker) -> dict:
        """Vliv venkovní teploty na počty startů z posledních topných dní se stejným nastavením."""
        since, today, groups = self.ldate(now - timedelta(days=WX_DAYS)), self.ldate(now), {}
        for d, b in tr.day_buckets().items():
            if since <= d < today and b["s"] >= 20 * 3600 and b["dd"] >= 3 and b["prof"]:
                groups.setdefault(max(b["prof"], key=b["prof"].get), []).append(b)
        return score.weather(list(groups.values()))

    def _next_phase(self, now: datetime) -> None:
        self.st["exp"] = None
        self.st["phase"] = "levers"

    def _reopen(self, now: datetime, msg: str) -> None:
        """Znovu hledat: vyzkoušet i dřív zamítnuté stupně a prověřit teplotu vody. Do té doby platí dosavadní nastavení."""
        self.st["best"], self.st["failed"] = None, []
        self.st["round"] = {"n": 2, "tried": [], "improved": False}
        self.st["phase"] = "levers"
        for b in self.st["curve"].values():
            if b["state"] == "found":
                b["recheck"] = True
        self.log(now, msg, "experiment")

    def _watch(self, now: datetime, tr: Tracker) -> bool:
        """Jednou denně porovná provoz s prvními dny po nalezení nejlepšího nastavení. True = zhoršilo se, hledá se znovu."""
        w = self.st["watch"]
        if w["date"] == self.ldate(now) or self.vent_now(now):
            return False
        w["date"] = self.ldate(now)
        w["res"] = watch.compare(tr, self.st["best"]["t"], now)
        w["hits"] = w["hits"] + 1 if w["res"]["worse"] else 0
        if w["hits"] < watch.CONFIRM:
            return False
        self._reopen(now, f"Provoz se proti nejlepšímu nastavení zhoršil ({', '.join(w['res']['worse'])}) → začíná nové hledání")
        return True

    def _round_done(self, now: datetime) -> None:
        """V pásmu je naladěno: další kolo, nebo je nalezené nejlepší nastavení."""
        r = self.st["round"]
        if self.st["best"]:
            if now - datetime.fromisoformat(self.st["best"]["t"]) >= RECHECK:
                self._reopen(now, "Nejlepší nastavení se po čase znovu prověří")
            return
        if r["improved"] and r["n"] < MAX_ROUNDS:
            self.st["round"] = {"n": r["n"] + 1, "tried": [], "improved": False}
            self.st["phase"] = "levers"
            self.log(now, f"Kolo {r['n']} přineslo změny → začíná kolo {r['n'] + 1} (úpravy se navzájem ovlivňují)", "experiment")
            return
        self.st["best"] = {"t": now.isoformat(), "round": r["n"], "config": self._config()}
        self.st["watch"] = {"date": None, "hits": 0, "res": None}
        used = [lever_label(k, v) for k, v in self.st["best"]["config"]["levers"].items() if v]
        self.log(now, f"Nalezeno nejlepší nastavení (kolo {r['n']}): {', '.join(used) or 'bez úprav spínání'}, teplota vody podle "
                      f"naučených pásem. Topí se podle něj dál. Když se provoz zhorší, začne hledat znovu, jinak ho prověří po {RECHECK.days} dnech", "experiment")

    def _strategy(self, now: datetime, tr: Tracker, vals: dict, out24: float | None) -> None:
        ph = self.st["phase"]
        if ph == "baseline":
            days = self._baseline_days(now, tr)
            if days >= self.c(CONF_BASELINE_DAYS):
                self.st["baseline_end"] = now.isoformat()
                base = summarize(tr.window(datetime.fromisoformat(self.st["baseline_start"]), now))
                per_day = base["starts_h"] / max(1.0, base["hours"] / 24)
                self.log(now, f"Výchozí stav změřen ({days} dní): {per_day:.0f} startů TČ za den na topení, "
                              f"průměrný běh {base['run_h_avg'] or 0:.0f} min", "baseline")
                self.st["baseline_m"] = score.metrics(base)
                if per_day <= 10:
                    for k in ("cap", "hyst", "block"):
                        self.st["levers"][k]["status"] = "not_needed"
                    self.log(now, "TČ nestartuje často, zkoušky omezení spínání TČ nejsou potřeba")
                pump_day = (base["pump_starts"] or 0) / max(1.0, base["hours"] / 24)
                if pump_day <= 12:
                    self.st["levers"]["pump"]["status"] = "not_needed"
                    self.log(now, f"Čerpadlo podlahy spíná jen {pump_day:.0f}× denně, zkouška pauz není potřeba")
                if (self.st["baseline_m"]["tuv"] or 0) <= 1.5:
                    self.st["levers"]["dhw"]["status"] = "not_needed"
                self._next_phase(now)
            return
        if ph == "levers":
            for k in LEVER_ORDER:
                lev = self.st["levers"][k]
                if lev["status"] == "awaiting":
                    self._propose(now, "accept_lever", f"Používat trvale: {lever_label(k, lev['trial'] or 0, vals.get('dhw_set'))}",
                                  f"Výsledek zkoušky: {(lev['result'] or {}).get('reason', '')}.", {"lever": k, "set": vals.get("dhw_set")})
                    return
            if self._resp_plan(now, vals, out24):
                return
            c = self._candidate(now, vals)
            if c:
                k, v = c
                self._propose(now, "start_exp", f"Vyzkoušet: {lever_label(k, v, vals.get('dhw_set'))}",
                              self._expect(k, v, tr, now) + "Několik dní se budou střídat dny se změnou a bez ní, pak se porovnají.",
                              {"lever": k, "value": v, "set": vals.get("dhw_set")})
                return
            self.st["phase"] = "curve"
            for b in self.st["curve"].values():          # úpravy se mohly změnit: pásma znovu prověřit
                if b["state"] == "found" and self.st["round"]["improved"]:
                    b["recheck"] = True
                b["since"] = now.isoformat()             # dny předchozích zkoušek do hodnocení vody nepatří
            self.st["curve_t"] = now.isoformat()
            self.log(now, "Začíná ladění teploty vody (ekvitermní křivky) podle pásem venkovní teploty", "curve")
            return
        if ph.startswith("exp_") and self.st["exp"]:
            self._evaluate_exp(now, tr, vals)
            return
        if ph == "curve":
            if self.st["best"] and self._watch(now, tr):
                return
            if (self.st["resp"]["again"] or self.st["resp"]["status"] == "running") and self._resp_plan(now, vals, out24):
                return
            # bloky čekaly na odezvu domu nebo na slabší mráz
            if (self.st["levers"]["block"]["status"] == "untested" and not self.st["pending"] and out24 is not None
                    and out24 >= BLOCK_MIN_OUT + 2 and self._candidate(now, vals, ("block",))):
                self._propose(now, "start_exp", f"Vyzkoušet: {lever_label('block', 1)}",
                              self._expect("block", 1, tr, now) + "Několik dní se budou střídat dny se změnou a bez ní, pak se porovnají.",
                              {"lever": "block", "value": 1})
                if self.st["exp"] or self.st["pending"]:
                    return
            lev = self.st["levers"]["cap"]
            if lev["status"] == "waiting" and out24 is not None and out24 >= self.cap_min_out() + 1:
                self._propose(now, "start_exp", f"Vyzkoušet: {LEVERS['cap']}",
                              "Oteplilo se, dá se dokončit odložená zkouška.", {"lever": "cap", "value": 1})
                if self.st["exp"] or self.st["pending"]:
                    return
            self._curve(now, tr, vals, out24)

    def _resp_plan(self, now: datetime, vals: dict, out24: float | None) -> bool:
        """Navrhne nebo spustí měření odezvy domu. True = měří se nebo čeká návrh, nic dalšího nezačínat."""
        r = self.st["resp"]
        if r["status"] == "running":
            return True
        if (r["status"] != "untested" or not vals.get("heat") or vals.get("summer_active") or out24 is None
                or not -5 <= out24 <= 12):
            return False
        if self.vent_now(now):                                   # nejdřív ať se dům po větrání srovná
            return True
        if r["again"] == "go":
            if not self.st["pending"]:
                self._apply("resp", {}, now)
            return True
        self._propose(now, "resp", "Změřit odezvu domu" + (" znovu" if r["again"] else ""),
                      (r["why"] or "") +
                      "Jednou se nechá podlaha stát, dokud dům neklesne o 0,2 °C (nejdéle 10 h), pak se topení zase zapne. "
                      "Tím se zjistí, za jak dlouho dům začne chladnout a za jak dlouho se znovu ohřeje. Během měření pokud možno nevětrejte.", {})
        return True

    def _baseline_days(self, now: datetime, tr: Tracker) -> int:
        start = self.ldate(datetime.fromisoformat(self.st["baseline_start"]))
        n = 0
        for d, b in tr.day_buckets().items():
            if start <= d < self.ldate(now) or d == start:
                s = summarize(b)
                if s["hours"] >= 20 and s["dd"] >= 3:
                    n += 1
        return n

    def exp_arm(self, now: datetime) -> str | None:
        e = self.st["exp"]
        if not e:
            return None
        block = DHW_BLOCK if e["lever"] == "dhw" else 1
        return "test" if self._exp_day(now) // block % 2 == 0 else "ctrl"

    def _exp_day(self, now: datetime) -> int:
        return (datetime.strptime(self.ldate(now), "%Y-%m-%d") - datetime.strptime(self.st["exp"]["date"], "%Y-%m-%d")).days

    def _evaluate_exp(self, now: datetime, tr: Tracker, vals: dict) -> None:
        e = self.st["exp"]
        lever = e["lever"]
        start = datetime.fromisoformat(e["start"])
        if lever == "cap" and now - start > timedelta(days=4):
            used = tr.profile_bucket("cap_test", start, now)["s"] + tr.profile_bucket("cap_ctrl", start, now)["s"]
            if used < 24 * 3600:
                self._settle_lever("cap", "waiting")
                self._step_close(now, None, "odloženo, venku je moc zima", used=False)
                self.log(now, "Test omezení výkonu odložen: venku je pod "
                              f"{self.cap_min_out():.0f} °C, zkusí se, až se oteplí", "experiment")
                self._next_phase(now)
                return
        t, c = self._exp_arm(now, tr, "test"), self._exp_arm(now, tr, "ctrl")
        need = self.c(CONF_EXP_HOURS)
        timeout = now - start > timedelta(days=EXP_MAX_DAYS)
        if lever == "dhw" and self._exp_day(now) % DHW_BLOCK and not timeout:
            return                                           # ohřevy TUV se hodnotí jen z celých dnů

        def enough(h: float) -> bool:
            return t["hours"] >= h and c["hours"] >= h and t["dd"] >= h / 24 * 2 and c["dd"] >= h / 24 * 2
        if not enough(min(need, 48)) and not timeout:
            return
        m, ref = score.metrics(t), score.metrics(c)
        self.wx = self._weather(now, tr)
        res = score.evaluate(m, ref, lever, self.wx)
        # rozhodnout, až když je výsledek zřetelně větší než náhodné rozdíly mezi dny; nejdéle 2× plánovaná doba
        se = res["se"] = self._exp_se(now, tr, start, lever)
        g, last = res["gain"], enough(2 * need) or timeout
        if g is not None and not last:
            if se is None:
                return
            k = 1.65 if enough(need) else 2.6
            sure = g - k * se >= (0.0 if enough(need) else score.MIN_GAIN) if g >= score.MIN_GAIN else g + k * se < score.MIN_GAIN
            if not sure and (res["comfort"] or not enough(need)):
                return
        elif not last:
            return
        if res["accept"] and se is not None and g < se:
            res.update(accept=False, reason=res["reason"] + "; rozdíl je menší než náhodné výkyvy mezi dny")
        value = e.get("value", 1)
        res.update(t=now.isoformat(), test=m, ctrl=ref, value=value)
        lev = self.st["levers"][lever]
        name = lever_label(lever, value, vals.get("dhw_set"))
        self._step_close(now, m, "čeká na schválení" if res["accept"] else self._why_not(res), used=False, ref=ref, res=res)
        lev["result"] = res
        if res["accept"]:
            self.st["exp"] = None
            self.st["phase"] = "levers"
            lev["status"] = "awaiting"                   # dokud se neschválí, nepoužívá se
            self._propose(now, "accept_lever", f"Používat trvale: {name}",
                          f"Výsledek zkoušky: {res['reason']}.", {"lever": lever, "set": vals.get("dhw_set")})
        else:
            self._settle_lever(lever, "rejected")
            if not res["comfort"] or res.get("short") or res.get("biv"):
                self.st["failed"].append([lever, value])   # ochladila dům: v dalších kolech už ne, až při prověření
            self.log(now, f"Zkouška „{name}“ nepomohla ({res['reason']}) → vrací se předchozí nastavení", "experiment")
            self._next_phase(now)

    # ------------------------------------------------------------ ladění křivky
    def _curve(self, now: datetime, tr: Tracker, vals: dict, out24: float | None) -> None:
        if vals.get("summer_active"):           # v letním režimu se netopí – křivka se neladí
            return
        if self._curve_fit(now, vals):
            return
        name = band_of(out24)
        b = self._band(name, now)
        since = datetime.fromisoformat(b["since"])
        # dům s pomalou odezvou potřebuje mezi změnami vody víc času
        back = dyn_obs.stats(self.st["dyn"])["back"] or 0
        period = max(timedelta(days=self.c(CONF_SETTLE_DAYS)), timedelta(minutes=min(3 * back, 6 * 1440)))
        # ostatní známá pásma se mají doladit taky, ale na počasí, které nepřichází, se nečeká věčně
        open_ = any(x["state"] != "found" or x.get("recheck") for n, x in self.st["curve"].items() if n != name)
        waits = open_ and bool(self.st["curve_t"]) and now - datetime.fromisoformat(self.st["curve_t"]) < CURVE_WAIT
        if b["state"] == "found" and not b.get("recheck") and not self.st["best"] and not self.st["pending"] and not waits:
            self._round_done(now)
            return
        if now - since < period:
            return
        w = summarize(tr.window(since + timedelta(hours=24), now,
                                lambda k, b: k not in tr.vent and not b["prof"].get("resp")))
        if w["hours"] < 36 or w["dev_mean"] is None:
            return
        dev, below, duty = w["dev_mean"], w["below_frac"], w["pump_duty"] or 0
        comfort_ok = dev >= -0.1 and below <= 0.08
        at_limit = duty >= 0.95 and dev < -0.05
        m = score.metrics(w)
        s = self._step_running("water")
        if s and s["key"] == name:                       # vyhodnotit předchozí snížení teploty vody
            good = comfort_ok and not at_limit
            self.wx = self._weather(now, tr)
            res = score.evaluate(m, s["ref"], wx=self.wx) if s["ref"] else None
            if res and good:                             # o chlad jde až pod hranicí, která se tu hlídá
                res["worse"] = [x for x in res["worse"] if x != "v domě chladněji"]
                res["reason"] = res["reason"].replace(", v domě chladněji", "").replace("; horší: v domě chladněji", "")
            self._step_close(now, m, "dům drží teplotu, zůstává" if good else "dům nedržel teplotu, vráceno", used=good, res=res)
            self.st["round"]["improved"] = self.st["round"]["improved"] or good
        self.st["water_ref"] = m
        cut = self.st["pump"]["cut"]
        if not comfort_ok and not at_limit and not s and duty < 0.7 and cut > 0.4 and self.st["levers"]["block"]["value"]:
            # teplé vody je dost (podlaha běží jen část dne), dům klesá kvůli blokům: zkrátit je, ne přidávat teplotu
            self.st["pump"]["cut"] = max(BLOCK_CUT[0], round(cut * 0.7, 3))
            b["since"] = now.isoformat()
            self.log(now, f"Pásmo {name}: dům po blocích klesal víc, než má → podlaha bude stát kratší dobu, teplota vody se nemění", "curve")
            return
        if not comfort_ok or at_limit:
            if b["base"] < self.c(CONF_KOR_MAX):
                b["base"] += 1
            b["state"], b["recheck"] = "found", False
            b["since"] = now.isoformat()
            self.log(now, f"Pásmo {name}: dům nedržel teplotu (odchylka {f"{dev:+.2f}".replace(".", ",")} °C, čerpadlo {duty * 100:.0f} %) "
                          f"→ korekce zpět na {b['base']:+d} °C", "curve")
            return
        if b["state"] == "found":
            if now - since < timedelta(days=7) and not b.get("recheck"):
                return
            if not (dev >= 0.25 and duty < 0.6):
                b["since"], b["recheck"] = now.isoformat(), False   # drží, nic neměnit; zkontrolovat za týden
                if self.st["best"]:
                    self._round_done(now)
                return
        target = w["target_mean"] if w["target_mean"] is not None else vals.get("target")
        new = b["base"] - 1
        est = None if target is None else min(target + new, target - 1)
        if new < self.c(CONF_KOR_MIN) or (est is not None and est < self.c(CONF_WATER_MIN)):
            b["recheck"] = False
            if b["state"] != "found":
                b["state"] = "found"
                self.log(now, f"Pásmo {name}: dosažena spodní mez teploty vody", "curve")
            b["since"] = now.isoformat()
            return
        self._propose(now, "curve_step", f"Snížit teplotu vody o 1 °C (pásmo {name})",
                      f"Posledních dní dům držel teplotu (odchylka {f"{dev:+.2f}".replace(".", ",")} °C, čerpadlo běželo {duty * 100:.0f} % času).",
                      {"band": name, "delta": -1})

    def _band(self, name: str, now: datetime) -> dict:
        bands = self.st["curve"]
        if name not in bands:
            order = [n for _, _, n in BANDS]
            i = order.index(name)
            near = sorted((abs(order.index(n) - i), n) for n in bands)
            if self.st["cfit"]["pts"]:
                base = 0                     # křivka už je proložená naučenými pásmy
            else:
                base = bands[near[0][1]]["base"] if near else int(round((self.st["originals"] or {}).get("korekce") or 0))
            bands[name] = {"base": base, "state": "descending", "since": now.isoformat()}
            self.log(now, f"Nové pásmo venkovní teploty {name}: začínám s korekcí {base:+d} °C", "curve")
        return bands[name]

    # ------------------------------------------------------------ celá ekvitermní křivka
    def _pts(self, vals: dict) -> tuple[float, float, float, float] | None:
        try:
            pts = tuple(float(vals[k]) for k in ("o_lo", "w_hi", "o_hi", "w_lo"))
        except (KeyError, TypeError, ValueError):
            return None
        return pts if pts[2] - pts[0] >= 5 else None

    def _verify_curve(self, vals: dict) -> None:
        """Ověřuje, že PLC počítá teplotu vody jako přímku mezi body (jinak se body neměnit)."""
        pts, tg, out = self._pts(vals), vals.get("target"), vals.get("out")
        if pts is None or tg is None or out is None:
            return
        if (vals.get("korekce") or 0) <= BLOCK_KOR + 1:      # stání v bloku: PLC může teplotu vody zdola omezit
            return
        cf = self.st["cfit"]
        e = tg - curve_line(pts, out)
        kor = vals.get("korekce") or 0
        cf["n"] += 1
        if abs(e) <= 1.0:
            cf["ok"] += 1
            if abs(kor) >= 2:
                cf["kor_out"] += 1
        elif abs(e - kor) <= 1.0:
            cf["ok"] += 1
            cf["kor_in"] += 1
        if cf["n"] > 4000:
            for k in ("n", "ok", "kor_in", "kor_out"):
                cf[k] //= 2

    def curve_verified(self) -> bool | None:
        cf = self.st["cfit"]
        if cf["n"] < 120:
            return None
        return cf["ok"] / cf["n"] >= 0.9

    def _curve_fit(self, now: datetime, vals: dict) -> bool:
        """Z naučených pásem proloží přímku a navrhne nové body křivky (teploty vody)."""
        cf = self.st["cfit"]
        if self.st["pending"] or not self.curve_verified():
            return False
        if cf["t"] and now - datetime.fromisoformat(cf["t"]) < CURVE_REFIT:
            return False
        pts = self._pts(vals)
        if pts is None:
            return False
        pairs = [(BAND_X[n], curve_line(pts, BAND_X[n]) + b["base"]) for n, b in self.st["curve"].items()
                 if b["state"] == "found"]
        # sklon se dá spolehlivě určit jen z pásem dost daleko od sebe (ne ze dvou sousedních)
        if len(pairs) < 2 or max(x for x, _ in pairs) - min(x for x, _ in pairs) < 8:
            return False
        sig = sorted((n, b["base"]) for n, b in self.st["curve"].items() if b["state"] == "found")
        if cf.get("sig") == [list(x) for x in sig]:
            return False                                 # od minula se nic nového nenaučilo
        cf["sig"] = [list(x) for x in sig]
        xm = sum(x for x, _ in pairs) / len(pairs)
        ym = sum(y for _, y in pairs) / len(pairs)
        cov = sum((x - xm) * (y - ym) for x, y in pairs)
        var = sum((x - xm) ** 2 for x, _ in pairs)
        o_lo, cur_hi, o_hi, cur_lo = pts
        # sklon = o kolik °C teplejší voda na 1 °C chladněji venku; měnit opatrně (pásma blízko sebe
        # dávají nejistý sklon, extrapolace do mrazu by jinak mohla ujet)
        cur_slope = (cur_hi - cur_lo) / (o_hi - o_lo)
        fit = -cov / var
        slope = max(0.15, min(0.8, cur_slope + max(-0.1, min(0.1, fit - cur_slope))))
        lo_min = max(20, int(self.c(CONF_WATER_MIN)))
        # všechny čtyři body: PLC umí jen celé stupně, proto se hledá kombinace, která naučenou přímku
        # vystihne nejlépe (posun venkovních bodů dovolí jemnější sklon a správný konec přímky)
        orig = self.st["originals"] or {}
        a0, b0 = round(orig.get("o_lo") or o_lo), round(orig.get("o_hi") or o_hi)

        def wish(x: float) -> float:
            return ym - slope * (x - xm)

        def near(x: int) -> int:                         # nejvýš o 2 °C proti dnešní křivce
            now_w = int(round(curve_line(pts, x)))
            return max(now_w - 2, min(now_w + 2, int(round(wish(x)))))
        best = None
        for nlo in range(max(a0 - 4, round(o_lo) - 2), min(a0 + 4, round(o_lo) + 2) + 1):
            for nhi in range(max(b0 - 4, round(o_hi) - 2), min(b0 + 4, round(o_hi) + 2) + 1):
                lo = max(lo_min, near(nhi))
                cand = (nlo, min(50, max(lo + 1, near(nlo))), nhi, lo)
                err = sum((curve_line(cand, x) - y) ** 2 for x, y in pairs) / len(pairs)
                err += 0.15 * sum((curve_line(cand, x) - wish(x)) ** 2 for x in (-15, 0, 12)) / 3
                err += 0.02 * (abs(nlo - o_lo) + abs(nhi - o_hi))            # zbytečně neměnit
                if best is None or err < best[0] - 1e-9:
                    best = (err, cand)
        cf["t"] = now.isoformat()
        if best is None or best[1] == tuple(round(x) for x in pts):
            return False
        n_lo, w_hi, n_hi, w_lo = best[1]
        self._propose(now, "curve_fit", f"Upravit ekvitermní křivku (venku/voda): {o_lo:.0f}/{pts[1]:.0f} a {o_hi:.0f}/{pts[3]:.0f} → "
                                        f"{n_lo}/{w_hi} a {n_hi}/{w_lo} °C",
                      f"Proloženo {len(pairs)} naučenými pásmy venkovní teploty (sklon {slope:.2f} °C vody na 1 °C venku). "
                      "Korekce pásem se přepočte, takže "
                      "v naučených pásmech zůstane teplota vody stejná a nenaučená pásma začnou z lepšího odhadu.",
                      {"w_hi": w_hi, "w_lo": w_lo, "o_lo": n_lo, "o_hi": n_hi, "old": list(pts), "slope": round(slope, 2)})
        return True

    # ------------------------------------------------------------ letní režim
    def _summer_observe(self, now: datetime, vals: dict) -> None:
        sm = self.st["summer"]
        act = vals.get("summer_active")
        if act is None:
            return
        day = self.ldate(now)
        if act and day not in sm["sdays"]:
            sm["sdays"] = (sm["sdays"] + [day])[-120:]
        if sm["prev"] is not None and bool(sm["prev"]) != bool(act):
            sm["obs"] = (sm["obs"] + [{"t": now.isoformat(), "active": bool(act), "out": vals.get("out"),
                                       "out24": vals.get("out24_plc"), "limit": vals.get("summer_temp")}])[-30:]
        sm["prev"] = bool(act)

    def summer_fit(self, tr: Tracker) -> dict | None:
        """Z denních dat: teplo pro topení vs. venkovní teplota → teplota, nad kterou se netopí."""
        sm = self.st["summer"]
        pts = []
        for d, b in tr.day_buckets().items():
            if d in sm["sdays"]:
                continue
            s = summarize(b)
            if s["hours"] < 20 or s["out_mean"] is None or s["dev_mean"] is None or s["dev_mean"] < -0.15:
                continue
            pts.append((s["out_mean"], s["q_h"] / (s["hours"] / 24)))
        if len(pts) < 14:
            return None
        xs, ys = [x for x, _ in pts], [y for _, y in pts]
        if max(xs) - min(xs) < 6:
            return None
        xm, ym = sum(xs) / len(xs), sum(ys) / len(ys)
        sxx = sum((x - xm) ** 2 for x in xs)
        sxy = sum((x - xm) * (y - ym) for x, y in pts)
        syy = sum((y - ym) ** 2 for y in ys)
        if sxx <= 0 or syy <= 0 or sxy >= 0:
            return None
        b = sxy / sxx
        tb = xm - ym / b
        r2 = sxy * sxy / (sxx * syy)
        return {"tb": tb, "r2": r2, "n": len(pts)}

    def _summer(self, now: datetime, tr: Tracker, vals: dict) -> None:
        sm = self.st["summer"]
        cur = vals.get("summer_temp")
        orig = (self.st["originals"] or {}).get("summer_temp")
        if cur is None or orig is None:
            return
        h, sp = vals.get("house"), vals.get("setpoint")
        # pojistka: v letním režimu dům chladne → hranici zvednout
        if vals.get("summer_active") and h is not None and sp is not None and h < sp - 0.3:
            sm["low_since"] = sm["low_since"] or now.isoformat()
            if now - datetime.fromisoformat(sm["low_since"]) >= SUMMER_GUARD and cur < orig:
                sm["value"] = min(orig, cur + 1)
                sm["block_until"] = (now + timedelta(days=30)).isoformat()
                sm["low_since"] = None
                self.log(now, f"Pojistka: v letním režimu dům chladne ({h:.1f} °C) → teplota pro letní režim "
                              f"{cur:.0f} → {sm['value']:.0f} °C", "safety")
            return
        sm["low_since"] = None
        if sm["block_until"] and now < datetime.fromisoformat(sm["block_until"]):
            return
        if sm["t"] and now - datetime.fromisoformat(sm["t"]) < SUMMER_REFIT:
            return
        fit = self.summer_fit(tr)
        sm["t"] = now.isoformat()
        if not fit:
            return
        sm.update(tb=round(fit["tb"], 1), r2=round(fit["r2"], 2), n=fit["n"])
        if fit["r2"] < 0.6:
            return
        target = max(SUMMER_MIN, min(orig, round(fit["tb"] + 1)))
        new = max(target, cur - 2)                 # nejvýš o 2 °C najednou
        if new >= cur:
            return
        self._propose(now, "summer", f"Snížit teplotu pro letní režim: {cur:.0f} → {new:.0f} °C",
                      f"Z {fit['n']} dní vychází, že nad asi {fit['tb']:.0f} °C venku dům topení nepotřebuje "
                      f"(spolehlivost R² {fit['r2']:.2f}). Nad hranicí letního režimu se netopí, takže se netopí zbytečně "
                      "ve slunečných přechodných dnech. Když by dům v letním režimu chladl, hranice se sama zvedne.",
                      {"value": float(new), "old": float(cur)})

    def summer_findings(self) -> list[str]:
        sm = self.st["summer"]
        out = []
        ob = [o for o in sm.get("obs", []) if o.get("limit") is not None]
        on = [o for o in ob if o["active"]]
        if on:
            d24 = [abs(o["out24"] - o["limit"]) for o in on if o.get("out24") is not None]
            dnow = [abs(o["out"] - o["limit"]) for o in on if o.get("out") is not None]
            if d24 and dnow:
                by = "24h průměru venkovní teploty" if sum(d24) / len(d24) < sum(dnow) / len(dnow) else "okamžité venkovní teploty"
                out.append(f"PLC zapíná letní režim podle {by} (pozorováno {len(on)}×).")
        if sm.get("tb") is not None:
            out.append(f"Odhad: dům nepotřebuje topit nad {sm['tb']:.1f} °C venku (z {sm['n']} dní, R² {sm['r2']:.2f}"
                       f"{'' if (sm['r2'] or 0) >= 0.6 else ', zatím nespolehlivé'}).")
        else:
            out.append("Odhad teploty, nad kterou se netopí, potřebuje aspoň 14 topných dní s rozdílnou venkovní teplotou.")
        return out

    # ------------------------------------------------------------ pauzy čerpadla podlahy
    def _pump_wanted(self, now: datetime, vals: dict | None = None) -> bool:
        if vals and vals.get("summer_active"):
            return False
        if self._value("block", now):
            if vals and not self._block_weather(vals):
                return False
        elif not self._value("pump", now):
            return False
        return not (self.safe(now) or self.write_limited(now))

    def _block_weather(self, vals: dict) -> bool:
        return not vals.get("summer_active") and vals.get("out") is not None and vals["out"] >= BLOCK_MIN_OUT

    def _block_times(self) -> dict | None:
        """Za jak dlouho dům klesne o 0,1 °C a za jak dlouho se po zapnutí začne ohřívat. Bez toho se bloky neplánují."""
        s = dyn_obs.stats(self.st["dyn"])
        return {"d1": s["d1"], "r1": s["r1"]} if s["d1"] and s["r1"] is not None else None

    def _block_max(self, value: int, t: dict | None) -> timedelta:
        """Jak dlouho smí podlaha stát: než dům klesne o 0,1 °C, minus doba, než po zapnutí začne hřát."""
        lo, hi = BLOCK_LIM[2 if value > 1 else 1]
        if not t:
            return timedelta(minutes=lo)
        return timedelta(minutes=max(lo, min(hi, t["d1"] - t["r1"] * (0.5 if value > 1 else 1.0))) * self.st["pump"]["cut"])

    def _block_learn(self, now: datetime, h: float | None, sp: float | None) -> None:
        """Dům po zapnutí ještě chvíli chladne. Když klesne víc, než má, příští stání se zkrátí, jinak se pomalu vrací."""
        p = self.st["pump"]
        c = p["chk"]
        if not c:
            return
        if self.vent_now(now) or h is None or sp is None:
            p["chk"] = None
            return
        c["min"] = min(c["min"], h - sp)
        r1 = (p["bt"] or {}).get("r1") or 120
        if p["pause"] is None and now - datetime.fromisoformat(c["t"]) < timedelta(minutes=min(480, max(120, r1) + 60)):
            return
        k = 0.8 if c["min"] < -0.25 else 1.05 if c["min"] > -0.15 else 1.0
        p["cut"] = round(max(BLOCK_CUT[0], min(BLOCK_CUT[1], p["cut"] * k)), 3)
        p["chk"] = None

    def blocking(self, now: datetime) -> bool:
        """Právě se stojí v bloku (podlaha vypnutá, korekce snížená)."""
        p = self.st["pump"]
        return bool(p["pause"] and p["block"] and self.st["resp"]["status"] != "running" and not self.safe(now))

    def _pump_step(self, now: datetime, vals: dict) -> bool | None:
        """Vrátí požadovaný stav vypínače Topení (None = nesahat)."""
        p = self.st["pump"]
        pump, h, sp, heat = vals.get("pump"), vals.get("house"), vals.get("setpoint"), vals.get("heat")
        prev, p["prev"] = p["prev"], pump
        if heat is None:
            return None
        # po zapnutí topení musí čerpadlo naběhnout, když je v domě chladněji
        if p["resume"]:
            if pump:
                p["resume"], p["fails"] = None, 0
            elif now - datetime.fromisoformat(p["resume"]) > PUMP_RESUME_WAIT:
                p["resume"] = None
                if h is not None and sp is not None and h < sp:
                    p["fails"] += 1
                    if p["fails"] >= 2:
                        for k in ("pump", "block"):
                            self.st["levers"][k].update(status="broken", value=0, trial=None)
                        if self.st["exp"] and self.st["exp"]["lever"] in ("pump", "block"):
                            self._step_close(now, None, "čerpadlo se po pauze nerozběhlo", used=False)
                            self._next_phase(now)
                        self.log(now, "Po zapnutí Topení čerpadlo podlahy nenaběhlo → pauzy ani topení v blocích nepoužívám", "safety")
        self._block_learn(now, h, sp)
        wanted = self._pump_wanted(now, vals)
        if p["pause"]:
            start = datetime.fromisoformat(p["pause"])
            cold = h is not None and sp is not None and h <= sp - PUMP_DROP + 1e-6
            if not wanted or h is None or sp is None or cold or now - start >= self._pause_max(now):
                p["pause"] = None
                p["resume"] = now.isoformat() if cold else None
                p["chk"] = {"t": now.isoformat(), "min": h - sp} if p["block"] and h is not None and sp is not None else None
                p["block"] = 0
                return True
            return False
        if p["owned"]:
            if heat:
                p["owned"] = False
                return None
            return True
        if wanted and heat and prev and pump is False and h is not None and sp is not None and h >= sp - 0.05:
            p.update(pause=now.isoformat(), owned=True, n=p["n"] + 1, block=self._value("block", now))
            return False
        return None

    def _pause_max(self, now: datetime) -> timedelta:
        """Nejdelší pauza podlahy; delší stupeň se řídí změřenou odezvou domu."""
        if self.st["pump"]["block"]:
            return self._block_max(self.st["pump"]["block"], self.st["pump"]["bt"] or self._block_times())
        if self._value("pump", now) < 2:
            return PUMP_PAUSE_MAX
        d1 = dyn_obs.stats(self.st["dyn"])["d1"]
        return timedelta(minutes=max(90, min(240, 0.8 * d1 if d1 else 120)))

    # ------------------------------------------------------------ odezva domu (jednorázové měření)
    def _resp_step(self, now: datetime, vals: dict) -> bool | None:
        """Vrátí požadovaný stav vypínače Topení během měření odezvy (None = nesahat)."""
        r = self.st["resp"]
        if r["status"] != "running":
            return None
        h, sp, heat = vals.get("house"), vals.get("setpoint"), vals.get("heat")
        p = self.st["pump"]
        since = now - datetime.fromisoformat(r["t0"])
        if r["stage"] == "off":
            if (r["bad"] or h is None or sp is None or self.safe(now) or h <= min(r["h0"] - RESP_DROP, sp) + 1e-6
                    or h <= sp - 0.3 + 1e-6 or since >= RESP_MAX):
                r.update(stage="on", on=now.isoformat())
                return True
            return False
        if r["stage"] == "on":
            if not heat:
                return True
            p["owned"] = False
            if (h is not None and sp is not None and h >= sp) or now - datetime.fromisoformat(r["on"]) >= RESP_BACK:
                if r["bad"]:
                    r.update(status="untested", stage=None, bad=False, cut=True, again="ask")
                    self.log(now, "Přerušené měření odezvy domu neplatí, navrhne se znovu", "experiment")
                else:
                    r.update(status="done", stage=None, again=None, end=now.isoformat())
                    self.log(now, "Měření odezvy domu skončilo", "experiment")
            return None
        # čeká se, až se podlaha sama zastaví a dům má požadovanou teplotu
        if heat and not vals.get("pump") and h is not None and sp is not None and h >= sp and not self.safe(now) and not self.vent_now(now):
            r.update(stage="off", t0=now.isoformat(), h0=h)
            p.update(owned=True, pause=None, resume=None)
            return False
        if since > RESP_WAIT:
            r.update(status="skipped", stage=None, again=None)
        return None

    # ------------------------------------------------------------ méně časté ohřevy TUV
    def _dhw_step(self, now: datetime, vals: dict) -> bool | None:
        """Požadovaný stav vypínače ohřevu TUV (None = nesahat). Po ohřevu ho vypne a zapne, až TUV klesne na práh;
        ohřev pak proběhne normálně na požadovanou teplotu. V den ochrany proti legionele neblokuje."""
        q = self.st["dhwc"]
        on, temp, sw, sp = vals.get("dhw"), vals.get("dhw_temp"), vals.get("dhw_on"), vals.get("dhw_set")
        prev, q["prev"] = q["prev"], on
        if self.st["exp"] and self.st["exp"]["lever"] == "dhw":
            if q["arm"] is None or prev and on is False:
                q["arm"] = self.exp_arm(now)
        else:
            q["arm"] = None
        if sw is None:
            return None
        if q["resume"]:
            if on:
                q["resume"], q["fails"] = None, 0
            elif now - datetime.fromisoformat(q["resume"]) > DHW_WAIT:
                q["resume"] = None
                q["fails"] += 1
                if q["fails"] >= 2:
                    self.st["levers"]["dhw"].update(status="broken", value=0, trial=None)
                    if self.st["exp"] and self.st["exp"]["lever"] == "dhw":
                        self._step_close(now, None, "TUV se po zapnutí nezačala ohřívat", used=False)
                        self._next_phase(now)
                    self.log(now, "Po zapnutí se TUV nezačala ohřívat → odkládání ohřevu TUV nepoužívám", "safety")
        lt = now.astimezone(self.tz)
        wanted = (bool(self._value("dhw", now)) and not self.safe(now) and temp is not None and bool(sp)
                  and not DHW_WARM[0] <= lt.hour < DHW_WARM[1]
                  and lt.weekday() not in dhw_obs.legio_weekdays(self.st["dhw"]))
        if q["hold"]:
            low = temp is not None and bool(sp) and temp <= dhw_threshold(sp)
            if not wanted or low or now - datetime.fromisoformat(q["hold"]) >= DHW_HOLD_MAX:
                q["hold"] = None
                q["resume"] = now.isoformat() if low else None
                return True
            return False
        if q["owned"]:
            if sw:
                q["owned"] = False
                return None
            return True
        if wanted and sw and prev and on is False and temp >= sp - 1.5:
            q.update(hold=now.isoformat(), owned=True, n=q["n"] + 1)
            return False
        return None

    # ------------------------------------------------------------ požadované hodnoty
    def _cap_wanted(self, now: datetime, out24: float | None, ignore_safe: bool = False) -> bool:
        if not self._value("cap", now):
            return False
        if not ignore_safe and self.safe(now):
            return False
        if self.st["cap_block_date"] == self.ldate(now):
            return False
        return out24 is not None and out24 >= self.cap_min_out()

    def _hyst_wanted(self, now: datetime) -> int:
        v = self._value("hyst", now)
        if not v:
            return 0
        if self.safe(now) or self.write_limited(now):
            return 0
        return v

    def base_korekce(self, out24: float | None) -> int:
        orig = int(round((self.st["originals"] or {}).get("korekce") or 0))
        if not self.st["curve"]:                 # křivka se ještě neladila
            return orig
        b = self.st["curve"].get(band_of(out24))
        return b["base"] if b else orig

    def _desired(self, now: datetime, tr: Tracker, vals: dict, out24: float | None) -> dict:
        cap = self._cap_wanted(now, out24)
        h = self._hyst_wanted(now)
        base = max(self.c(CONF_KOR_MIN), min(self.c(CONF_KOR_MAX), self.base_korekce(out24)))
        p = vals.get("power")
        heating = p is not None and p > ON_PCT and not vals.get("dhw")
        kor = base + (h if heating else -h) if h else base
        d: dict[str, Any] = {"korekce": max(-10, min(10, kor)), "night": cap}
        if self.st["cfit"]["pts"]:
            d.update(zip(("w_hi", "w_lo", "o_lo", "o_hi"), (float(x) for x in self.st["cfit"]["pts"])))
        if self.st["summer"]["value"] is not None:
            d["summer_temp"] = float(self.st["summer"]["value"])
        measuring = self.st["resp"]["status"] == "running"
        heat = self._resp_step(now, vals) if measuring else self._pump_step(now, vals)
        sw = self._dhw_step(now, vals)
        if sw is not None:
            d["dhw_on"] = sw
        if heat is not None:
            d["heat"] = heat
        if self.blocking(now):
            d["korekce"] = BLOCK_KOR
        times = self._night_times(now, cap, vals)
        if times:
            d["night_from"], d["night_to"] = times
        # výchozí stav se měří bez zásahů: nic se nevnucuje a ruční změna platí jako nové původní nastavení
        if self.st["phase"] == "baseline" and not self.st["curve"] and not any(v["value"] for v in self.st["levers"].values()):
            for k in ("korekce", "night", "night_from", "night_to"):
                d.pop(k, None)
                if vals.get(k) is not None:
                    self.st["originals"][k] = vals[k]
            if not self.st["cfit"]["pts"]:
                self.st["originals"].update({k: vals[k] for k in ("w_hi", "w_lo", "o_lo", "o_hi") if vals.get(k) is not None})
            if self.st["summer"]["value"] is None and vals.get("summer_temp") is not None:
                self.st["originals"]["summer_temp"] = vals["summer_temp"]
        # profil pro srovnání testu
        e = self.st["exp"]
        if measuring and not self.safe(now):
            tr.profile = "resp"
        elif e and not self.safe(now):
            arm = self.exp_arm(now) if e["lever"] != "dhw" else self.st["dhwc"]["arm"] or self.exp_arm(now)
            midnight = now.astimezone(self.tz).replace(hour=0, minute=0, second=0, microsecond=0)
            settle = now - max(midnight, datetime.fromisoformat(e["start"])) < timedelta(hours=self._settle_h())
            applicable = e["lever"] != "cap" or (out24 is not None and out24 >= self.cap_min_out()
                                                and self.st["cap_block_date"] != self.ldate(now))
            if e["lever"] == "dhw":                          # první den bloku doznívá předchozí stav
                settle = self._exp_day(now) % DHW_BLOCK == 0
            tr.profile = "settle" if settle else (f"{e['lever']}_{arm}" if applicable else "x")
        else:
            tr.profile = "safe" if self.safe(now) else self.st["phase"]
        return d

    def _settle_h(self) -> float:
        """Kolik hodin po přepnutí se nehodnotí: podle změřené odezvy domu, 3 až 8 h."""
        r1 = dyn_obs.stats(self.st["dyn"])["r1"]
        return max(SETTLE_H, min(8.0, r1 / 60)) if r1 else SETTLE_H

    # ------------------------------------------------------------ co se právě děje (pro panel)
    def progress(self, now: datetime, tr: Tracker) -> dict:
        ph, e = self.st["phase"], self.st["exp"]
        need = self.c(CONF_EXP_HOURS)
        out: dict[str, Any] = {"stage": "best" if self.st["best"] and ph == "curve" else "exp" if e else
                               "resp" if self.st["resp"]["status"] == "running" else ph, "lines": [], "frac": None}
        add = out["lines"].append
        if not self.st["enabled"]:
            return {**out, "stage": "off", "lines": ["Optimalizace je vypnutá. Nic neměří, nevyhodnocuje a nemění."]}
        if ph == "baseline":
            n, days = self._baseline_days(now, tr), self.c(CONF_BASELINE_DAYS)
            out["frac"] = min(1.0, n / days)
            out["days"] = [min(n, int(days)), int(days)]
            add(f"Měří, jak TČ běží bez zásahů: {n} z {days:.0f} celých dní. S tímto stavem se pak porovnává každá změna.")
            add("Potom navrhne změřit odezvu domu a začne zkoušet úpravy jednu po druhé.")
        elif e:
            hrs = [self._exp_arm(now, tr, a)["hours"] for a in ("test", "ctrl")]
            out["frac"] = min(1.0, min(hrs) / need)
            add(f"Zkouší změnu: {lever_label(e['lever'], e.get('value', 1))}. Dnes je den "
                f"{'se změnou' if self.exp_arm(now) == 'test' else 'bez změny'}.")
            add(f"Naměřeno {hrs[0]:.0f} h se změnou a {hrs[1]:.0f} h bez ní. Potřeba je asi {need:.0f} h od každého; když výsledek není "
                f"jistý, měří se dál, nejdéle {2 * need:.0f} h.")
            if self.mode == MODE_MEASURE:
                add("V režimu Jen měřit zkouška stojí.")
        elif out["stage"] == "resp":
            add("Měří odezvu domu: podlaha se jednou nechá stát, dokud dům neklesne o 0,2 °C, pak se topení zase zapne.")
        elif out["stage"] == "best":
            add("Další úpravy už nic nezlepšily, tohle je nejlepší nalezené nastavení. Topí se podle něj dál, každý den se "
                f"měří a porovnává. Když se něco zhorší, začne hledat znovu, jinak nastavení prověří po {RECHECK.days} dnech.")
            add(self._watch_text())
        elif ph == "curve":
            s = self._step_running("water")
            add(f"Ladí teplotu vody{' – zkouší: ' + s['title'] if s else ''}. Každá změna potřebuje aspoň "
                f"{self.c(CONF_SETTLE_DAYS):.0f} dny, protože podlaha reaguje pomalu.")
        else:
            add("Vybírá další změnu, kterou vyzkouší.")
        if self.mode == MODE_MEASURE and ph != "baseline":
            add("Režim Jen měřit: nové změny se nezkoušejí. Pro hledání zapněte Navrhovat nebo Automaticky.")
        if self.st["pending"]:
            add("Čeká na vaše schválení návrhu.")
        return out

    def _watch_text(self) -> str:
        r = self.st["watch"]["res"]
        if not r or not r["ok"]:
            return "Zhoršení se začne posuzovat, až bude dost srovnatelných topných dní (nejméně 12)."
        if r["worse"]:
            return f"Poslední dny vyšly hůř: {', '.join(r['worse'])}. Čeká se na potvrzení."
        return "Posledních 7 topných dní proti prvním: " + ", ".join(
            f"{n} {score.pct(r[k])}" for k, n in (("e", "spotřeba topení"), ("an", "ohřevy AN")) if r[k] is not None) + ". V pořádku."

    def plan(self, now: datetime, tr: Tracker) -> list[dict]:
        """Postup optimalizace v krocích: state = done / now / wait, text = výsledek nebo co se děje."""
        st, ph, lv = self.st, self.st["phase"], self.st["levers"]
        base, r = ph == "baseline", st["resp"]
        steps = []
        n, days = self._baseline_days(now, tr), int(self.c(CONF_BASELINE_DAYS))
        steps.append(("Změřit, jak topení běží teď", "now" if base else "done", f"{min(n, days)} z {days} dní" if base else "hotovo"))
        rs = r["status"]
        steps.append(("Zjistit, jak rychle dům chladne a ohřívá se",
                      "now" if rs == "running" else "done" if rs in ("done", "skipped") else "wait",
                      {"running": "právě se měří", "done": "hotovo", "skipped": "přeskočeno"}.get(rs, "čeká na zopakování" if r["again"] else "čeká")))

        def group(keys: tuple) -> tuple[str, str]:
            word = {"accepted": "používá se", "rejected": "nepomohlo", "not_needed": "není potřeba", "testing": "zkouší se",
                    "awaiting": "čeká na schválení", "skipped": "zamítnuto", "broken": "nefunguje", "waiting": "čeká na oteplení"}
            shown = [k for k in keys if not (k == "pump" and lv["block"]["value"])]
            text = " · ".join(f"{LEVER_SHORT[k]}: {word.get(lv[k]['status'], 'čeká')}" for k in shown)
            if any(lv[k]["status"] in ("testing", "awaiting") for k in shown):
                return "now", text
            # po prvním kole nebo při ladění křivky už je tahle část vyzkoušená
            over = ph == "curve" or all(lv[k]["status"] not in ("untested", "waiting") for k in shown)
            return ("done" if over and not base else "wait"), text
        steps.append(("Snížit počet startů TČ", *group(("cap", "hyst", "block", "pump"))))
        steps.append(("Snížit počet ohřevů TUV", *group(("dhw",))))
        found = [b for b in st["curve"].values() if b["state"] == "found"]
        steps.append(("Najít nejnižší teplotu vody (ekvitermní křivka)",
                      "done" if st["best"] else "now" if ph == "curve" else "wait",
                      f"naladěno {len(found)} z {len(st['curve'])} pásem venkovní teploty" if st["curve"] else "čeká"))
        steps.append(("Topit podle nejlepšího nastavení a hlídat, jestli se nezhoršuje", "now" if st["best"] else "wait",
                      self._watch_text() if st["best"]
                      else f"kolo {st['round']['n']}: kroky se opakují, dokud se něco zlepšuje"))
        p = st["pending"]
        if p:                                            # krok, který čeká na schválení
            lever = p["data"].get("lever")
            i = 1 if p["kind"] == "resp" else 3 if lever == "dhw" else 2 if lever else 4
            steps[i] = (steps[i][0], "now", "čeká na vaše schválení")
        return [{"name": a, "state": b, "text": c} for a, b, c in steps]

    # ------------------------------------------------------------ popis stavu
    def _status(self, now: datetime) -> str:
        if self.st["restore"]:
            return "Obnovuje původní nastavení"
        ph = self.st["phase"]
        if self.mode == MODE_MEASURE:
            pre = "Jen měří"
        elif self.safe(now):
            return "Pojistka: dočasně bez zkoušek"
        else:
            pre = ""
        if ph == "baseline":
            txt = "Měří výchozí stav"
        elif ph.startswith("exp_") and self.st["exp"]:
            arm = self.exp_arm(now)
            e = self.st["exp"]
            txt = f"Zkouší: {lever_label(e['lever'], e.get('value', 1))} – dnes {'se změnou' if arm == 'test' else 'bez změny'}"
        elif self.st["resp"]["status"] == "running":
            txt = {"off": "Měří odezvu domu (podlaha stojí)", "on": "Měří odezvu domu (ohřívá se zpět)"}.get(
                self.st["resp"]["stage"], "Měří odezvu domu (čeká, až se podlaha zastaví)")
        elif ph == "levers":
            txt = "Připravuje další test"
        else:
            txt = "Topí podle nejlepšího nastavení a hlídá, jestli se nezhoršuje" if self.st["best"] else "Ladí teplotu vody"
        if self.blocking(now):
            txt += " · dům je vyhřátý, podlaha i ohřev AN teď stojí"
        if self.st["pending"]:
            txt += " · čeká na schválení"
        return f"{pre}: {txt.lower()}" if pre else txt
