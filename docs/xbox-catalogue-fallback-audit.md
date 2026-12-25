# Xbox katalogo fallback duomenų auditas

**Audito data:** 2026-12-25  
**Failas:** `data/editorial/xbox-catalogue-fallback.json`  
**Sprendimas:** failas pašalintas iš aktyvios repozitorijos, nes nebeturi nei runtime, nei sinchronizavimo, nei publikavimo paskirties. Audito ataskaita paliekama; specializuoti vietiniai duomenys išsaugoti atskiruose šaltiniuose.

## 1. Failo būklė

- Dydis pagal Git medį: 1,296,610 baitų (~1.24 MiB).
- Git blob SHA: `a4cf74ed99741efef752122d4f633a3fdcd808d8`.
- `updated_at`: 2026-12-24.
- Deklaruota ir faktiškai rasta: 690 žaidimų įrašų.
- Normalizavus pavadinimus: 689 skirtingi pavadinimai. `Dead Space` yra du įrašai su skirtingais metais (2023 ir 2008), todėl tai nėra tas pats leidimas.
- **Nė vienas iš 690 įrašų neturi Microsoft Product ID.** Tai yra pagrindinis trūkumas: senajame sąraše nėra patikimo rakto automatiniam produktų susiejimui.

Seno failo planų skaičiai: Ultimate 690, PC 602, Premium 449, EA Play 95, Essential 70, Ubisoft Classics 64. Planai persidengia; tai nėra unikalių žaidimų suma.

## 2. Palyginimas su dabartine lokalia DB

Lyginta su šios PR šakos `data/catalogue.local.json` 771 žaidimo įrašu. Naudotas projekto `catalogue_helpers.normalize_history_title()` algoritmas: NFKD normalizacija, ™/®/© pašalinimas, diakritikos pašalinimas, `&` išplėtimas į `and`, mažosios raidės. Raktas — tikslus normalizuotas pavadinimas **ir metai**. Fuzzy matching nenaudotas.

| Rezultatas | Įrašai |
|---|---:|
| Unikalus tikslus pavadinimo + metų atitikmuo DB | 390 |
| Tas pats pavadinimas, tačiau kiti metai | 151 |
| Tikslaus pavadinimo DB nėra | 149 |
| Viso fallback įrašų | 690 |

151 įrašas su kitais metais nėra automatiškai priskiriamas: gali skirtis leidimas, remaster, bundle ar platformos išleidimo metai. 149 įrašai neturi tikslaus DB atitikmens. Kadangi fallback neturi Product ID, šie įrašai nėra tinkamas pagrindas dabartinio katalogo papildymui.

### Microsoft API priklausantys laukai

Microsoft API yra autoritetingas produkto tapatybės, Product ID, Store URL, Game Pass planų, naujų / pašalinamų įrašų, narystės datų, konfigūruotos kalbos produkto aprašymo, kūrėjo / leidėjo, žanrų, platformų, vaizdų, anonsų, diegimo dydžio ir amžiaus reitingo šaltinis.

Toliau pateiktas palyginimas apima tik 390 saugiai pagal pavadinimą ir metus sulygintų įrašų. „Sutapo“ reiškia, kad sena reikšmė identiška dabartinei DB reikšmei; kitos reikšmės nenaudojamos kaip atstatymo šaltinis.

| Laukas | Fallback su reikšme | Sutampa su dabartine DB |
|---|---:|---:|
| `plans` | 390 | 274 |
| `new_plans` | 79 | 1 |
| `leaving_plans` | 3 | 0 |
| `plan_added_dates` | 286 | 0 |
| `leaving_dates` | 3 | 0 |
| `year` | 390 | 390 |
| `release_date` | 390 | 253 |
| `developer` | 390 | 28 |
| `publisher` | 46 | 28 |
| `description` | 390 | 19 |
| `genres` | 49 | 5 |
| `platforms` | 41 | 0 |
| `cover_url` | 375 | 0 |
| `url` | 373 | 1 |

Tai patvirtina, kad seno fallback Microsoft priklausantys laukai yra seni arba skiriasi nuo dabartinių. Jie neturi būti naudojami kaip API atsarginis šaltinis. Kai Microsoft pateikia tuščią reikšmę, dabartinė sinchronizacija neturi atkurti senos reikšmės iš fallback.

## 3. Vietinių duomenų migracijos patikra

