# Sable Grill & Bar: from messy Excel books to an Azure data pipeline

A small seafood grill and bar in Cameroon keeps its records in two Excel workbooks. They are full of
typing errors, moving columns and cash that does not add up. This project turns them into a tested star
schema, finds the irregularities automatically, and processes each new month when a file lands in storage.

**Stack:** Python · Azure Data Lake Storage Gen2 · Azure Functions · Azure SQL Database · Power BI · Bicep ·
GitHub Actions (OpenID Connect)

> The data is real but anonymised: the business is renamed, staff names are replaced and all money
> amounts are scaled by an undisclosed factor. Ratios, quantities and dates are unchanged.

## What the data says

![Four findings from the gold tables](docs/img/findings.png)

| Finding | Evidence |
|---|---|
| **The bar's profit was overstated by 5.6%** | The weekly summaries add up to 9.47 M net profit; recalculated with stock valued at cost it is 8.97 M. Two weeks explain nearly all of it: one in February with purchases missing from the C.O.G.S., and one in December where the closing stock was typed in place of the C.O.G.S. |
| **The bar sells a third fewer bottles, for the same gross profit** | Most beer prices went up around the end of June. Bottles per week fell from 1,482 to 1,014 (-32%), gross margin rose from 18% to 24%, and weekly gross profit is about the same (-3%). Volume was already falling in May and June, so the price rise is not the only cause. |
| **The grill lives on weekends** | Saturday and Sunday bring 51% of sales. An average Sunday earns 2.7 times a Tuesday. |
| **The grill's spring profit is not real** | Fish normally costs about 58% of sales. In April and May it is 40% and 28%: purchases are probably missing from the book. From June on, the operating margin is 15%, before staff payments. |
| **Cash changes overnight** | Opening cash differs from the previous closing on 34 of the 192 days that can be checked, 497,520 in total. |
| **Impossible sales counted as income** | On five stock lines the closing count was higher than everything available, and a reversed formula turned the negative sale into a positive one. |

March has four days of grill records, and one bar week (27 October to 1 November) has no stock sheet, so
totals for the year are incomplete.

## How it works

```mermaid
flowchart LR
    X["Excel workbook<br/>legacy books or clean template"] --> R
    subgraph lake["Data Lake Storage Gen2"]
        R[("raw")]
        S[("curated / silver<br/>long tables, by month")]
        G[("curated / gold<br/>star schema + KPIs")]
    end
    R -- "Event Grid" --> F["Azure Function<br/>Python"]
    F -- "parse" --> S
    S -- "check and model" --> G
    G -- "one transaction" --> Q[("Azure SQL<br/>serverless, free offer")]
    Q --> P["Power BI"]
    B["Bicep"] -. "creates" .-> lake
    A["GitHub Actions<br/>OIDC, no passwords"] -. "tests and deploys" .-> F
```

| Layer | Content |
|---|---|
| **raw** | The workbook as received |
| **silver** | One row per line of the books, with the sheet and cell it came from, split by section and month |
| **gold** | 5 dimensions, 7 fact tables and 2 KPI tables, rebuilt from all of silver |

Loading a file replaces only the months it contains. Dropping the same file twice changes nothing, and a
correction for one month leaves the others alone.

## Reading books that were made for people

The parsers find columns by their headings and days by their dates, never by position.

- **Grill** ([`grill_legacy.py`](src/sable/parsers/grill_legacy.py)): a small state machine walks down each
  day and separates sales, cash lines, itemised expenses and reconciliation notes. Subtotals without a label
  are recognised because they equal what has been added up so far.
- **Bar** ([`bar_legacy.py`](src/sable/parsers/bar_legacy.py)): eleven months with changing columns, a wine
  table that appears and disappears, and a purchase ledger squeezed between the stock columns. Weeks have no
  dates, so they are dated from the deliveries inside them and by counting back from their neighbours.
- **Spelling** ([`vocab.py`](src/sable/vocab.py)): `COVINA`, `COVINNA`, `CORVINA` and `BAR FISH` are one
  product. Unknown labels are kept and reported, never dropped.
- **Clean template** ([`monthly_template.xlsx`](data/samples/monthly_template.xlsx)): one tidy table per
  sheet with drop-down lists, for the months to come. It feeds the same tables, and a test re-enters
  September through it to prove that the numbers agree.

