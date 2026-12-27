<p align="center">
  Do you like my work? I'll be glad for any support. ❤️<br>
  <a href="https://github.com/sponsors/k4b-labs"><img src="https://img.shields.io/badge/Sponsor_on-GitHub_Sponsors-ea4aaa?style=for-the-badge&logo=githubsponsors&logoColor=white" alt="Sponsor on GitHub Sponsors"></a>
</p>

# Heat Pump Optimization (TČ Optimalizace)

*[Česky ↓](#cesky)*

A Home Assistant integration that watches a heat pump, tries out changes to its settings one at a time
and keeps only those that measurably helped. The goal is fewer starts, lower consumption and the same temperature in the house.

It was built for a Mitsubishi PUHZ-SW100YHA heat pump with a Tecomat controller (Exinen Smart House TZB), a 200 l buffer tank
and underfloor heating without a mixing valve. It reads and writes through the [Teco WEB](https://github.com/k4b-labs/teco_web) integration.
The panel itself is in Czech.

**Contents:** [Requirements](#requirements) · [Installation](#installation) · [First days](#first-days) · [Modes](#modes) ·
[What it tries](#what-it-tries) · [How changes are evaluated](#how-changes-are-evaluated) · [Safeguards](#safeguards) ·
[Panel](#panel) · [Dashboard card](#dashboard-card) · [Backups](#main-switch-and-backups) · [Settings](#settings) ·
[Entities](#entities) · [Consumption](#power-consumption) · [Troubleshooting](#troubleshooting) · [Removal](#removal)

## Requirements

- Home Assistant 2026.11 or newer.
- The heat pump available as entities. With Teco WEB and the prefix `tc_` they are prefilled; otherwise pick them in the setup form.

**Required entities**

| What | Default entity | Use |
|---|---|---|
| Compressor output (%) | `sensor.tc_vykon` | read |
| Underfloor pump running | `binary_sensor.tc_topeni_okruh_1_aktivni` | read |
| DHW heating running | `binary_sensor.tc_tuv_ohrev` | read |
| Buffer tank temperature | `sensor.tc_akumulacni_nadrz_teplota` | read |
| House temperature | `sensor.tc_dum_teplota` | read |
| Outdoor temperature | `sensor.tc_venkovni_teplota` | read |
| Requested house temperature | `number.tc_topeni_uspora_teplota` | read |
| Weather-compensation offset | `number.tc_ekv_korekce` | **controlled** |
| Night mode switch | `switch.tc_nocni_rezim` | **controlled** |

**Optional entities** – without them the related function is simply not used

| What | Default entity | Needed for |
|---|---|---|
| Night mode from / to / active | `select.tc_nocni_rezim_od`, `select.tc_nocni_rezim_do`, `binary_sensor.tc_nocni_rezim_aktivni` | power limiting |
| Four curve points | `number.tc_ekv_voda_horni`, `number.tc_ekv_voda_spodni`, `number.tc_ekv_venkovni_spodni`, `number.tc_ekv_venkovni_horni` | rewriting the curve |
| Calculated water temperature | `sensor.tc_ekv_voda_vypocet` | checking the curve |
| Heating switch | `switch.tc_topeni` | heating in blocks, floor pump pauses, house response |
| DHW temperature, requested temperature, switch | `sensor.tc_tuv_teplota`, `number.tc_tuv_pozadovana_teplota`, `switch.tc_tuv_zapnuto` | less frequent DHW heating |
| Electric boiler, stages 1 and 2 | `binary_sensor.tc_bivalent_stupen_1`, `binary_sensor.tc_bivalent_stupen_2` | safeguards, consumption |
| Summer mode active, its temperature | `binary_sensor.tc_letni_rezim`, `number.tc_letni_rezim_teplota` | summer mode threshold |
| DHW circulation (PLC, smart plug) | `binary_sensor.tc_cirkulace_bezi`, `switch.cirkulace_tuv_zasuvka` | circulation statistics (read only) |
| Buffer tank heating running | `binary_sensor.tc_stav_zobrazeni_an` | more accurate count; otherwise it is calculated |
| PLC clock, 24 h outdoor average | `sensor.tc_cas_plc`, `sensor.tc_venkovni_prumer_24h` | checks |
| Actual power input (W or kW) | – | measured instead of estimated consumption |

## Installation

### HACS

1. HACS → **⋮ → Custom repositories** → `https://github.com/k4b-labs/tc_optimalizace`, type **Integration**.
2. Find **TČ Optimalizace**, download it and restart Home Assistant.
3. **Settings → Devices & services → Add integration → TČ Optimalizace**. Check the entities and leave the mode on **Measure only**.

### Manually

Copy `custom_components/tc_optimalizace` to `config/custom_components/`, restart and add the integration as above.

### Moving from a manual copy to HACS

**Do not remove the integration.** Removing it deletes the measured data. Make a Home Assistant backup, download the integration in HACS
(it replaces the old folder) and restart. Data and settings are stored outside that folder, so the existing entry carries on.

### Updates

HACS offers new releases. After updating, restart Home Assistant and reload the page or reopen the app.

## First days

1. **Before anything changes**, all settings found in the PLC are backed up automatically.
2. **Baseline, 4 full days by default.** The integration only measures. Every later change is compared with this.
3. **Switch to Suggest or Automatic** when you want it to start looking for a better setting. In Measure only it never starts a test.
4. **House response.** Once, the floor is left standing until the house drops by 0.2 °C (10 h at most). This shows how long your house
   takes to cool down and warm up, and waiting times adapt to it. Avoid airing the house during it. If you did, see [Airing](#airing-the-house).
5. **Tests**, one at a time. Each takes several days, so finding the best setting takes weeks, not hours.

## Airing the house

A house normally cools by 0.1 °C over hours, so the integration recognizes airing by a sudden drop: 0.3 °C within 40 minutes, or
0.2 °C within 20 minutes during a house response measurement. A house that cools down quickly by itself needs a bigger drop.
If it missed an airing that cooled the house down, tap **Větralo se…** in the panel and pick when it started, up to 24 hours back.

- The next 6 hours are left out of the heating tests and the water temperature tuning.
- A house response measurement from that time is discarded. A running one is interrupted and the heating goes back on.
  It is then suggested again with the reason and waits for your approval (in Automatic it repeats by itself).
- If the house gets too cold during those hours, the safeguard still stops the tests, but it does not raise the water temperature.

An entry can be cancelled. In the **house response** table you can also discard a single measurement (**Vyřadit**), put it back (**Vrátit**)
or measure again (**Změřit odezvu znovu**).

## Modes

| Mode | What it does |
|---|---|
| **Measure only** | Starts no tests and makes no new changes. Recommended at the start. Switching back to it restores the original settings. |
| **Suggest** | Every test and lasting change waits for your approval in the panel, in a notification or by a button entity. |
| **Automatic** | Does everything on its own. |

Safeguards act without approval in both Suggest and Automatic.

## What it tries

| Change | How it works | What it should bring |
|---|---|---|
| **Power limiting** | Uses the heat pump's night mode (max 50 %) above a certain outdoor temperature. | Longer runs, fewer starts, better COP. |
| **Wider tank hysteresis** | Raises the offset while the heat pump is heating and lowers it while idle, ±1 to ±4 °C. | Fewer tank heatings. |
| **Heating in blocks** | When the house is warm enough, the floor stops and the offset drops so that the tank is not reheated. Heating resumes early enough for the house to stay warm. | Fewer tank heatings and starts. |
| **Less frequent DHW heating** | After heating it turns the DHW switch off and back on when the water is about 5.5 °C below the requested temperature. | Fewer DHW heatings. |
| **Longer floor pump pauses** | When the pump stops and the house is warm enough, it turns the Heating switch off until the house drops by 0.1 °C. | Fewer pump starts. |
| **Lower water temperature** | Lowers the water by 1 °C at a time, separately for each outdoor temperature band. | Better COP. |
| **Summer mode threshold** | Estimates above which outdoor temperature the house needs no heating. | No needless heating in spring and autumn. |

<details>
<summary><b>Details of each change</b></summary>

**Power limiting.** The integration finds out by itself how night mode behaves. First it sets the times 00:00–23:30 and waits to see whether
the mode starts. If not, it tries to trigger it by moving the FROM time to the nearest half hour. If that fails too, power limiting is not used.
It also observes how the mode ends, at what percentage the compressor really runs, and whether the calculated water temperature changes.
The outdoor threshold (−2 °C by default) moves when the limited power is not enough.

**Hysteresis.** Starts at ±2 °C. If it helps, it tries wider steps; if not, a narrower one.

**Heating in blocks.** When the floor pump stops and the house is at the requested temperature, the integration turns the Heating switch off and sets
the offset to −10 °C (or the lowest value the PLC allows). The length comes from the measured house response: the time in which the house drops by 0.1 °C,
minus the time before it starts warming up again. That is 1 to 4 hours, or 2 to 8 hours in the longer step. If the house drops by 0.1 °C sooner, heating
resumes right away, with the water temperature from the tuned curve. If the house keeps cooling after a block more than it should, the next blocks get shorter. Blocks need a measured house response and are not used below −8 °C, in summer mode
or while a safeguard is active. With blocks in use, floor pump pauses are not tried.

**DHW.** **The requested DHW temperature never changes.** Heating is not postponed between 12:00 and 15:00, the warmest part of the day, nor on
the weekday when the integration has seen the legionella protection run. The test starts only once that day is known from the data, or after
10 days of measuring. Separately, the panel shows how often and when the water is heated, what circulation costs and what heating at a
warmer time of day would save.

**Floor pump pauses.** A pause lasts 60 minutes at most; the longer step follows the measured response of the house. If the pump does not start
again after a pause, pauses are no longer used. A Heating switch that you turned off yourself is left alone.

**Water temperature.** In each band (below −8, −8 to −3, −3 to 2, 2 to 7, above 7 °C) the water goes down by 1 °C every 3 days at the earliest, as long
as the house holds its temperature. When it stops, 1 °C is returned and the value is remembered. Once two bands are known, a line is fitted
through them and all four curve points are rewritten. Before that the integration verifies that the PLC really calculates the water as a straight
line between the points. The slope changes by at most 0.1 and each point by at most 2 °C per adjustment, and only when the known bands are at least 8 °C apart.

**Summer mode.** The threshold goes down by at most 2 °C at a time, never below 12 °C or above the original value. If the house cools down
in summer mode, the threshold goes back up.

</details>

Tests run in rounds, five at most, because the changes influence each other. A round with no improvement means the best setting was found.


**After the best setting is found, the integration keeps running the heating by it** (blocks, hysteresis, curve and so on) and keeps measuring.
Every day it compares the last 7 heating days with the first days on that setting, at a similar outdoor temperature. If heating consumption
rises by 8 %, tank heatings by 30 %, DHW heatings by 40 % or the house is 0.25 °C colder, beyond random differences and on two days in a row, it starts
searching again. The current setting stays in use meanwhile. It is also checked again after 45 days. The comparison needs at least 12 heating days.

## How changes are evaluated

- **One thing at a time.** Days with the change alternate with days without it. For DHW they alternate in three-day blocks and the first day is not counted.
- **Same weather.** Consumption is converted to heating degree days, starts by how their number changes with the outdoor temperature in
  your house (degree days until enough days are measured). Starts that heat DHW do not depend on the weather. For heating changes the same amount of delivered heat is
  compared, because the floor lends heat from one day to the next.
- **Fair days.** Incomplete days, and idle hours at the start of a day while the house is still warm from the day before, are left out of heating tests.
- **Limited power.** The HP then reports about half the power, but the tank heats almost as fast. Without an electricity meter the heat in
  tests is therefore checked by how fast the tank warms up, so no false saving appears and a real lack of heat is noticed.
- **Only relevant values count.** A DHW test, for example, is not judged by tank heatings.

> **Score** = consumption saved + 1/5 of the drop in tank heatings (or in HP starts for heating, whichever is worse) + 1/10 of the drop in DHW heatings + 1/20 of the drop in floor pump starts
>
> Example: consumption −2 % and tank heatings −30 % give 2 + 6 = **8 %**.

A change is kept only when all of this holds:

- the score is at least 3 % and exceeds random day-to-day differences,
- consumption does not rise by more than 3 %,
- the house is at most 0.1 °C colder on average and the time below the requested temperature grows by at most 3 %,
- the electric boiler does not run more and the heat pump still delivers enough heat.

When the result is unclear, measuring continues up to twice the usual time. If the house fails to hold its temperature twice within
a week with a kept change, the change is reverted.

## Safeguards

| Situation | Reaction |
|---|---|
| House 0.5 °C below the requested temperature for 30 minutes | 6 h without tests and the water in that band +1 °C |
| Electric boiler starts while power is limited | limiting off for that day, outdoor threshold 2 °C higher |
| Tank does not heat up within 2 h with limited power | limiting off for that day |
| Night mode does not activate | power limiting is no longer used |
| Floor pump or DHW heating does not start after a pause | that change is no longer used |
| More than 120 writes to the PLC in a day | hysteresis is not switched until midnight |
| Integration stopped, turned off or removed | heating and DHW switched off temporarily are turned back on, the offset lowered during a block is restored |

The integration does not control the main heat pump switch or emergency operation.

## Panel

The **TČ Optimalizace** panel is in the sidebar:

- **Status** – what is happening now and why, suggestions waiting for approval, modes and the main switch.
  **PLC writes today** expands into a list: what was written, from which value to which, why, and whether it succeeded.
  It also lists your own changes of the heat pump settings (made on the heat pump, in Home Assistant or by an automation).
- **Optimization steps** – six steps with their state: what is done, what is happening now, what is waiting. Below them the changes already in use.
- **What was found out about the house** – estimated heat loss, how fast the house cools down and warms up, why the heat pump starts often.
- **Today and the last 24 hours** – DHW, tank heating, tank temperature, consumption, house.
- **Charts** – by day, the last 48 hours, the last 24 hours of heating, DHW by hour.
- **What is being tried, curve, summer mode** – the state of each change and the learned values.
- **Comparison and history** – the baseline against the last three changes, and every change made so far.
- **Before and after** – the baseline against the optimized operation, with charts, uncertainty and export to PDF or CSV (see below).
- **House response, night mode, backups, log** – what the integration found out and did.

Hourly charts, tests, curve, history, backups and the log are under **Podrobnosti** (Details), which is open by default.

Hover over or click a legend item, a value or a table row to highlight it in the chart; click again or anywhere else to cancel. Tap or hover over a chart to see the numbers.

## Before and after

The **Před a po optimalizaci** section compares whole days of the baseline with the days since the best settings were found
(while the search is running, with the last 14 days, marked as a preliminary result).

- Only days with a similar outdoor temperature are compared; heating, starts and consumption are converted to the same weather.
- Each change has a 95% confidence interval. A difference smaller than that is shown in grey, because it may be a coincidence.
- **Stáhnout PDF** creates a three-page A4 report with charts and statistics, **Stáhnout data (CSV)** the daily values for Excel.
  Neither contains names, addresses or entity names.
- Without a power meter, consumption and COP are estimates and the report says so.

For a comparison you want to show to others, set at least 14 days of baseline measurement before the search starts and connect a power meter.
The whole search takes weeks to months.

## Dashboard card

The same content is available as the card `custom:tc-optimalizace-card`, with no need to add a resource. To have it as a tab next to your existing ones:

1. Edit the dashboard and add a new view with **+**.
2. Choose the view type **Panel (single card)**.
3. **Add card** → search for **TČ Optimalizace**.

The view can be edited or moved to another dashboard like any other. YAML: `type: custom:tc-optimalizace-card`.

## Main switch and backups

The large button in the panel (also `switch.tc_optimalizace_zapnuto`) turns everything off in any mode: measuring, evaluating and changing.
Temporary interventions are reverted, accepted settings stay in the heat pump.

Click a backup's date to compare it with the current values. A restore writes everything in the backup including the requested DHW temperature,
except the main heat pump switch and emergency operation, and switches to Measure only. The current settings are backed up first.

## Settings

**Settings → Devices & services → TČ Optimalizace → Configure**

| Setting | Default | Range |
|---|---|---|
| Days of baseline measuring | 4 | 2–21 |
| Hours in each arm of a test | 60 | 24–240 |
| Limit power only above this average outdoor temperature | −2 °C | −15 to 15 |
| Tank hysteresis widening (± offset) | 2 °C | 1–4 |
| Lowest / highest offset | −8 / 6 °C | −10 to 0 / 0 to 10 |
| Lowest water temperature | 24 °C | 20–35 |
| Safeguard: drop of house temperature | 0.5 °C | 0.3–2.0 |
| Days between curve changes | 3 | 2–10 |
| PLC writes per day | 120 | 20–400 |
| Electric boiler input | 3 kW | 0–12 |
| Remind me about supporting the project | on | once a month |

The entities can be changed in the same place.

## Entities

Entity IDs are fixed regardless of the language.

| Entity | Meaning |
|---|---|
| `switch.tc_optimalizace_zapnuto` | main switch |
| `select.tc_optimalizace_rezim` | mode: `measure`, `suggest`, `auto` |
| `button.tc_optimalizace_schvalit`, `_zamitnout` | approve, reject a suggestion |
| `button.tc_optimalizace_obnovit_puvodni` | restore the original settings |
| `sensor.tc_optimalizace_stav`, `_navrh`, `_posledni_akce` | status, suggestion, last action |
| `sensor.tc_optimalizace_starty_dnes_topeni`, `_starty_dnes_tuv`, `_starty_24h` | starts today for heating and DHW, all in 24 h |
| `sensor.tc_optimalizace_an_ohrevy_dnes`, `_an_doba_dnes`, `_an_delka_24h`, `_an_pauza_24h` | tank heating: number, time, length, pause |
| `sensor.tc_optimalizace_beh_prumer_24h`, `_cerpadlo_podlahy_24h` | average run, floor pump runtime |
| `sensor.tc_optimalizace_spotreba_dnes`, `_spotreba_celkem`, `_teplo_celkem` | electricity today and in total, heat in total |
| `sensor.tc_optimalizace_spotreba_na_denostupen_7d`, `_cop_7d` | consumption per degree day, COP (7 days) |
| `sensor.tc_optimalizace_korekce_ucena` | learned offset for the current band |

Example: send a suggestion to your phone.

```yaml
triggers:
  - trigger: state
    entity_id: sensor.tc_optimalizace_navrh
conditions:
  - condition: template
    value_template: "{{ trigger.to_state.state not in ['Žádný', 'unknown', 'unavailable'] }}"
actions:
  - action: notify.notify
    data:
      title: Heat pump
      message: "{{ trigger.to_state.state }}"
```

## Power consumption

Without a power meter, consumption is an estimate based on compressor output and the datasheet (A7/W35 11.2 kW COP 4.45; A2/W35 8.0 kW
COP 3.62; A−7/W35 8.5 kW COP 2.89; max. input 5.08 kW), accurate to about ±20–30 %. That is enough for comparing before and after a change,
because the error is similar in both periods. For a different heat pump, choose a real power meter in the settings.

## Troubleshooting

| Problem | What to do |
|---|---|
| The card is not in the list | Reload the page or reopen the app after the update and restart. |
| The panel looks the same after an update | Restart Home Assistant, then clear the app's frontend cache. |
| “Entity does not exist” in setup | Check that the Teco WEB entities are available and pick them by hand. |
| Nothing is being tried | Check the mode, the main switch and whether a suggestion is waiting. The first 4 days are only measured. |
| DHW postponing does not start | It waits until the legionella protection day is clear, 10 days at most. |
| A setting changes back by itself | In Suggest and Automatic the integration keeps its own values of the controlled entities. Turn it off or switch to Measure only. |

Report bugs in [Issues](https://github.com/k4b-labs/tc_optimalizace/issues). Include the version and the Home Assistant log, without passwords and addresses.

## Removal

Removing the integration **restores the original heat pump settings** and deletes the entities, the panel and all measured data.
To only restore the settings and keep the data, use the button **Restore original heat pump settings**.

All data stays in your Home Assistant; the integration sends nothing out.

## Development

- `python tests/test_simulace.py` – a simulation of the house, tank and heat pump that goes through the whole procedure (takes several minutes).
- `python tests/ha_smoke.py` – loads the integration in a real Home Assistant with fake entities.
- `python tests/panel_demo.py` – creates `tests/panel_demo/index.html` with the panel over simulated data; open it through a simple web server
  (`?card` shows the card, `?dark` the dark theme).

All of them need an environment with the `homeassistant` package.

## Support the project

The integration is free. If it saves you time, I'll be glad of support through GitHub Sponsors, one-time or monthly.
Once a month the integration shows a reminder, which you can turn off in the settings.

<p align="center"><a href="https://github.com/sponsors/k4b-labs"><img src="https://img.shields.io/badge/Sponsor_on-GitHub_Sponsors-ea4aaa?style=for-the-badge&logo=githubsponsors&logoColor=white" alt="Sponsor on GitHub Sponsors"></a></p>

---

<a id="cesky"></a>

# TČ Optimalizace

*[English ↑](#readme)*

Integrace do Home Assistantu, která sleduje tepelné čerpadlo, zkouší úpravy nastavení jednu po druhé
a nechá jen ty, které měřitelně pomohly. Cílem je méně startů, nižší spotřeba a pořád stejná teplota v domě.

Vznikla pro TČ Mitsubishi PUHZ-SW100YHA s regulací Tecomat (Exinen Smart House TZB), akumulační nádrží 200 l
a podlahovým topením bez směšovacího ventilu. Čte a zapisuje přes integraci [Teco WEB](https://github.com/k4b-labs/teco_web).

<p align="center">
  Líbí se vám moje práce? Budu rád za jakoukoli podporu. ❤️<br>
  <a href="https://github.com/sponsors/k4b-labs"><img src="https://img.shields.io/badge/Podpořit_na-GitHub_Sponsors-ea4aaa?style=for-the-badge&logo=githubsponsors&logoColor=white" alt="Podpořit na GitHub Sponsors"></a>
</p>

**Obsah:** [Co je potřeba](#co-je-potřeba) · [Instalace](#instalace) · [První dny](#první-dny) · [Režimy](#režimy) ·
[Co zkouší](#co-zkouší) · [Jak se změny vyhodnocují](#jak-se-změny-vyhodnocují) · [Pojistky](#pojistky) ·
[Panel](#panel-v-postranním-menu) · [Karta do dashboardu](#karta-do-dashboardu) · [Zálohy](#hlavní-vypínač-a-zálohy) ·
[Nastavení](#nastavení) · [Entity](#entity) · [Spotřeba](#spotřeba) · [Řešení potíží](#řešení-potíží) · [Odebrání](#odebrání)

Zkratky: **TČ** = tepelné čerpadlo, **TUV** = teplá užitková voda, **AN** = akumulační nádrž, **COP** = kolik tepla TČ vyrobí z 1 kWh elektřiny.

## Co je potřeba

- Home Assistant 2026.11 nebo novější.
- Tepelné čerpadlo dostupné jako entity. S Teco WEB a předponou `tc_` se předvyplní, jinak je vyberete v průvodci.

**Povinné entity**

| Co | Výchozí entita | Použití |
|---|---|---|
| Výkon kompresoru (%) | `sensor.tc_vykon` | čte se |
| Čerpadlo podlahy běží | `binary_sensor.tc_topeni_okruh_1_aktivni` | čte se |
| Ohřev TUV běží | `binary_sensor.tc_tuv_ohrev` | čte se |
| Teplota akumulační nádrže | `sensor.tc_akumulacni_nadrz_teplota` | čte se |
| Teplota v domě | `sensor.tc_dum_teplota` | čte se |
| Venkovní teplota | `sensor.tc_venkovni_teplota` | čte se |
| Požadovaná teplota v domě | `number.tc_topeni_uspora_teplota` | čte se |
| Korekce ekvitermní teploty | `number.tc_ekv_korekce` | **ovládá se** |
| Přepínač nočního režimu | `switch.tc_nocni_rezim` | **ovládá se** |

**Volitelné entity** – bez nich se jen nepoužije příslušná funkce

| Co | Výchozí entita | K čemu |
|---|---|---|
| Noční režim od / do / aktivní | `select.tc_nocni_rezim_od`, `select.tc_nocni_rezim_do`, `binary_sensor.tc_nocni_rezim_aktivni` | omezení výkonu |
| Čtyři body křivky | `number.tc_ekv_voda_horni`, `number.tc_ekv_voda_spodni`, `number.tc_ekv_venkovni_spodni`, `number.tc_ekv_venkovni_horni` | přepsání křivky |
| Vypočtená teplota vody | `sensor.tc_ekv_voda_vypocet` | ověření křivky |
| Vypínač Topení | `switch.tc_topeni` | topení v blocích, pauzy čerpadla podlahy, odezva domu |
| Teplota TUV, požadovaná teplota, vypínač | `sensor.tc_tuv_teplota`, `number.tc_tuv_pozadovana_teplota`, `switch.tc_tuv_zapnuto` | méně časté ohřevy TUV |
| Elektrokotel, 1. a 2. stupeň | `binary_sensor.tc_bivalent_stupen_1`, `binary_sensor.tc_bivalent_stupen_2` | pojistky, spotřeba |
| Letní režim aktivní a jeho teplota | `binary_sensor.tc_letni_rezim`, `number.tc_letni_rezim_teplota` | hranice letního režimu |
| Cirkulace TUV (PLC, zásuvka) | `binary_sensor.tc_cirkulace_bezi`, `switch.cirkulace_tuv_zasuvka` | statistika cirkulace (jen čtení) |
| Ohřev AN běží | `binary_sensor.tc_stav_zobrazeni_an` | přesnější počet, jinak se dopočítá |
| Hodiny PLC, venkovní průměr 24 h | `sensor.tc_cas_plc`, `sensor.tc_venkovni_prumer_24h` | kontrola |
| Skutečný příkon TČ (W nebo kW) | – | měřená spotřeba místo odhadu |

## Instalace

### HACS

1. HACS → **⋮ → Vlastní repozitáře** → `https://github.com/k4b-labs/tc_optimalizace`, typ **Integrace**.
2. Vyhledejte **TČ Optimalizace**, stáhněte ji a restartujte Home Assistant.
3. **Nastavení → Zařízení a služby → Přidat integraci → TČ Optimalizace**. Zkontrolujte entity a nechte režim **Jen měřit**.

### Ručně

Složku `custom_components/tc_optimalizace` nakopírujte do `config/custom_components/`, restartujte a přidejte integraci stejně jako výše.

### Přechod z ruční kopie na HACS

**Integraci neodebírejte**, smazala by se naměřená data. Vytvořte zálohu Home Assistantu, stáhněte integraci v HACS
(starou složku nahradí) a restartujte. Data a nastavení jsou uložená mimo tuto složku, takže původní položka pokračuje dál.

### Aktualizace

Nové verze nabídne HACS. Po aktualizaci restartujte Home Assistant a obnovte stránku nebo znovu otevřete aplikaci.

## První dny

1. **Než se cokoli změní**, všechna nastavení nalezená v PLC se sama zazálohují.
2. **Výchozí stav, standardně 4 celé dny.** Integrace jen měří. S tímto stavem se pak porovnává každá změna.
3. **Přepněte na Navrhovat nebo Automaticky**, až budete chtít hledat lepší nastavení. V režimu Jen měřit žádná zkouška nezačne.
4. **Odezva domu.** Podlaha se jednou nechá stát, dokud dům neklesne o 0,2 °C (nejdéle 10 h). Tím se zjistí, jak rychle váš dům
   chladne a ohřívá se, a podle toho se upraví čekání mezi změnami. Během měření pokud možno nevětrejte. Když se větralo, viz [Větrání](#větrání).
5. **Zkoušky**, vždy jen jedna. Každá trvá několik dní, takže najít nejlepší nastavení trvá týdny, ne hodiny.

## Větrání

Dům normálně klesne o 0,1 °C za hodiny, takže větrání integrace pozná podle náhlého poklesu: o 0,3 °C během 40 minut, při měření
odezvy domu už o 0,2 °C během 20 minut. Dům, který sám chladne rychle, potřebuje větší skok.
Když větrání, které dům ochladilo, nepozná, klepněte v panelu na **Větralo se…** a vyberte, kdy začalo, až 24 hodin zpětně.

- Dalších 6 hodin se nepočítá do zkoušek topení ani do ladění teploty vody.
- Měření odezvy domu z té doby se vyřadí. Rozdělané se přeruší a topení se hned zapne.
  Pak se navrhne znovu i s důvodem a čeká na schválení (v režimu Automaticky se zopakuje samo).
- Když dům v té době moc vychladne, pojistka zkoušky přeruší, ale teplotu vody kvůli tomu nezvedne.

Zadané větrání jde zrušit. V tabulce **Odezva domu** jde také jednotlivé měření vyřadit, vrátit nebo spustit znovu (**Změřit odezvu znovu**).

## Režimy

| Režim | Co dělá |
|---|---|
| **Jen měřit** | Nezačíná zkoušky a nedělá nové změny. Doporučený začátek. Přepnutí zpět na něj vrátí původní nastavení. |
| **Navrhovat** | Každá zkouška i trvalá změna čeká na schválení v panelu, z oznámení nebo tlačítkem. |
| **Automaticky** | Všechno provádí sama. |

Pojistky zasahují bez schválení v režimech Navrhovat i Automaticky.

## Co zkouší

| Úprava | Jak funguje | Co má přinést |
|---|---|---|
| **Omezení výkonu** | Nad určitou venkovní teplotou použije noční režim TČ (max 50 %). | Delší běhy, méně startů, lepší COP. |
| **Širší hystereze nádrže** | Když TČ topí, korekci zvedne, když stojí, sníží ji. Rozsah ±1 až ±4 °C. | Méně ohřevů AN. |
| **Topení v blocích** | Když má dům požadovanou teplotu, podlaha se zastaví a korekce sníží, aby se AN nenahřívala. Topit se začne s předstihem, aby dům nevychladl. | Méně ohřevů AN a startů TČ. |
| **Méně časté ohřevy TUV** | Po ohřevu vypne vypínač TUV a zapne ho, až voda klesne asi 5,5 °C pod požadovanou teplotu. | Méně ohřevů TUV. |
| **Delší pauzy čerpadla podlahy** | Když se čerpadlo zastaví a v domě je dost teplo, vypne Topení, dokud dům neklesne o 0,1 °C. | Méně startů čerpadla. |
| **Nižší teplota vody** | Snižuje vodu po 1 °C zvlášť pro každé pásmo venkovní teploty. | Lepší COP. |
| **Hranice letního režimu** | Odhadne, nad jakou venkovní teplotou dům topení nepotřebuje. | Žádné zbytečné topení na jaře a na podzim. |

<details>
<summary><b>Podrobnosti k jednotlivým úpravám</b></summary>

**Omezení výkonu.** Jak se noční režim chová, si integrace zjistí sama. Nejdřív nastaví časy 00:00–23:30 a čeká, jestli se režim spustí.
Když ne, zkusí ho spustit posunutím času OD na nejbližší půlhodinu. Když nepomůže ani to, omezení výkonu nepoužívá. Dál sleduje,
čím režim končí, na kolik procent kompresor opravdu jede a jestli se nemění vypočtená teplota vody. Hranice venkovní teploty (na začátku −2 °C)
se posouvá, když omezený výkon nestačí.

**Hystereze.** Začíná na ±2 °C. Když pomůže, zkusí širší stupně, když ne, užší.

**Topení v blocích.** Když se čerpadlo podlahy zastaví a dům má požadovanou teplotu, integrace vypne Topení a nastaví korekci na −10 °C (nebo na nejnižší
hodnotu, kterou PLC dovolí). Délka stání vychází ze změřené odezvy domu: za jak dlouho dům klesne o 0,1 °C, minus doba, než se po zapnutí začne ohřívat.
Jsou to 1 až 4 hodiny, u delšího stupně 2 až 8 hodin. Když dům klesne o 0,1 °C dřív, topí se hned, a to s teplotou vody podle naladěné křivky.
Když dům po bloku klesne víc, než má, další bloky se zkrátí.
Bloky potřebují změřenou odezvu domu a nepoužívají se pod −8 °C, v letním režimu ani při zásahu pojistky. Když se používají bloky, pauzy čerpadla podlahy se už nezkouší.

**TUV.** **Požadovaná teplota TUV se při zkouškách nikdy nemění.** Ohřev se neodkládá mezi 12. a 15. hodinou, v nejteplejší části dne, ani v den v týdnu,
kdy integrace viděla běžet ochranu proti legionele. Zkouška začne, až je tento den z dat jasný, nejpozději po 10 dnech měření.
Panel navíc ukazuje, jak často a kdy se voda ohřívá, kolik stojí cirkulace a co by ušetřil ohřev v teplejší části dne.

**Pauzy čerpadla podlahy.** Pauza trvá nejvýš 60 minut, delší stupeň se řídí změřenou odezvou domu. Když čerpadlo po pauze nenaběhne,
pauzy se přestanou používat. Vypínačem Topení, který jste vypnuli sami, integrace nehýbe.

**Teplota vody.** V každém pásmu (pod −8, −8 až −3, −3 až 2, 2 až 7, nad 7 °C) se voda snižuje o 1 °C, nejdřív jednou za 3 dny, dokud dům drží teplotu.
Když přestane, 1 °C se vrátí a hodnota se zapamatuje. Jakmile jsou známá dvě pásma, proloží se jimi přímka a přepíšou se všechny čtyři body křivky.
Předtím si integrace ověří, že PLC počítá vodu opravdu jako přímku mezi body. Sklon se mění nejvýš o 0,1 a bod o 2 °C za jednu úpravu,
a jen když jsou známá pásma aspoň 8 °C od sebe.

**Letní režim.** Hranice se snižuje nejvýš o 2 °C najednou, nikdy pod 12 °C ani nad původní hodnotu. Když dům v letním režimu chladne, hranice se zase zvedne.

</details>

Zkouší se v kolech, nejvýš v pěti, protože se úpravy navzájem ovlivňují. Kolo bez zlepšení znamená nejlepší nalezené nastavení.

**Po nalezení nejlepšího nastavení integrace topí podle něj dál** (bloky, hystereze, křivka a další) a pořád měří. Každý den porovná posledních
7 topných dní s prvními dny s tímto nastavením při podobné venkovní teplotě. Když spotřeba topení stoupne o 8 %, ohřevy AN o 30 %, ohřevy TUV o 40 %
nebo je v domě o 0,25 °C chladněji, víc než o náhodné rozdíly a dva dny po sobě, začne hledat znovu. Do té doby platí dosavadní nastavení.
Znovu ho prověří také po 45 dnech. Pro porovnání je potřeba aspoň 12 topných dní.

## Jak se změny vyhodnocují

- **Vždy jen jedna věc.** Dny se změnou se střídají se dny bez ní. U TUV se střídají po třech dnech a první den se nepočítá.
- **Stejné počasí.** Spotřeba se přepočítá na denostupně, starty podle toho, jak se jejich počet ve vašem domě mění s venkovní teplotou
  (než se naměří dost dní, také na denostupně). Starty s ohřevem TUV na počasí nezávisí. U úprav topení se porovnává stejné množství dodaného tepla,
  protože podlaha si teplo mezi dny půjčuje.
- **Srovnatelné dny.** Do zkoušek topení se nepočítají neúplné dny ani stání na začátku dne, když je dům ještě vyhřátý z předchozího dne.
- **Omezený výkon.** TČ pak hlásí asi poloviční výkon, ale nádrž ohřívá skoro stejně rychle. Bez elektroměru se proto teplo ve zkouškách
  ověřuje podle toho, jak rychle se nádrž ohřívá. Nevychází tak falešná úspora a pozná se, když tepla opravdu chybí.
- **Jen to, co změna může ovlivnit.** Zkouška TUV se třeba nehodnotí podle ohřevů nádrže.

> **Skóre** = úspora spotřeby + pětina úbytku ohřevů AN (nebo startů TČ pro topení, podle toho, co vyjde hůř) + desetina úbytku ohřevů TUV + dvacetina úbytku startů čerpadla podlahy
>
> Příklad: spotřeba −2 % a ohřevy AN −30 % dají 2 + 6 = **8 %**.

Změna zůstane, jen když platí všechno z toho:

- skóre je aspoň 3 % a je větší než náhodné rozdíly mezi dny,
- spotřeba nevzrostla o víc než 3 %,
- v domě je průměrně nejvýš o 0,1 °C chladněji a čas pod požadovanou teplotou narostl nejvýš o 3 %,
- nepřibyl elektrokotel a TČ pořád dodá dost tepla.

Když výsledek není jasný, měří se dál, nejdéle dvojnásobek obvyklé doby. Když dům s přijatou změnou dvakrát za týden nedrží teplotu, změna se vrátí.

## Pojistky

| Situace | Reakce |
|---|---|
| Dům je 30 minut o 0,5 °C pod požadovanou teplotou | 6 h bez zkoušek a voda v daném pásmu +1 °C |
| Při omezeném výkonu sepne elektrokotel | omezení se ten den vypne, hranice venkovní teploty o 2 °C výš |
| Nádrž se s omezeným výkonem do 2 h nenahřeje | omezení se ten den vypne |
| Noční režim se neaktivuje | omezení výkonu se přestane používat |
| Čerpadlo podlahy nebo ohřev TUV po pauze nenaběhne | tato úprava se přestane používat |
| Víc než 120 zápisů do PLC za den | do půlnoci se nepřepíná hystereze |
| Integrace se zastaví, vypne nebo odebere | dočasně vypnuté topení a ohřev TUV se zapnou zpět, korekce snížená v bloku se vrátí |

Hlavní vypínač TČ a nouzový provoz integrace neovládá.

## Panel v postranním menu

- **Stav** – co se právě děje a proč, návrhy ke schválení, režimy a hlavní vypínač.
  **Zápisů do PLC dnes** se rozbalí na seznam: co se zapsalo, z jaké hodnoty na jakou, proč a jestli se to povedlo.
  Jsou tam i vaše vlastní změny nastavení TČ (na TČ, v Home Assistantu nebo z automatizace).
- **Postup optimalizace** – šest kroků a jejich stav: co je hotové, co běží a co čeká. Pod nimi změny, které se už používají.
- **Co se zjistilo o domě a topení** – odhad tepelných ztrát, jak rychle dům chladne a ohřívá se, proč TČ často startuje.
- **Dnes a posledních 24 h** – TUV, ohřev AN, teplota nádrže, spotřeba, dům.
- **Grafy** – vývoj po dnech, posledních 48 hodin, ohřevy za 24 hodin, TUV podle hodiny.
- **Co se zkouší, křivka, letní režim** – stav jednotlivých úprav a naučené hodnoty.
- **Porovnání a historie změn** – výchozí stav vedle posledních tří změn a všechny dosavadní změny.
- **Odezva domu, noční režim, zálohy, záznam** – co integrace zjistila a udělala.

Hodinové grafy, zkoušky, křivka, historie, zálohy a záznam jsou v části **Podrobnosti**, která je po otevření rozbalená.

Najetí myší nebo kliknutí na popisek, hodnotu nebo řádek tabulky ji zvýrazní v grafu, dalším kliknutím nebo kliknutím kamkoli vedle se zvýraznění zruší. Klepnutí na graf nebo najetí myší ukáže čísla.

## Před a po

Část **Před a po optimalizaci** porovnává celé dny výchozího stavu se dny od nalezení nejlepšího nastavení
(dokud hledání běží, s posledními 14 dny, a výsledek je označený jako průběžný).

- Porovnávají se jen dny s podobnou venkovní teplotou. Topení, starty a spotřeba se přepočítají na stejné počasí.
- U každé změny je 95% interval nejistoty. Menší rozdíl je šedý, protože může být náhoda.
- **Stáhnout PDF** vytvoří třístránkový protokol A4 s grafy a statistikami, **Stáhnout data (CSV)** denní hodnoty pro Excel.
  Nejsou v nich jména, adresa ani názvy entit.
- Bez elektroměru jsou spotřeba a COP odhad a v protokolu je to napsané.

Pro srovnání, které chcete ukázat ostatním, nastavte před začátkem hledání aspoň 14 dní měření výchozího stavu a připojte elektroměr.
Celé hledání trvá týdny až měsíce.

## Karta do dashboardu

Stejný obsah je i jako karta `custom:tc-optimalizace-card`, zdroj se přidávat nemusí. Jako záložku vedle těch, které už máte, ji přidáte takto:

1. Zapněte úpravy dashboardu a přes **+** přidejte novou záložku.
2. Vyberte typ zobrazení **Panel (jedna karta)**.
3. **Přidat kartu** → vyhledejte **TČ Optimalizace**.

Záložku jde upravovat i přesunout do jiného panelu jako každou jinou. V YAML: `type: custom:tc-optimalizace-card`.

## Hlavní vypínač a zálohy

Velké tlačítko v panelu (i `switch.tc_optimalizace_zapnuto`) vypne všechno v jakémkoli režimu: měření, vyhodnocování i změny.
Dočasné zásahy se vrátí, přijatá nastavení v TČ zůstanou.

Kliknutím na datum zálohy ji porovnáte se současnými hodnotami. Obnovení zapíše vše ze zálohy včetně požadované teploty TUV,
kromě hlavního vypínače TČ a nouzového provozu, a přepne na Jen měřit. Současné nastavení se předtím samo zazálohuje.

## Nastavení

**Nastavení → Zařízení a služby → TČ Optimalizace → Nastavit**

| Nastavení | Výchozí | Rozsah |
|---|---|---|
| Dní měření výchozího stavu | 4 | 2–21 |
| Hodin v každé větvi testu | 60 | 24–240 |
| Omezení výkonu jen nad průměrnou venkovní teplotou | −2 °C | −15 až 15 |
| Rozšíření hystereze nádrže (± korekce) | 2 °C | 1–4 |
| Nejnižší / nejvyšší korekce | −8 / 6 °C | −10 až 0 / 0 až 10 |
| Nejnižší teplota vody | 24 °C | 20–35 |
| Pojistka: pokles teploty v domě | 0,5 °C | 0,3–2,0 |
| Dní mezi změnami křivky | 3 | 2–10 |
| Nejvýše zápisů do PLC za den | 120 | 20–400 |
| Příkon bivalentního zdroje (elektrokotle) | 3 kW | 0–12 |
| Připomínat podporu projektu | zapnuto | jednou za měsíc |

Na stejném místě jde změnit i vybrané entity.

## Entity

Názvy entit jsou pevné a nezávisí na jazyce.

| Entita | Význam |
|---|---|
| `switch.tc_optimalizace_zapnuto` | hlavní vypínač |
| `select.tc_optimalizace_rezim` | režim: `measure`, `suggest`, `auto` |
| `button.tc_optimalizace_schvalit`, `_zamitnout` | schválit, zamítnout návrh |
| `button.tc_optimalizace_obnovit_puvodni` | obnovit původní nastavení |
| `sensor.tc_optimalizace_stav`, `_navrh`, `_posledni_akce` | stav, návrh, poslední akce |
| `sensor.tc_optimalizace_starty_dnes_topeni`, `_starty_dnes_tuv`, `_starty_24h` | starty dnes pro topení a TUV, všechny za 24 h |
| `sensor.tc_optimalizace_an_ohrevy_dnes`, `_an_doba_dnes`, `_an_delka_24h`, `_an_pauza_24h` | ohřev AN: počet, doba, délka, pauza |
| `sensor.tc_optimalizace_beh_prumer_24h`, `_cerpadlo_podlahy_24h` | průměrný běh TČ, běh čerpadla podlahy |
| `sensor.tc_optimalizace_spotreba_dnes`, `_spotreba_celkem`, `_teplo_celkem` | elektřina dnes a celkem, teplo celkem |
| `sensor.tc_optimalizace_spotreba_na_denostupen_7d`, `_cop_7d` | spotřeba na denostupeň, COP (7 dní) |
| `sensor.tc_optimalizace_korekce_ucena` | naučená korekce pro současné pásmo |

Příklad: poslat návrh do telefonu.

```yaml
triggers:
  - trigger: state
    entity_id: sensor.tc_optimalizace_navrh
conditions:
  - condition: template
    value_template: "{{ trigger.to_state.state not in ['Žádný', 'unknown', 'unavailable'] }}"
actions:
  - action: notify.notify
    data:
      title: Tepelné čerpadlo
      message: "{{ trigger.to_state.state }}"
```

## Spotřeba

Bez měřáku je spotřeba odhad z výkonu kompresoru a technického listu (A7/W35 11,2 kW COP 4,45; A2/W35 8,0 kW COP 3,62;
A−7/W35 8,5 kW COP 2,89; max. příkon 5,08 kW), přesnost asi ±20–30 %. Na srovnání před změnou a po ní to stačí, protože chyba je v obou
obdobích podobná. Pro jiné TČ vyberte v nastavení skutečný měřák příkonu.

## Řešení potíží

| Potíž | Co s tím |
|---|---|
| Karta není v seznamu | Po aktualizaci a restartu obnovte stránku nebo znovu otevřete aplikaci. |
| Panel po aktualizaci vypadá stejně | Restartujte Home Assistant a v aplikaci vymažte mezipaměť frontendu. |
| „Entita neexistuje“ v průvodci | Zkontrolujte, že jsou entity Teco WEB dostupné, a vyberte je ručně. |
| Nic se nezkouší | Zkontrolujte režim, hlavní vypínač a jestli nečeká návrh. První 4 dny se jen měří. |
| Odkládání ohřevu TUV nezačíná | Čeká se, až bude jasný den ochrany proti legionele, nejdéle 10 dní. |
| Nastavení se samo vrací | V režimech Navrhovat a Automaticky drží integrace u ovládaných entit svoje hodnoty. Vypněte ji nebo přepněte na Jen měřit. |

Chyby hlaste v [Issues](https://github.com/k4b-labs/tc_optimalizace/issues). Přidejte verzi a záznam z Home Assistantu, bez hesel a adres.

## Odebrání

Odebrání integrace **vrátí původní nastavení TČ** a smaže entity, panel i všechna naměřená data.
Když chcete jen vrátit nastavení a data si nechat, použijte tlačítko **Obnovit původní nastavení TČ**.

Všechna data zůstávají ve vašem Home Assistantu, integrace nic neodesílá.

## Vývoj

- `python tests/test_simulace.py` – simulace domu, nádrže a TČ, která projde celý postup (trvá několik minut).
- `python tests/ha_smoke.py` – načte integraci v opravdovém Home Assistantu s falešnými entitami.
- `python tests/panel_demo.py` – vytvoří `tests/panel_demo/index.html` s panelem nad daty ze simulace; otevřete ho přes jednoduchý webový server
  (`?card` ukáže kartu, `?dark` tmavý motiv).

Všechny potřebují prostředí s balíkem `homeassistant`.

## Podpora projektu

Integrace je zdarma. Pokud vám šetří čas, budu rád za podporu přes GitHub Sponsors, jednorázově i měsíčně.
Jednou za měsíc se ukáže připomínka, kterou jde v nastavení vypnout.

<p align="center"><a href="https://github.com/sponsors/k4b-labs"><img src="https://img.shields.io/badge/Podpořit_na-GitHub_Sponsors-ea4aaa?style=for-the-badge&logo=githubsponsors&logoColor=white" alt="Podpořit na GitHub Sponsors"></a></p>