Vietiniai laukai nėra Microsoft API atsakomybė, tačiau fallback duomenų kopijos jau sutikrintos su dabartiniais domenų šaltiniais:

| Vietinis domenas | Fallback įrašai | Dabartiniame šaltinyje rasti | Identicalūs | Atnaujinti / skiriasi |
|---|---:|---:|---:|---:|
| Žaidimo trukmė | 564 | 564 | 543 | 21 |
| Žaidimo režimai | 18 | 18 | 7 | 11 |
| Žaidimo stilius | 5 | 5 | 2 | 3 |
| Lietuviški aprašymai | 172 | 172 | 137 | 35 |
| Angliški papildomi aprašymai | 81 | 81 | 73 | 8 |

Dabartinių domenų failų apimtis: `xbox-catalogue-playtime.json` — 619 įrašų; `xbox-catalogue-local-metadata.json` — 430 įrašų; LT lokalizacija — 798 įrašai; EN lokalizacija — 781 įrašas. Visos fallback eilutės, kuriose buvo vietinių trukmės, režimų / stiliaus ar LT / EN aprašymų reikšmių, turi atitikmenį dabartiniame specializuotame šaltinyje. Teksto palyginimui taikyta projekto `clean()` taisyklė (sujungti tarpai ir pašalinti kraštiniai tarpai), be fuzzy ar semantinio palyginimo. Trukmės eilutė laikyta identiška, kai visos joje buvusios netuščios reikšmės, turinčios atitinkamą reikšmę dabartiniame šaltinyje, sutapo. 21 trukmės, 11 režimų, 3 stiliaus, 35 LT ir 8 EN reikšmės skiriasi — dabartinis specializuotas įrašas yra naudojamas, sena reikšmė jo neperrašo.

Fallback turėjo 469 įrašus su planų įtraukimo datomis; 431 iš jų turi URL atitikmenį dabartiniame `xbox-catalogue-added-dates.json` šaltinyje. Vis dėlto planų narystės datos turi būti tikrinamos pagal Microsoft dabartinį narystės metaduomenų srautą, o ne atkuriamos iš seno fallback.

**Išvada:** fallback nebesaugo jokio patvirtinto unikalaus playtime ar lokalizacijos domeno, kurio nebūtų dabartiniuose specializuotuose failuose. Todėl senų reikšmių papildomai migruoti ar atkurti nereikia.

## 4. Naudojimas sistemoje

- `data/editorial/xbox-catalogue-local-data-manifest.json` fallback failo nebenurodo tarp pending cleanup šaltinių.
- `scripts/prepare_sellauth_theme.py` fallback failo į SellAuth kopijuojamų redakcinių assetų sąraše neturi.
- Dabartinis Microsoft sync ir UI patch fallback failo nenaudoja kaip katalogo, API ar vietinių duomenų šaltinio.
- E2E patikra fallback failo nereikalauja. Jei ankstesnė kopija dar yra nuotolinėje SellAuth temoje, ji lieka inertinė: publikavimo saugos taisyklė tyčia netrina nuotolinių failų.
- Publikavimo politika reikalauja nulinio ištrintų teminių failų skaičiaus.

Taigi pats JSON failas nebelieka aktyvioje šakoje ir nedalyvauja katalogo generavime. Audito ataskaita bei Git istorija išsaugo migracijos kontekstą. Sename nuotolinės SellAuth temos assetų rinkinyje gali likti buvusi šio failo kopija, tačiau runtime jos nenaudoja; saugus publish režimas sąmoningai netrina nuotolinių failų.

## 5. Galutinis sprendimas

1. **Fallback failas pašalintas iš Git šakos.** Originali versija lieka pasiekiama Git istorijoje.
2. Neatkurti iš jo Microsoft valdomų laukų, planų, narystės datų, aprašymų, medijos ar produkto URL.
3. Neperrašyti dabartinių playtime / gameplay metadata / vertimų specializuotų šaltinių senomis reikšmėmis.
4. Niekur neatkurti fallback kaip runtime ar publikavimo šaltinio. Jei vėliau bus norima pašalinti inertinę kopiją iš SellAuth temos, tai turi būti atskiras aiškiai patvirtintas nuotolinio failo ištrynimo veiksmas.

**Auditas užbaigtas. Fallback pašalintas iš repozitorijos; audito santrauka ir specializuoti šaltiniai išsaugoti.**
