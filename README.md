# utility-spend-bands

Peer bands for NYC building utility use, built from the city's public Local Law 84 benchmarking data, plus a small invoice audit that checks a property's water, electric, and gas bills against those bands.

## Why this exists

[IronLedger](https://ironledger.ai) (YC Summer 2025, New York City) builds AI agents for real estate accounting, starting with accounts payable. Its site says it captures and codes receipts and invoices, posts entries and property billbacks into systems like Yardi, Entrata, and AppFolio, and aims to cut expense and invoice spend by about 1% ([ironledger.ai](https://ironledger.ai), [YC profile](https://www.ycombinator.com/companies/ironledger-ai)).

Utility bills are one of the largest recurring invoice lines a property manager pays, and they are hard to sanity check one invoice at a time. A $11K water bill looks normal unless you know what a building of that size, type, and age usually uses. This repo gives an AP agent that missing reference point from public data, and shows the kinds of checks it could run as invoices come in.

## What I built

1. `src/fetch.py` pulls NYC LL84 benchmarking data (NYC Open Data dataset [5zyy-y8am](https://data.cityofnewyork.us/Environment/NYC-Building-Energy-and-Water-Data-Disclosure-for-/5zyy-y8am)) for report years 2024 and 2025. That is 82,106 rows, one per building per year, for NYC properties over 25,000 sq ft.
2. `src/bands.py` cleans it and builds peer bands (p10, p25, p50, p75, p90) per square foot for three metrics.
   - Grid electricity, kWh per sq ft per year
   - Gas, #2 oil, and district steam, kBtu per sq ft per year
   - Water, gallons per sq ft per year
   Peer group = property type x size bucket (25-50k, 50-100k, 100-250k, 250k+ sq ft) x construction era (pre-1940, 1940-1979, 1980-2004, 2005+). Groups with fewer than 30 clean buildings fall back to type x size, then type. Rows are dropped when the city's file marks them as default or estimated values, when water is not metered for the whole property, or when the intensity is outside a plausibility range (see `BOUNDS`).
3. `src/findings.py` measures how wide the bands are and whether a building's position is stable from one year to the next.
4. `src/audit.py` takes a property profile and a list of invoices and returns flags.
   - `DUPLICATE_INVOICE` same utility, period, usage, and amount twice
   - `USAGE_SPIKE` a month above 2x the median of the other months (water and electric only, since NYC gas is mostly heat and is seasonal by design)
   - `RATE_OUTLIER` implied $ per unit more than 25% off the property's own median rate
   - `ABOVE_PEER_P90` / `BELOW_PEER_P10` annualized use outside the peer band, with the dollar gap to the peer median at the property's own rate
   - `MISSING_MONTHS` fewer than 12 billing periods

Outputs in `out/` are all aggregates. No building IDs, addresses, or per-building scores are written anywhere in the repo, and the raw pull in `data/` is gitignored.

## Results (report year 2025 unless noted)

**Data quality.** Of 43,016 rows in report year 2025, 11,528 are flagged by the city as using default values and 9,089 are under 25,000 sq ft or missing floor area. For electricity, 10,687 of the 30,543 rows that report it are estimated or could not be checked. After cleaning, 15,250 rows are usable for electricity, 14,965 for heating fuel, and 11,039 for water (`out/data_quality.json`). Anyone using LL84 as a benchmark needs this filter, since raw percentiles mix real meter reads with placeholders.

**The bands are wide.** For multifamily housing (the type with the most buildings), the ratio of p90 to p10 within the same size and era cell has a median of 2.5x for electricity, 5.8x for heating fuel, and 4.2x for water (16 cells each). Overall multifamily water runs from 22 gallons per sq ft at p10 to 119 at p90, with a median of 51 (8,517 buildings). Office water is wider still, at 6.7x within cell.

**A building's position is sticky.** Of the 4,925 to 6,560 multifamily buildings with clean data in both 2024 and 2025 (depending on the metric), the year-over-year Spearman rank correlation within peer cells is 0.93 for water, 0.93 for electricity, and 0.82 for heating fuel. 80% of buildings in the top water decile in 2024 were still in the top decile in 2025, and 96% were still above p75. Only 0.12% of buildings below their cell median in 2024 jumped to the top water decile in 2025. So a high band position is mostly a standing condition of the building, not one bad year, which is what makes it worth an AP flag.

**What the gap is worth.** 857 multifamily buildings sat above their cell's p90 for water in 2025. Pricing the gallons above their cell median at NYC's FY2027 combined water and sewer rate ($5.35 per 100 cu ft for water, sewer at 159% of water, so $13.86 per 100 cu ft or $18.52 per 1,000 gallons, per [NYC DEP](https://www.nyc.gov/site/dep/pay-my-bills/how-we-bill-you.page) and [NYC Water Board](https://www.nyc.gov/assets/nycwaterboard/downloads/pdf/rates/fy2027_rates.pdf)), the median flagged building pays about $96K a year more than a typical peer (interquartile range $69K to $150K), with a median size of 54,900 sq ft. That is a gap to the peer median, not proven waste. Unit density, laundry, and pools are not in the data.

**Sample run.** `samples/sample_property.json` is a SYNTHETIC 60,000 sq ft pre-1940 walk-up with 12 months of made-up water, electric, and gas invoices (not a real building). The audit (`out/sample_audit.json`) caught the planted duplicate water bill ($11,116), the planted August leak month (2.95x the other months, about $22K above a typical month), and the planted November rate error (1.4x the property's median rate, $4,613), placed annual water at 142 gallons per sq ft vs a peer p90 of 117 (1,535 peers), and flagged one missing gas month. It did not flag normal winter gas peaks.

## How to run

```
pip install -r requirements.txt
python3 src/fetch.py            # about 1 minute, writes data/ll84_raw.csv
python3 src/bands.py            # writes out/peer_bands_2025.csv and out/data_quality.json
cd src && python3 findings.py   # writes out/findings.json
python3 audit.py ../samples/sample_property.json
cd .. && python3 -m pytest -q tests
```

## How it could plug into an AP agent

Once an invoice is coded to a utility GL line, the agent already has the property, the period, the usage, and the amount. The audit needs only floor area, type, and year built from the property record. The duplicate, spike, and rate checks run on the property's own history, so they work anywhere. The peer band check is NYC-specific as built, but the same method works with other city benchmarking datasets (Boston, Chicago, DC, Philadelphia, Seattle, and others publish similar disclosure data).

## Limits

- LL84 covers buildings over 25,000 sq ft. Smaller properties get no peer band.
- Per square foot is the only normalizer. LL84 has unit counts for multifamily, but the field naming in the open data export is ambiguous, so I did not use it.
- Multifamily electricity in LL84 can include tenant meters or only common areas depending on how the owner aggregated, which widens the electric bands.
- Fuel is summed as gas + #2 oil + district steam. Other fuels (#4, #6 oil, propane) are left out.
- Rates for electric and gas in the sample are placeholders. The real checks use each property's own billed rate, not a tariff table.
- Thresholds (2x spike, 25% rate deviation, p10/p90) are reasonable defaults, not tuned on real invoice data.

## Data and license

NYC LL84 data is published by the City of New York on NYC Open Data under the city's open data terms, which allow free reuse. This repo ships only derived aggregates. Code is MIT licensed.
