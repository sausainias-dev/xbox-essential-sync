# Xbox katalogo techninis perdavimas (LT)

Šis dokumentas skirtas tęsti darbą kitame pokalbyje. Pagrindinis kodas: `sausainias-dev/xbox-essential-sync`, PR #14, šaka `feat/microsoft-details-dlc-gamepass`.

## Trumpa architektūra

Naršyklė **nekviečia Microsoft API ir neskaito GitHub raw failų**. Ji skaito tik SellAuth temos publikuotus JSON ir JS/CSS assetus. Microsoft sinchronizacija vyksta GitHub Actions serveryje.

```text
Microsoft Game Pass / Store API
        |
        v
microsoft_catalog.py       -> produktai, planai, Game vs Durable, DLC
        |
        v
microsoft_compat.py        -> normalizuoti Microsoft faktai ir medija
        |
        v
local_catalogue.py         -> nuolatinė DB + atskiri vietiniai domenai
        |
        v
microsoft_sync.py          -> validacija -> sugeneruoti katalogo feed'ai
        |
        v
GitHub Actions             -> testai -> SellAuth temos kopijos paruošimas
        |
        v
SellAuth theme 257033      -> naršyklė skaito publikuotus assetus
```

## Kas yra autoritetingas duomenų šaltinis

- Microsoft API: Product ID, pavadinimas, Store URL, Game Pass planai ir jų datos, naujo / išeinančio žaidimo būsena, Microsoft aprašymas nustatytai sinchronizavimo kalbai, kūrėjas, leidėjas, žanrai, platformos, viršeliai, hero/titled-hero, galerija, screenshots, anonsai, diegimo dydis ir amžiaus reitingas.
- `data/catalogue.local.json`: patvari sujungta DB. Laiko aktyvius ir nebeprieinamus žaidimus, DLC bei ne žaidimų produktus. Tai nėra atskirų vietinių domenų redagavimo šaltinis.
- `data/editorial/xbox-catalogue-playtime.json`: žaidimo trukmės įverčiai ir šaltinių/provenance duomenys.
- `data/editorial/xbox-catalogue-local-metadata.json`: `game_modes` ir `game_style`.
- `data/editorial/xbox-game-pass-ultimate-*-descriptions.json`: lokalizuoti aprašymai ir jų šaltiniai. Microsoft aprašymas laimi sinchronizavimo kalboje.
- `data/editorial/xbox-catalogue-dlc-index.json`: tik papildomi DLC metaduomenys / ryšio su baziniu žaidimu užuominos. Šis failas negali sukurti DLC ar Game Pass narystės.
- `xbox-essential.json`, Upcoming feed'ai, `xbox-catalogue-gamepass-dlc.json`: sugeneruoti išvesties failai, ne atsarginės DB kopijos.

## Svarbiausios taisyklės

1. Microsoft Product ID yra pagrindinis tapatybės raktas.
2. Vietiniai šaltiniai jungiami pagal Product ID; be jo leidžiamas tik unikalus tikslus normalizuoto pavadinimo + metų atitikmuo. Dviprasmiški įrašai praleidžiami, ne spėjami.
3. Microsoft laukai atnaujinami iš API; tuščias naujas API laukas išvalo seną Microsoft lauką. Senas fallback negali jo atkurti.
4. Žaidimas, kurio Microsoft snapshot'e nebėra, DB neištrinamas — pažymimas nebeprieinamu.
5. Game Pass DLC: tik Microsoft `ProductType=Durable` ir tik jei Product ID yra aktyviame Essential, PC, Premium arba Ultimate sąraše. Vien EA Play / Ubisoft narystės neužtenka.
6. DLC laikomas atskirai nuo įprastų žaidimų. DLC ryšys su baziniu žaidimu rodomas tik esant aiškiam Microsoft ryšiui arba patvirtintam unikaliam ryšiui.
7. Nėra pilno katalogo kopijų kiekvieno deploy metu; rollback atliekamas per Git istoriją.

## UI ir SellAuth

