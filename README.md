<p align="center">
  Do you like my work? I'll be glad for any support. ❤️<br>
  <a href="https://github.com/sponsors/k4b-labs"><img src="https://img.shields.io/badge/Sponsor_on-GitHub_Sponsors-ea4aaa?style=for-the-badge&logo=githubsponsors&logoColor=white" alt="Sponsor on GitHub Sponsors"></a>
</p>

# Heat Pump Optimization (TČ Optimalizace)

*[Česky ↓](#cesky)*

A Home Assistant integration that monitors a heat pump (TČ), tries out changes to its settings on its own
and evaluates whether they helped. The goal: fewer heat pump starts, lower consumption and the same temperature in the house.

It was built for a Mitsubishi PUHZ-SW100YHA heat pump with a Tecomat controller (Exinen Smart House TZB), a 200 l buffer tank
and underfloor heating without a mixing valve. It reads its data from the [Teco WEB](https://github.com/k4b-labs/teco_web) integration.

## What it does

1. **Measures.** It counts heat pump starts (heating and domestic hot water (DHW) separately), run lengths, underfloor pump runtime, house temperature,
   buffer tank swings and electric boiler runtime, and estimates electricity consumption. Buffer tank heating has its own
   overview: number, length, pauses, and how far from the calculated temperature it starts and stops. It is read from an optional
   helper (`binary_sensor.tc_stav_zobrazeni_an`); without it, it is derived from compressor output, DHW heating and the electric boiler. Results are converted to heating degree days,
   so days with different weather can be compared.
2. **Measures the baseline** (4 days, changes nothing).
3. **Tests power limiting**: it turns on the heat pump's night mode (max 50 % power) so the heat pump runs longer and starts
   less often. It alternates days with the test and days without it, then compares the two kinds of days. It only limits power above
   a certain outdoor temperature. It shifts that threshold when the limited power is not enough.
   **The integration works out on its own how the night mode behaves.** First it sets the times 00:00–23:30 and waits to see
   whether it starts. If not, it tries triggering it at the moment of the start time (FROM): it moves the FROM time to the nearest half hour.
   If it does not start that way either, power limiting is not used. It keeps observing:
   - how long the mode takes to start and how it ends: by turning off the switch, or only at the end time (TO) (when the switch
     is not enough, it ends it by moving the TO time),
   - what percentage the compressor actually runs at in night mode,
   - whether switching changes the calculated water temperature or the requested house temperature.

   The findings are shown in the panel. Monitoring also runs in Measure only mode when you turn night mode on manually.
4. **Tests a wider buffer tank hysteresis**: while the heat pump is heating, it raises the weather-compensation (equithermal) offset (+2 °C), and when it is idle,
   it lowers it (−2 °C). The tank then swings over a wider range and the heat pump starts less often. When it helps,
   it also tries wider steps (up to ±4 °C), when it does not, a narrower one.
5. **Tests longer underfloor pump pauses**: when the pump stops and the house has the requested temperature,
   it turns off the Heating switch (`switch.tc_topeni`). It turns it back on once the house drops by 0.1 °C, after 60 minutes at the latest.
   The test compares days with and without pauses: pump starts, heat pump starts, consumption and house temperature. If the pump does not
   start after the switch is turned back on, the test ends. When you switch to Measure only, restore, turn off or remove the
   integration, Heating is turned on immediately. A switch you turned off yourself (e.g. in summer) is left alone by the integration.
6. **Tunes the whole weather-compensation curve**: in each outdoor temperature band it lowers the water temperature by 1 °C
   (once every 3 days) as long as the house holds its temperature. When it stops doing so, it puts the 1 °C back and remembers the value.
   Once it knows at least two bands, it fits a straight line through them and rewrites all four curve points (both water
   temperatures and both outdoor temperatures), choosing the whole-degree combination that matches the line best. Beforehand it
   verifies that the PLC really calculates the water temperature as a straight line between the points.
   It changes the slope only when it knows bands at least 8 °C apart, by at most 0.1 per adjustment
   and 2 °C per point.
7. **Learns the summer mode temperature**: from daily data (heat used for heating against outdoor temperature) it estimates
   above which outdoor temperature the house needs no heating. It lowers the summer mode threshold accordingly,
   by at most 2 °C at a time, never below 12 °C or above the original value. When the house cools down in summer mode,
   it raises the threshold itself.
8. **Tests less frequent DHW heating.** After heating it turns off the DHW switch (`switch.tc_tuv_zapnuto`) and turns it back on
   once the water drops to about 5.5 °C below the requested temperature. **The requested DHW temperature never changes.** On the weekday
   when it has seen the legionella protection run, it does not postpone heating. It also records:
   - how many times a day and when it heats, for how long and from what temperature to what temperature,
   - short interruptions of heating, heating with the electric boiler and estimated consumption,
   - cooling of the tank with and without circulation, and how many extra heatings circulation costs.

   From this the panel shows what would help, for example how much heating during the warmest part of the day would save.

9. **Learns how the house responds**: once, with your approval, it lets the floor stand until the house drops by 0.2 °C. It measures how long
   cooling and reheating take and adapts waiting times to it. It also checks the outdoor average and the clock of the PLC.

## How changes are evaluated

- Only one thing changes at a time. Days with the change alternate with days without it (DHW in three-day blocks, the first day is not counted).
- Consumption and heating counts are compared for the same weather. For heating changes the same amount of delivered heat is compared,
  because the floor lends heat from one day to the next.
- Score = consumption saved + 1/5 of the drop in tank heatings + 1/10 of the drop in DHW heatings + 1/20 of the drop in floor pump starts.
  A change is kept when the score is at least 3 %, consumption does not rise by more than 3 %, the house is not colder, the electric boiler
  does not run more and the heat pump still delivers enough heat. The result must exceed random day-to-day differences.
- After a change that helped, the next step is tried. Rounds repeat (at most five) until nothing improves; that is the best setting found, and it is checked again later.
- When the house fails to hold its temperature twice a week with a kept change, the change is reverted.

The panel compares the baseline with the last three changes side by side and keeps the history of all changes.

A lower water temperature means a better COP. The underfloor pump also runs longer in one go and switches less often,
because it heats the room slowly with cooler water. Curve tuning therefore also reduces underfloor switching.

A change is kept only when it helps and the house does not get noticeably colder: the average at most 0.1 °C lower
and the time below the requested temperature may grow by at most 3 %. Removing the integration also restores the original curve points
and the summer mode temperature.

## Main switch and backups

The large button in the panel (also `switch.tc_optimalizace_zapnuto`) turns the whole optimization off in any mode: it stops measuring,
evaluating and changing anything. Temporary interventions are reverted, accepted settings stay in the heat pump.

Before the first change the integration backs up all settings it finds in the PLC. You can create more backups, view them by clicking the date
(compared with the current values) and restore any of them. A restore writes everything including the requested DHW temperature,
except the main heat pump switch and emergency operation, and switches to Measure only.

## Modes

- **Measure only:** changes nothing (the recommended start).
- **Suggest:** savings changes and test starts wait for your approval (notification, panel or button).
- **Automatic:** it does everything on its own.

The safeguards work in both control modes without approval:

- The house temperature is 0.5 °C below the requested one for 30 minutes: 6 h without tests and the water temperature in that band +1 °C.
- The electric boiler switches on while power is limited: limiting is turned off for that day and the outdoor temperature threshold moves 2 °C higher.
- The tank does not heat up within 2 h with limited power: limiting is turned off for that day.
- Night mode does not activate after being turned on: power limiting is no longer used.
- More than 120 writes to the PLC per day: hysteresis is not switched until midnight.

## Installation

Via HACS (Marketplace): ⋮ → Custom repositories → URL of this repository, type Integration → Download → restart HA.
HACS only works with public repositories. While the repository is private, copy the folder
`custom_components/tc_optimalizace` to `config/custom_components/` and restart HA.
Then Settings → Devices & services → Add integration → **TČ Optimalizace**. Teco WEB entities with the prefix
`tc_` are prefilled.

A **TČ Optimalizace** panel appears in the sidebar with an overview, a comparison of changes,
charts, backups and a change log. Click a legend item, a value or a table row to highlight it in the chart;
tap or hover over the chart to see the numbers. **PLC writes today** expands into a list of what was written, from which value to which, why, and whether it succeeded.

### In your own dashboard

The same content is available as the card `custom:tc-optimalizace-card`, with no need to add a resource. For a tab next to your existing ones:
edit the dashboard → **+** (new view) → view type **Panel (single card)** → **Add card** → search for **TČ Optimalizace**.
The view can then be edited or moved to another dashboard like any other. If the card is not in the list right after an update, reload the page or restart the app.

## Removal

Removing the integration restores the original heat pump settings (offsets, night mode and its times) and deletes the entities,
the panel and the stored data. Nothing is left behind anywhere else. The original settings can also be restored without removing the integration, using the
**Restore original heat pump settings** button.

## Power consumption

Without a power meter, consumption is an estimate based on compressor output and the datasheet (A7/W35 11.2 kW COP 4.45; A2/W35 8.0 kW
COP 3.62; A−7/W35 8.5 kW COP 2.89; max. input power 5.08 kW), accurate to about ±20–30 %. For comparing before and after a
change the estimate is enough. With a power meter (the "Actual heat pump power" option), actual consumption is used.

## Support the project

The integration is free and open source. If you like my work and it saves you time, I'll be glad of support through GitHub Sponsors, one-time or monthly; GitHub takes no fee from donations by individuals. Once a month the integration reminds you about support with a notification; you can turn it off in the integration settings.

<p align="center"><a href="https://github.com/sponsors/k4b-labs"><img src="https://img.shields.io/badge/Sponsor_on-GitHub_Sponsors-ea4aaa?style=for-the-badge&logo=githubsponsors&logoColor=white" alt="Sponsor on GitHub Sponsors"></a></p>

## Development

- `py -3 tests/test_simulace.py`: a simulation of the house, tank and heat pump that goes through the whole optimization procedure
  (measure only, automatic mode for 60 days with a restart, suggestions, restore, frost).
- `python tests/ha_smoke.py` (in an environment with the `homeassistant` package): loads the integration in a real HA
  with fake Teco WEB entities. It goes through the setup flow, entities, writes, panel data, restore and removal.
- `python tests/panel_demo.py`: creates `tests/panel_demo/index.html` with the panel over data from the simulation.

Fixed entity_ids: `sensor.tc_optimalizace_stav`, `sensor.tc_optimalizace_navrh`, `select.tc_optimalizace_rezim`,
`button.tc_optimalizace_schvalit`, `button.tc_optimalizace_zamitnout`, `button.tc_optimalizace_obnovit_puvodni`
and other `sensor.tc_optimalizace_*`.

---

<a id="cesky"></a>

# TČ Optimalizace

*[English ↑](#readme)*

Integrace do Home Assistantu, která sleduje tepelné čerpadlo, sama zkouší úpravy nastavení
a vyhodnocuje, jestli pomohly. Cíl: méně startů TČ, nižší spotřeba a pořád stejná teplota v domě.

Vznikla pro TČ Mitsubishi PUHZ-SW100YHA s regulací Tecomat (Exinen Smart House TZB), akumulační nádrží
200 l a podlahovým topením bez směšovacího ventilu. Data čte z integrace [Teco WEB](https://github.com/k4b-labs/teco_web).

<p align="center">
  Líbí se vám moje práce? Budu rád za jakoukoli podporu. ❤️<br>
  <a href="https://github.com/sponsors/k4b-labs"><img src="https://img.shields.io/badge/Podpořit_na-GitHub_Sponsors-ea4aaa?style=for-the-badge&logo=githubsponsors&logoColor=white" alt="Podpořit na GitHub Sponsors"></a>
</p>

## Co dělá

1. **Měří.** Počítá starty TČ (topení a TUV zvlášť), délky běhů, běh čerpadla podlahy, teplotu v domě,
   výkyvy nádrže, běh elektrokotle a odhaduje spotřebu elektřiny. Ohřev akumulační nádrže (AN) má vlastní přehled:
   počet, délka, pauzy a o kolik se nádrž liší od vypočtené teploty při zapnutí a vypnutí. Čte se z volitelného pomocníka
   (`binary_sensor.tc_stav_zobrazeni_an`), bez něj se dopočítá z výkonu kompresoru, ohřevu TUV a elektrokotle. Výsledky přepočítá na denostupně,
   takže se dají srovnat dny s různým počasím.
2. **Změří výchozí stav** (4 dny, nic nemění).
3. **Otestuje omezení výkonu**: zapíná noční režim TČ (max 50 % výkonu), aby TČ běželo déle a startovalo
   méně často. Střídá dny se zkouškou a bez ní, pak oba druhy dnů porovná. Omezení používá jen nad
   určitou venkovní teplotou. Hranici si posune, když omezený výkon nestačí.
   **Jak se noční režim přesně chová, si integrace zjistí sama.** Nejdřív nastaví časy 00:00–23:30 a čeká,
   jestli se spustí. Když ne, zkusí spuštění v okamžiku času OD: čas OD posune na nejbližší půlhodinu.
   Když se nespustí ani tak, omezení výkonu nepoužívá. Dál pořád sleduje:
   - za jak dlouho se režim spustí a čím skončí: vypnutím přepínače, nebo až časem DO (když přepínač
     nestačí, ukončuje ho posunutím času DO),
   - na kolik procent kompresor při nočním režimu opravdu jede,
   - jestli se při přepnutí mění vypočtená teplota vody nebo požadovaná teplota v domě.

   Zjištění jsou v panelu. Sledování běží i v režimu Jen měřit, když noční režim zapnete ručně.
4. **Otestuje širší hysterezi nádrže**: když TČ topí, zvedne korekci ekvitermy (+2 °C), když stojí,
   sníží ji (−2 °C). Nádrž tak kmitá ve větším rozsahu a TČ startuje méně často. Když to pomůže, zkusí
   i širší stupně (až ±4 °C), když ne, užší.
5. **Otestuje delší pauzy čerpadla podlahy**: když se čerpadlo zastaví a dům má požadovanou teplotu,
   vypne vypínač Topení (`switch.tc_topeni`). Zapne ho, až dům klesne o 0,1 °C, nejpozději po 60 minutách.
   Test porovná dny s pauzami a bez nich: starty čerpadla, starty TČ, spotřebu a teplotu v domě. Pokud po
   zapnutí čerpadlo nenaběhne, test skončí. Při přepnutí do Jen měřit, obnovení, vypnutí nebo odebrání
   integrace se Topení hned zapne. Vypínačem, který jste vypnuli sami (např. v létě), integrace nehýbe.
6. **Ladí celou ekvitermní křivku**: v každém pásmu venkovní teploty snižuje teplotu vody o 1 °C
   (jednou za 3 dny), dokud dům drží teplotu. Když přestane, vrátí 1 °C zpět a hodnotu si pamatuje.
   Jakmile zná aspoň dvě pásma, proloží jimi přímku a přepíše všechny čtyři body křivky (obě teploty vody
   i obě venkovní teploty). Vybere takovou kombinaci celých stupňů, která přímku vystihne nejlépe. Předtím si ověří,
   že PLC opravdu počítá teplotu vody jako přímku mezi body.
   Sklon mění, jen když zná pásma aspoň 8 °C od sebe, a to nejvýš o 0,1 za jednu úpravu
   a o 2 °C na bod.
7. **Učí se teplotu pro letní režim**: z denních dat (teplo do topení proti venkovní teplotě) odhadne,
   nad jakou venkovní teplotou dům topení nepotřebuje. Hranici letního režimu podle toho snižuje,
   nejvýš o 2 °C najednou, nikdy pod 12 °C ani nad původní hodnotu. Když dům v letním režimu
   chladne, hranici sama zvedne.
8. **Otestuje méně časté ohřevy TUV.** Po ohřevu vypne vypínač ohřevu TUV (`switch.tc_tuv_zapnuto`) a zapne ho, až voda
   klesne asi 5,5 °C pod požadovanou teplotu. **Požadovaná teplota TUV se nikdy nemění.** V den v týdnu, kdy viděla běžet
   ochranu proti legionele, ohřev neodkládá. Dál zaznamenává:
   - kolikrát denně a kdy se ohřívá, jak dlouho a od jaké do jaké teploty,
   - krátká přerušení ohřevu, ohřevy s elektrokotlem a odhad spotřeby,
   - chladnutí zásobníku s cirkulací a bez ní a kolik ohřevů navíc cirkulace stojí.

   Z toho v panelu ukazuje, co by pomohlo, třeba kolik by ušetřil ohřev v nejteplejší části dne.

9. **Učí se odezvu domu**: jednou, po schválení, nechá podlahu stát, dokud dům neklesne o 0,2 °C. Změří, jak dlouho
   trvá vychladnutí a ohřátí, a podle toho upraví čekání mezi změnami. Kontroluje i venkovní průměr a hodiny v PLC.

## Jak se změny vyhodnocují

- Mění se vždy jen jedna věc. Dny se změnou se střídají se dny bez ní (u TUV po třech dnech, první se nepočítá).
- Spotřeba a počty ohřevů se porovnávají při stejném počasí. U úprav topení se porovnává stejné množství dodaného tepla,
  protože podlaha si teplo mezi dny půjčuje.
- Skóre = úspora spotřeby + pětina úbytku ohřevů AN + desetina úbytku ohřevů TUV + dvacetina úbytku startů čerpadla podlahy.
  Změna zůstane, když je skóre aspoň 3 %, spotřeba nevzroste o víc než 3 %, v domě není chladněji, nepřibyl elektrokotel
  a TČ pořád dodá dost tepla. Výsledek musí být větší než náhodné rozdíly mezi dny.
- Po změně, která pomohla, se zkusí další stupeň. Kola se opakují (nejvýš pět), dokud se něco zlepšuje. Výsledek je nejlepší nalezené nastavení a později se znovu prověří.
- Když dům s přijatou změnou dvakrát za týden nedrží teplotu, změna se vrátí.

Panel ukazuje vedle sebe výchozí stav a poslední tři změny a drží historii všech změn.

Nižší teplota vody znamená lepší COP. Čerpadlo podlahy přitom běží déle v kuse a spíná méně často,
protože místnost dohřívá pomalu chladnější vodou. Ladění křivky tedy snižuje i spínání podlahy.

Úprava se nechá, jen když pomůže a v domě přitom není znatelně chladněji: průměr nejvýš o 0,1 °C níž
a čas pod požadovanou teplotou se smí prodloužit nejvýš o 3 %. Odebrání integrace vrátí i původní body křivky
a teplotu pro letní režim.

## Hlavní vypínač a zálohy

Velké tlačítko v panelu (i `switch.tc_optimalizace_zapnuto`) vypne celou optimalizaci v jakémkoli režimu: přestane měřit,
vyhodnocovat i cokoli měnit. Dočasné zásahy se vrátí, přijatá nastavení v TČ zůstanou.

Před první změnou si integrace zazálohuje všechna nastavení, která v PLC najde. Další zálohy se vytváří tlačítkem. Kliknutím na datum
se zobrazí uložené hodnoty vedle současných a každou zálohu jde obnovit. Obnovení zapíše všechno včetně požadované teploty TUV,
kromě hlavního vypínače TČ a nouzového provozu, a přepne na Jen měřit.

## Režimy

- **Jen měřit:** nic nemění (doporučený začátek).
- **Navrhovat:** úsporné změny a začátky testů čekají na schválení (oznámení, panel nebo tlačítko).
- **Automaticky:** všechno provádí sama.

Pojistky fungují v obou řídicích režimech bez schválení:

- Teplota v domě je 30 minut o 0,5 °C pod požadovanou: 6 h bez zkoušek a teplota vody v daném pásmu +1 °C.
- Sepne elektrokotel při omezeném výkonu: omezení se ten den vypne a hranice venkovní teploty se posune o 2 °C výš.
- Nádrž se s omezeným výkonem 2 h nenahřeje: omezení se ten den vypne.
- Noční režim se po zapnutí neaktivuje: omezení výkonu se přestane používat.
- Zápisů do PLC je za den víc než 120: do půlnoci se nepřepíná hystereze.

## Instalace

Přes HACS (Marketplace): ⋮ → Vlastní repozitáře → URL tohoto repozitáře, typ Integrace → stáhnout → restart HA.
HACS umí jen veřejné repozitáře. Dokud je repozitář soukromý, nakopírujte složku
`custom_components/tc_optimalizace` do `config/custom_components/` a restartujte HA.
Pak Nastavení → Zařízení a služby → Přidat integraci → **TČ Optimalizace**. Entity Teco WEB s předponou
`tc_` se předvyplní.

V postranním menu přibude panel **TČ Optimalizace** s přehledem, porovnáním změn,
grafy, zálohami a záznamem změn. Kliknutí na popisek, hodnotu nebo řádek tabulky ji zvýrazní v grafu,
klepnutí na graf nebo najetí myší ukáže čísla. **Zápisů do PLC dnes** se rozbalí na seznam: co se zapsalo, z jaké hodnoty na jakou, proč a jestli se to povedlo.

### Ve vlastním dashboardu

Stejný obsah je i jako karta `custom:tc-optimalizace-card`, zdroj se přidávat nemusí. Záložka vedle těch, které už máte:
úpravy dashboardu → **+** (nová záložka) → typ zobrazení **Panel (jedna karta)** → **Přidat kartu** → vyhledat **TČ Optimalizace**.
Záložku pak jde upravovat i přesunout do jiného panelu jako každou jinou. Když karta hned po aktualizaci v seznamu není, obnovte stránku nebo restartujte aplikaci.

## Odebrání

Odebráním integrace se vrátí původní nastavení TČ (korekce, noční režim a jeho časy), smažou se entity,
panel i uložená data. Nikde jinde nic nezůstane. Původní nastavení jde vrátit i bez odebrání, tlačítkem
**Obnovit původní nastavení TČ**.

## Spotřeba

Bez měřáku je spotřeba odhad z výkonu kompresoru a technického listu (A7/W35 11,2 kW COP 4,45; A2/W35 8,0 kW
COP 3,62; A−7/W35 8,5 kW COP 2,89; max. příkon 5,08 kW), přesnost asi ±20–30 %. Na srovnání před a po
změně odhad stačí. S měřákem příkonu (volba „Skutečný příkon TČ“) se použije skutečná spotřeba.

## Podpora projektu

Integrace je zdarma a s otevřeným kódem. Pokud se vám moje práce líbí a šetří vám čas, budu rád za podporu přes GitHub Sponsors. Jednorázově i měsíčně, GitHub si z darů od jednotlivců nebere žádný poplatek. Integrace jednou za měsíc připomene podporu upozorněním; vypnete ho v nastavení integrace.

<p align="center"><a href="https://github.com/sponsors/k4b-labs"><img src="https://img.shields.io/badge/Podpořit_na-GitHub_Sponsors-ea4aaa?style=for-the-badge&logo=githubsponsors&logoColor=white" alt="Podpořit na GitHub Sponsors"></a></p>

## Vývoj

- `py -3 tests/test_simulace.py`: simulace domu, nádrže a TČ, která projde celý postup optimalizace
  (jen měření, automatický režim 60 dní s restartem, návrhy, obnovení, mráz).
- `python tests/ha_smoke.py` (v prostředí s balíkem `homeassistant`): načte integraci v opravdovém HA
  s falešnými entitami Teco WEB. Projde průvodce, entity, zápisy, data pro panel, obnovení a odebrání.
- `python tests/panel_demo.py`: vytvoří `tests/panel_demo/index.html` s panelem nad daty ze simulace.

Pevné entity_id: `sensor.tc_optimalizace_stav`, `sensor.tc_optimalizace_navrh`, `select.tc_optimalizace_rezim`,
`button.tc_optimalizace_schvalit`, `button.tc_optimalizace_zamitnout`, `button.tc_optimalizace_obnovit_puvodni`
a další `sensor.tc_optimalizace_*`.
