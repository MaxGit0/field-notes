# Optimiser report (2027-01-01)

Universe: every SEC-filing company that mentioned a need after its signal fired (not hand-picked). Returns: 12 months after entry, vs SPY over the same 12 months.

## Out-of-sample (walk-forward: each year chosen only with earlier data)

| Test year | Chosen rules | Picks | Median vs SPY | Beat SPY | All mentioners at signal | Dip+trend, no filter |
|---|---|---|---|---|---|---|
| 2023 | entry D15, cash flow > 0 | 60 | -15% | 35% | -9% (n=126) | -27% (n=105) |
| 2024 | entry D30, cash flow > 0 | 37 | -7% | 38% | -7% (n=172) | -5% (n=98) |
| 2025 | entry E, dilution ≤10%, cap > $300M | 89 | +18% | 63% | +13% (n=135) | +16% (n=137) |

**Pooled out-of-sample:** chosen rules n=186 median 12m +22%, vs SPY median -1% mean +14%, beat SPY 49%; all mentioners at signal n=433 median 12m +14%, vs SPY median -3% mean +9%, beat SPY 47%; dip+trend without filters n=340 median 12m +19%, vs SPY median -4% mean +16%, beat SPY 47%.

## Rules chosen on all data (used by the daily scan)

`entry D30, dilution ≤10%, cash flow > 0, 6m run-up ≤100%, cap > $1B` — n=116 median 12m +38%, vs SPY median +22% mean +47%, beat SPY 62%

## Top 15 configs on all data (stability check)

| Score | Rules | n | Median vs SPY | Beat SPY |
|---|---|---|---|---|
| 0.34 | entry D30, dilution ≤10%, cash flow > 0, 6m run-up ≤100%, cap > $1B | 116 | +22% | 62% |
| 0.33 | entry D30, dilution ≤10%, cash flow > 0, cap > $1B | 118 | +20% | 62% |
| 0.33 | entry D30, dilution ≤25%, cash flow > 0, 6m run-up ≤100%, cap > $1B | 118 | +20% | 61% |
| 0.31 | entry D30, dilution ≤25%, cash flow > 0, cap > $1B | 120 | +18% | 61% |
| 0.31 | entry D30, cash flow > 0, 6m run-up ≤100%, cap > $1B | 122 | +18% | 61% |
| 0.30 | entry D30, dilution ≤10%, cash flow > 0, 6m run-up ≤100%, cap > $300M | 127 | +18% | 61% |
| 0.29 | entry D30, cash flow > 0, cap > $1B | 124 | +16% | 60% |
| 0.27 | entry D30, dilution ≤25%, cash flow > 0, 6m run-up ≤100%, cap > $300M | 130 | +13% | 59% |
| 0.27 | entry D30, dilution ≤10%, cash flow > 0, cap > $300M | 132 | +13% | 60% |
| 0.26 | entry D30, cash flow > 0, 6m run-up ≤100%, cap > $300M | 135 | +12% | 59% |
| 0.26 | entry D30, dilution ≤25%, cash flow > 0, cap > $300M | 135 | +12% | 59% |
| 0.25 | entry D30, cash flow > 0, cap > $300M | 141 | +12% | 58% |
| 0.24 | entry D30, dilution ≤10%, 6m run-up ≤100%, cap > $1B | 145 | +10% | 57% |
| 0.24 | entry D30, dilution ≤10%, 6m run-up ≤100%, cap > $300M | 167 | +12% | 57% |
| 0.23 | entry D30, dilution ≤10%, cash flow > 0, 6m run-up ≤100% | 152 | +9% | 56% |

## Trades of the chosen rules (in-sample)