`scripts/patch_catalogue_ui.py` pritaiko vieningą filtrų sistemą ir žaidimo korteles / modalą SellAuth temos JS/CSS:
- vienas daugiareikšmių filtrų skydelis: planas, metai, platformos, žanrai, režimai, trukmė, dydis, amžiaus reitingas; seni atskiri platformos ir trukmės select'ai paslėpti;
- ARBA tos pačios filtro grupės viduje, IR tarp skirtingų grupių;
- aktyvūs filtrų žetonai, išvalymas, URL parametrai ir mobilus valdymas;
- Microsoft screenshots miniatiūros ir video peržiūros žymos žaidimų kortelėse; kortelės rodo Microsoft diegimo dydį bei amžiaus lentą / reitingą / amžių;
- modalas turi pilną Microsoft galeriją, screenshots, lightbox ir anonsų atkūrimą;
- modalas su dydžiu, reitingu, DLC ir patvirtintais ryšiais.

`scripts/prepare_sellauth_theme.py` veikia su **šviežiai parsisiųsta temos kopija**, pritaiko patch'ą, paruošia assetus ir manifest/checksum. Deploy workflow turi išsaugoti esamą temos ID **257033** ir reikalauja sėkmingo push patvirtinimo bei nulio ištrintų nuotolinių failų.

## Seno fallback auditas

`data/editorial/xbox-catalogue-fallback.json` audituotas ir pašalintas iš aktyvios šakos. Jame buvo 690 eilučių ir nė vieno Microsoft Product ID. Jo Microsoft priklausantys laukai buvo pasenę; vietiniai playtime, režimų/stiliaus ir LT/EN tekstai sutikrinti su dabartiniais specializuotais šaltiniais. Iš jo nieko papildomai migruoti nereikia. Audito ataskaita palikta: `docs/xbox-catalogue-fallback-audit.md`. Originalus failas išlieka pasiekiamas Git istorijoje, bet neturi būti atkuriamas runtime ar SellAuth.

## Patikros ir būsena

- PR #14: https://github.com/sausainias-dev/xbox-essential-sync/pull/14
- Šaka: `feat/microsoft-details-dlc-gamepass`
- SellAuth shop ID: `197741`; aktyvios temos ID: `257033`.
- CI #238 sėkmingai patvirtino dabartinį kortelių ir filtrų pakeitimą: unit testai, Microsoft sinchronizavimas ir validacija, laikinos temos paruošimas, desktop + 390×844 mobile E2E. Testas patikrino 8 filtrų grupes, kad nebūtų dubliuojamų platformos / trukmės select'ų, „33 Immortals“ nuotraukų ir video peržiūrą kortelėje, dydį 3.8 GB, reitingą ESRB Teen · 13+, modalą su 10 galerijos vaizdų ir vienu video; mobilioji touch seka praėjo.
- CI #238 run ID: `51817265634`; tikrintas SHA: `7c7e0b621146257cd5549991ccbf07f24767368d`. Naujesni README / docs atnaujinimai po šio run neturėtų keisti vykdymo kodo, tačiau prieš merge vis tiek patikrinti dabartinį PR head ir jo paties CI būseną.
- PR dar nesujungtas; gyva SellAuth tema dar nepakeista. E2E vykdomas laikinoje atsisiųstoje kopijoje, ne gyvoje temoje.
- Prieš merge: palyginti PR su naujausiu `main` (šaka buvo vienu commit'u atsilikusi), patikrinti paskutinio CI sėkmę, PR diff ir workflow.
- Po merge: paleisti GitHub Actions workflow **Subli.one local Xbox catalogue sync and SellAuth publish** ant `main`, sąmoningai nustatant `publish_sellauth=true`. Prieš tai workflow turi parsisiųsti esamą temą 257033; po push patikrinti, kad temos ID liko tas pats, push patvirtintas ir deleted files = 0.
- Jei nėra aiškaus publish patvirtinimo arba trūksta SellAuth API credentials, sustoti — jokio deploy.

## Kito darbo pradžios seka

1. Perskaityti šį failą, `README.md`, `docs/data-source-ownership.md` ir `docs/xbox-catalogue-fallback-audit.md`.
2. Gauti dabartinį PR #14 head SHA ir naujausio CI run būseną; nesiremti senais SHA.
3. Patikrinti, ar `main` nepasistūmėjo; jei reikia, saugiai atnaujinti PR šaką ir pakartoti CI.
4. Peržiūrėti visą PR diff, sujungti tik kai paskutinis CI žalias.
5. Tik po merge ir aiškaus leidimo atlikti SellAuth deploy į temą 257033.
