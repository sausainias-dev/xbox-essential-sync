# Xbox katalogo fallback duomenų auditas

**Audito data:** 2026-12-25  
**Failas:** `data/editorial/xbox-catalogue-fallback.json`  
**Sprendimas:** palikti nepakeistą; nenaudoti kaip aktyvaus katalogo šaltinio ir kol kas netrinti.

## 1. Failo būklė

- Dydis: 1,288,494 baitai (~1.23 MiB).
- SHA-1 blob: `a4cf74ed99741efef752122d4f633a3fdcd808d8`.
- `updated_at`: 2026-12-24.
- Deklaruota ir faktiškai rasta: 690 žaidimų įrašų.
- Normalizavus pavadinimus: 689 unikalūs pavadinimai (vienas pasikartojantis pavadinimas).
- Visi įrašai turi pavadinimą ir metus, tačiau **nė vienas neturi Microsoft Product ID**. Todėl negalima patikimai susieti visų įrašų su dabartiniu katalogu vien pagal pavadinimą.

Senajame faile planų skaičiai: Ultimate 690, PC 602, Premium 449, EA Play 95, Essential 70, Ubisoft Classics 64. Planai persidengia, todėl skaičių suma nėra unikalių žaidimų skaičius.

## 2. Palyginimas su dabartiniu katalogu

Palyginimas atliktas su PR šakos `data/catalogue.local.json` (771 žaidimo įrašas) ir `xbox-essential.json` (771 žaidimas). Saugus raktas šiame audite — tikslus normalizuotas pavadinimas **ir** metai; fuzzy atitikmenys nenaudoti.

| Rezultatas | Įrašai |
|---|---:|
| Tikslus pavadinimo + metų atitikmuo | 325 |
| Pavadinimas unikalus, bet metai skiriasi | 136 |
| Dabartinėje DB nerastas tikslus pavadinimas | 229 |
| Iš viso fallback | 690 |

136 pavadinimo sutapimai su kitais metais nėra automatiškai priskiriami — gali skirtis leidimo metai, remaster / bundle įrašas ar pats žaidimo leidimas. 229 įrašai gali būti pasenę, nebeaktyvūs arba aprašyti kitu pavadinimu; be Product ID jų automatiškai jungti negalima.

### Microsoft API valdomi laukai

Dabartinis duomenų kontraktas Microsoft API priskiria produkto identitetą, Product ID, Game Pass planus ir naujų / pašalinamų žaidimų būsenas, oficialias narystės datas, konfigūruotos kalbos aprašymą, kūrėją / leidėją, žanrus, platformas, viršelius, hero vaizdus, screenshots, anonsus, diegimo dydį ir amžiaus reitingą.

325 tiksliai sulygintų įrašų palyginimas su DB parodė, kad senos reikšmės jau dažnai skiriasi nuo dabartinių:

| Laukas | Fallback įrašų su reikšme | Sutampa su dabartine DB |
|---|---:|---:|
| `plans` | 325 | 235 |
| `new_plans` | 325 | 258 |
| `leaving_plans` | 319 | 316 |
| `leaving_dates` | 316 | 313 |
| `year` | 325 | 325 |
| `release_date` | 325 | 209 |
| `developer` | 325 | 25 |
| `publisher` | 40 | 24 |
| `description` | 325 | 19 |
| `genres` | 325 | 4 |
| `platforms` | 325 | 0 |
| `cover_url` | 311 | 0 |
| `url` | 309 | 0 |

Tai nėra pagrindas atkurti senas reikšmes. Planai, aprašymai, media, platformos ir kiti Microsoft priklausantys laukai turi būti atnaujinami iš Microsoft API. Senasis fallback turi senas / kitokio formato reikšmes ir neturi stabilaus ID.

## 3. Vietiniai duomenys, kurių nereikia laikyti Microsoft API duomenimis

Šie duomenų domenai priklauso atskiriems vietiniams šaltiniams, o ne fallback failui:

- **Žaidimo režimai ir stilius:** `xbox-catalogue-local-metadata.json` turi 430 įrašų (424 su Product ID ir 6 senesnius be ID). Fallback turi 18 įrašų su netuščiomis `game_modes` reikšmėmis — 16 rasti pagal tikslų pavadinimą ir metus šiame specializuotame šaltinyje. Iš 5 įrašų su netuščiomis `game_style` reikšmėmis 4 turi tikslų atitikmenį.
- **Žaidimo trukmė:** `xbox-catalogue-playtime.json` turi 619 įrašų. Fallback turi 566 įrašus su bent vienu trukmės lauku; 506 rasti specializuotame trukmės šaltinyje pagal tikslų pavadinimą ir metus. Likę 60 neturi patvirtinto tikslaus rakto šiame palyginime. Tai nėra įrodymas, kad jų duomenys neegzistuoja kitur — tai tik nepatvirtinti sutapimai, kuriuos reikia peržiūrėti prieš galutinai atsisakant failo.
- **Angliškas papildomas tekstas:** fallback turi 81 `description_en` įrašą. Visi 81 pavadinimai yra dabartiniame `xbox-game-pass-ultimate-en-descriptions.json` (781 įrašas); 75 tekstai identiški, 6 jau atnaujinti.
- **Lokalizuoti aprašymai:** juos valdo atskiri kalbų failai, ne fallback. Konfigūruotos kalbos Microsoft produkto aprašymas turi pirmenybę, o kitos lokalizacijos lieka vietiniame vertimų šaltinyje.

## 4. Naudojimas sistemoje

`data/editorial/xbox-catalogue-local-data-manifest.json` jau nurodo šį failą kaip **legacy audit artifact** ir aiškiai pažymi, kad jis neturi sinchronizavimo ar SellAuth publikavimo naudojimo. Jis nėra įtrauktas į `prepare_sellauth_theme.py` publikuojamų redakcinių assetų sąrašą.

Todėl aktyviam katalogui fallback nereikalingas: Microsoft valdomi duomenys gaunami iš Microsoft API, o vietiniai laukai valdomi specializuotais šaltiniais. Failas išsaugomas tik kaip senos būsenos audito / atkūrimo artefaktas.

## 5. Rekomendacija

1. **Dabar netrinti ir nekeisti** `xbox-catalogue-fallback.json`.
2. Nenaudoti fallback kaip atsarginio Microsoft laukų šaltinio; tokius laukus atnaujinti tik iš API.
3. Trukmės duomenų 60 nepatvirtintų įrašų išsaugoti audito kontekste, kol nepatikrinta, ar jie jau yra naujame specializuotame šaltinyje.
4. Prieš atskirą būsimą failo pašalinimo užduotį patikrinti, kad niekas jo nenaudoja runtime ir kad unikalūs vietiniai duomenys (ypač playtime) jau turi atskirus šaltinius.

**Šiame PR audito metu fallback failas nebuvo redaguotas ar ištrintas.**