| Need | Stock | Entry | 12m | vs SPY |
|---|---|---|---|---|
| SMR components & forgings +driver | CCJ | 2022-02-07 | +32% | +38% |
| HBM / AI chip test +driver | EXTR | 2022-03-14 | +38% | +48% |
| HBM / AI chip test | DAL | 2022-05-02 | -17% | -19% |
| InP lasers & substrates +driver | KLAC | 2022-07-25 | +35% | +22% |
| Advanced packaging (CoWoS) | ADEA | 2022-10-17 | -19% | -33% |
| Counter-drone / drones | AXON | 2022-11-07 | +19% | +7% |
| AI optics, co-mention with AI | KEYS | 2022-11-14 | -23% | -38% |
| Chillers & heat rejection +driver | AMKR | 2022-11-14 | -6% | -21% |
| Advanced packaging (CoWoS) | KLAC | 2022-11-21 | +48% | +33% |
| Grid batteries (BESS) | ABBNY | 2022-12-12 | +47% | +23% |
| HBM / AI chip test | ASX | 2023-01-16 | +37% | +14% |
| Liquid cooling | DAN | 2023-01-16 | -20% | -44% |
| Advanced packaging (CoWoS) | ASML | 2023-01-23 | +31% | +9% |
| InP lasers & substrates +driver | AVGO | 2023-01-23 | +109% | +87% |
| HBM / AI chip test | STM | 2023-01-23 | -6% | -28% |
| HBM / AI chip test | VICR | 2023-01-30 | -46% | -67% |
| Liquid cooling +driver | DOV | 2023-01-30 | +1% | -21% |
| Advanced packaging (CoWoS) | TSM | 2023-02-06 | +42% | +18% |
| HBM / AI chip test | CSCO | 2023-02-13 | -2% | -26% |
| Liquid cooling +driver | NOK | 2023-04-03 | -26% | -54% |
| Launch capacity & space components | VSAT | 2023-04-03 | -51% | -80% |
| HV cables +driver | DOW | 2023-04-10 | +8% | -18% |
| HBM / AI chip test | MU | 2023-04-10 | +97% | +71% |
| Onsite / behind-the-meter power +driver | VALE | 2023-04-10 | -16% | -42% |
| HBM / AI chip test | IMOS | 2023-04-17 | +22% | -0% |
| HBM / AI chip test | AMKR | 2023-05-22 | +32% | +4% |
| Grid / transformers | TAC | 2023-06-05 | -26% | -52% |
| Cryogenics & dilution refrigerators | FORM | 2023-06-12 | +90% | +65% |
| Launch capacity & space components | GSK | 2023-06-19 | +16% | -12% |
| Edge AI compute & vision | EVO | 2023-06-19 | -62% | -89% |
| Drones & counter-drone | ESLT | 2023-06-19 | -13% | -40% |
| HBM / AI chip test +driver | CAE | 2023-06-26 | -17% | -41% |
| HBM / AI chip test | JBLU | 2023-06-26 | -31% | -56% |
| Liquid cooling | BABA | 2023-07-03 | -15% | -43% |
| Nuclear SMR / fuel | DNN | 2023-07-10 | +81% | +54% |
| Post-quantum cryptography +driver | BB | 2023-08-21 | -54% | -83% |
| Switchgear & breakers +driver | EDN | 2023-11-20 | +121% | +89% |
| Grid batteries (BESS) | GNRC | 2023-12-11 | +30% | +0% |
| Optical interconnect +driver | KEYS | 2024-01-29 | +15% | -9% |
| Generative AI (driver) | NICE | 2024-02-05 | -23% | -45% |
| Edge AI compute & vision | ADT | 2024-02-05 | +15% | -7% |
| Direct-to-device connectivity | NOK | 2024-05-20 | +43% | +32% |
| AI optics, co-mention with AI | TSEM | 2024-05-20 | +8% | -3% |
| Zirconium & fuel fabrication +driver | DRD | 2024-07-08 | +45% | +32% |
| Grid / transformers | ES | 2024-07-15 | +12% | -3% |
| Grid / transformers | HE | 2024-07-22 | -36% | -54% |
| TC bonders / hybrid bonding | ONTO | 2024-08-12 | -49% | -66% |
| Switchgear & breakers +driver | VRT | 2024-08-26 | +54% | +38% |
| HBM memory | MU | 2024-09-23 | +47% | +30% |
| SMR components & forgings | CCJ | 2024-09-30 | +63% | +44% |
| HBM memory | FORM | 2024-10-07 | -21% | -35% |
| Zirconium & fuel fabrication +driver | DNN | 2024-10-14 | +23% | +8% |
| Data center construction & electrical contractors +driver | AMBA | 2024-10-21 | +48% | +30% |
| Generative AI (driver) | HUBS | 2024-11-11 | -41% | -58% |
| Data center construction & electrical contractors +driver | ARLO | 2024-12-02 | +14% | -0% |
| HBM memory | TER | 2024-12-16 | +56% | +39% |
| Generative AI (driver) | ESTC | 2024-12-30 | -28% | -45% |
| Enrichment & HALEU | ICL | 2025-01-06 | +9% | -12% |
| TC bonders / hybrid bonding +driver | CAMT | 2025-01-13 | +41% | +24% |
| Peptide API manufacturing +driver | CVS | 2025-02-17 | +25% | +9% |
| Fill-finish & autoinjectors +driver | STVN | 2025-03-17 | -35% | -51% |
| Grid batteries (BESS) +driver | AGX | 2025-03-24 | +313% | +298% |
| Grid / transformers | NOW | 2025-04-21 | -52% | -83% |
| Data center construction & electrical contractors +driver | AVGO | 2025-04-21 | +122% | +90% |
| Switchgear & breakers +driver | FLEX | 2025-04-28 | +150% | +121% |
| Nuclear SMR / fuel | BWXT | 2025-04-28 | +93% | +65% |
| Grid batteries (BESS) +driver | SBSW | 2025-04-28 | +169% | +141% |
| Data center construction & electrical contractors +driver | CIEN | 2025-04-28 | +635% | +606% |
| Data center construction & electrical contractors +driver | MYRG | 2025-05-05 | +181% | +149% |
| Data center construction & electrical contractors +driver | ATEN | 2025-05-05 | +64% | +32% |
| TC bonders / hybrid bonding +driver | ADEA | 2025-05-05 | +124% | +92% |
| Data center construction & electrical contractors +driver | DY | 2025-05-12 | +124% | +99% |
| Data center construction & electrical contractors +driver | KEYS | 2025-05-12 | +111% | +85% |
| Optical interconnect +driver | LITE | 2025-05-12 | +1145% | +1119% |
| Generative AI (driver) | NVDA | 2025-05-12 | +66% | +41% |
| Data center construction & electrical contractors +driver | AEIS | 2025-05-12 | +174% | +149% |
| Data center construction & electrical contractors +driver | EXTR | 2025-05-12 | +52% | +26% |
| Data center construction & electrical contractors +driver | FN | 2025-05-19 | +206% | +175% |
| NAND/SSD, co-mention with AI | WDC | 2025-05-19 | +869% | +839% |
| Generative AI (driver) | TBLA | 2025-05-19 | +42% | +12% |
| HBM memory | LRCX | 2025-06-02 | +254% | +229% |
| SMR components & forgings | ATS | 2025-06-02 | -11% | -35% |
| Data center construction & electrical contractors +driver | SIMO | 2025-06-02 | +293% | +268% |
| Grid connection & transformers +driver | TAC | 2025-06-09 | +22% | -4% |
| Enterprise SSD / NAND / HDD +driver | ASX | 2025-06-16 | +315% | +288% |
| TC bonders / hybrid bonding +driver | NVMI | 2025-06-16 | +149% | +122% |
| Data center construction & electrical contractors +driver | WCC | 2025-06-16 | +107% | +80% |
| NAND/SSD, co-mention with AI | INTC | 2025-06-23 | +466% | +446% |
| HBM memory +driver | COHR | 2025-06-23 | +336% | +316% |
| Data center construction & electrical contractors +driver | ADI | 2025-06-23 | +65% | +46% |
| Data center construction & electrical contractors +driver | STM | 2025-06-23 | +140% | +120% |
| Data center construction & electrical contractors +driver | AYI | 2025-06-23 | +20% | -0% |
| HBM memory | SNPS | 2025-06-30 | -20% | -41% |
| Direct-to-device connectivity +driver | VSAT | 2025-06-30 | +410% | +390% |
| Optical interconnect +driver | TSEM | 2025-07-07 | +392% | +369% |
| Data center construction & electrical contractors +driver | AMD | 2025-08-04 | +180% | +157% |
| Data center construction & electrical contractors +driver | MOD | 2025-08-11 | +51% | +29% |
| HBM memory | ASML | 2025-08-18 | +135% | +115% |
| Onsite / behind-the-meter power +driver | BHP | 2025-08-25 | +74% | +53% |
| TC bonders / hybrid bonding +driver | UMC | 2025-09-15 | +251% | +235% |
| Switchgear & breakers +driver | POWL | 2025-09-15 | +86% | +70% |
| Data center construction & electrical contractors +driver | AMKR | 2025-09-22 | +86% | +68% |
| HBM memory +driver | AMAT | 2025-09-22 | +139% | +121% |
| Data center construction & electrical contractors +driver | NTAP | 2025-09-22 | +71% | +53% |
| HBM memory | VECO | 2025-09-29 | +82% | +65% |
| Data center construction & electrical contractors +driver | MCHP | 2025-09-29 | +25% | +9% |
| Peptide API manufacturing +driver | LLY | 2025-10-06 | +42% | +22% |
| Data center construction & electrical contractors +driver | VICR | 2025-10-13 | +233% | +217% |
| Generative AI (driver) | EIX | 2025-11-10 | +8% | -5% |
| Peptide API manufacturing +driver | AHCO | 2025-11-24 | -21% | -29% |
| TC bonders / hybrid bonding +driver | KLIC | 2025-12-01 | +26% | +19% |
| Munitions & energetics +driver | AMR | 2025-12-01 | -22% | -30% |
| Switchgear & breakers +driver | RRX | 2025-12-01 | +14% | +7% |
| HBM memory | ONTO | 2025-12-15 | +20% | +12% |
| HBM memory | UCTT | 2025-12-22 | +38% | +30% |
| Generative AI (driver) | INFY | 2025-12-22 | -35% | -44% |