### Data-quality rules

31 rules produce 247 findings, each with a severity, an explanation and the cell to look at:

| Area | Examples |
|---|---|
| Dates | wrong year or month, a date used twice, a date stored as text, missing days and weeks |
| Cash | opening vs previous closing, closing vs calculated, negative balances, large handovers entered as expenses |
| Expenses | deducted vs listed, no list, no amount, fish cost out of line with sales |
| Stock | opening vs previous closing, negative sales or purchases, lines that do not add up |
| Summaries | typed revenue, C.O.G.S. and profit vs recalculated, purchase cost out of line |
| Prices | changes from one week to the next, missing prices |

### A note on the bar's C.O.G.S.

The owner calculates `opening stock + purchases - closing stock`. The pipeline reproduces the typed figure in
22 of the 29 weeks that have a purchase ledger, which confirms the formula. But stock is counted at *selling*
price and purchases at *cost*, so whenever the stock grows or shrinks, profit moves with it. The recalculated
version values stock at cost, using the ratio of the nearest weeks. Before May there is no ledger, so
purchases are read back from the typed C.O.G.S. These months are less certain, and the column
`purchases_source` says which weeks are affected.

## Run it on your computer

Python 3.11 or later. No Azure account needed.

```bash
pip install -e ".[dev]"
sable run data/raw/grill_2026.xlsx data/raw/bar_2026.xlsx --out build --csv
pytest
```

Gold lands in `build/gold` (Parquet) and `build/csv`. Monthly sales of the grill and the typed totals of the
bar are checked against figures counted by a separate script that shares no code with the parsers.

**Power BI:** open [`powerbi/Sable.pbip`](powerbi) in Power BI Desktop and set the parameter `CsvFolder` to
the full path of your `build\csv` folder. After deployment, set `DataSource` to `SQL` and fill in `Server`.

## Deploy to Azure

You need an Azure subscription, the Azure CLI, the GitHub CLI and this repository under your account.

1. **Set up sign-in, once.** `./scripts/bootstrap.sh <owner>/<repo>` creates a resource group and an identity
   that only this repository's `azure` environment can use. It stores identifiers, not secrets.
2. **Optional:** add the repository variables `BUDGET_EMAIL` (alert at 50% of a small monthly budget) and
   `CLIENT_IP` (your address, for Power BI Desktop).
3. **Preview.** Run *Actions > Deploy* with "Only show what would change" ticked.
4. **Deploy.** Run it again with the box cleared. It creates the resources, the database schema and the
   access rights, publishes the function and connects the storage events.
5. **Load.** Upload a workbook to the `raw` container:
   ```bash
   az storage blob upload-batch --account-name <lake> --destination raw --source data/raw --auth-mode login
   ```

A file that cannot be read is explained in `curated/rejected/<name>.txt`. To remove everything:
`az group delete --name rg-sable`.

**Cost.** The design stays inside free allowances where they exist: the SQL free offer is set to pause, not
to bill, when its monthly allowance runs out, the function runs only when a file arrives, and logs are
capped. Storage and occasional extras can still cost a little, so use the budget alert. A budget warns; it
does not stop spending.

**Security.** There are no passwords or storage keys. The function has its own identity, can read and write
gold but cannot change tables, and SQL accepts Microsoft Entra sign-ins only. The SQL firewall lets in
services hosted in Azure, which is wider than a private network would allow; that was left out to avoid its
cost.

## Repository

```
data/raw            the two anonymised workbooks
data/samples        clean template, empty and filled in
src/sable           parsers, quality rules, gold model, storage, SQL loader, command line
function_app        Azure Functions entry point
sql                 tables, views, access rights
infra               Bicep
powerbi             semantic model (TMDL) and report (PBIR), as text
tests               unit tests on tiny sheets, reconciliation on the real ones
```

## Status

- [x] Pipeline, rules and gold tables tested on the two workbooks
- [x] SQL scripts run and loaded in DuckDB after translation from T-SQL
- [x] Bicep types and the Power BI report checked against Microsoft's published schemas, semantic model linted
- [ ] First deployment to Azure
- [ ] Report opened and reviewed in Power BI Desktop
