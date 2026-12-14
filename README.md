# TČ Optimalizace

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
   výkyvy nádrže, běh elektrokotle a odhaduje spotřebu elektřiny. Výsledky přepočítá na denostupně,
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
   sníží ji (−2 °C). Nádrž tak kmitá ve větším rozsahu a TČ startuje méně často.
5. **Otestuje delší pauzy čerpadla podlahy**: když se čerpadlo zastaví a dům má požadovanou teplotu,
   vypne vypínač Topení (`switch.tc_topeni`). Zapne ho, až dům klesne o 0,1 °C, nejpozději po 60 minutách.
   Test porovná dny s pauzami a bez nich: starty čerpadla, starty TČ, spotřebu a teplotu v domě. Pokud po
   zapnutí čerpadlo nenaběhne, test skončí. Při přepnutí do Jen měřit, obnovení, vypnutí nebo odebrání
   integrace se Topení hned zapne. Vypínačem, který jste vypnuli sami (např. v létě), integrace nehýbe.
6. **Ladí celou ekvitermní křivku**: v každém pásmu venkovní teploty snižuje teplotu vody o 1 °C
   (jednou za 3 dny), dokud dům drží teplotu. Když přestane, vrátí 1 °C zpět a hodnotu si pamatuje.
   Jakmile zná aspoň dvě pásma, proloží jimi přímku a přepíše body křivky, tedy horní a spodní teplotu
   vody. Sedí pak sklon i posun a pásma, která ještě nezažila, začnou z lepšího odhadu. Předtím si ověří,
   že PLC opravdu počítá teplotu vody jako přímku mezi body. Body venkovní teploty nemění: určují jen,
   kde přímka začíná a končí, a stejnou přímku popíšou i s jinými hodnotami.
   Sklon mění, jen když zná pásma aspoň 8 °C od sebe, a to nejvýš o 0,1 za jednu úpravu
   a o 2 °C na bod.
7. **Učí se teplotu pro letní režim**: z denních dat (teplo do topení proti venkovní teplotě) odhadne,
   nad jakou venkovní teplotou dům topení nepotřebuje. Hranici letního režimu podle toho snižuje,
   nejvýš o 2 °C najednou, nikdy pod 12 °C ani nad původní hodnotu. Když dům v letním režimu
   chladne, hranici sama zvedne.
8. **Sleduje ohřev TUV** (jen měří a vyhodnocuje, **požadovanou teplotu TUV nemění**). Zaznamenává:
   - kolikrát denně a kdy se ohřívá, jak dlouho a od jaké do jaké teploty,
   - krátká přerušení ohřevu, ohřevy s elektrokotlem a odhad spotřeby,
   - chladnutí zásobníku s cirkulací a bez ní.

   Z toho v panelu ukazuje, co by pomohlo, třeba kolik by ušetřil ohřev v nejteplejší části dne.

Nižší teplota vody znamená lepší COP. Čerpadlo podlahy přitom běží déle v kuse a spíná méně často,
protože místnost dohřívá pomalu chladnější vodou. Ladění křivky tedy snižuje i spínání podlahy.

Úprava se nechá, jen když pomůže a v domě přitom není znatelně chladněji: průměr nejvýš o 0,1 °C níž
a čas pod požadovanou teplotou se smí prodloužit nejvýš o 3 %. Odebrání integrace vrátí i původní body křivky
a teplotu pro letní režim.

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

V postranním menu přibude panel **TČ Optimalizace** s přehledem, srovnáním „před změnami vs. teď“,
grafy, výsledky testů a záznamem změn.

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
