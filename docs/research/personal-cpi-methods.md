# Personal CPI — method

Personal CPI estimates *your* year-on-year inflation and puts it beside
Finland's official CPI (Statistics Finland). It is not a substitute for the
national index: it reweights official sub-indices to your spending and, when
receipts are dense enough, replaces the grocery sub-index with prices from
your own till lines.

Views are framed on the **last completed calendar month** (the same convention
as Trends / Dashboard cards that refuse a half-finished month). Statistics
Finland often lags a month; when the official figure for that month is not in
the cache yet, Finland's YoY shows as unavailable rather than shifting `as_of`.

The Trends chart marks months that have a native receipt (or category-spend)
observation as points. Empty months are omitted from the personal series;
`spanGaps` draws a **dashed** bridge across a gap so a carried price change is
visible without inventing a monthly path. A product that only appears in the
new month does not move a Laspeyres link (no previous-period weight).

## Two layers

### 1. Grocery layer (receipts)

Each receipt line becomes a unit-price observation:

- Prefer an explicit quantity in kg / l / pcs when the receipt (or the name)
  carries one, so a 400 g pack at the same shelf price as last year's 500 g
  pack reads as a price rise.
- Otherwise fall back to price per piece (`total_price / quantity`, or the
  stored `unit_price`).
- **Split bills:** the linked transaction's `amount / original_amount` scales
  the *expenditure weight* only. The unit price stays the till price — the
  market did not discount because you split the bill.

Product identity across stores and OCR noise uses normalised names (lowercase,
strip size tokens and punctuation) plus `difflib` ≥ 0.86, the same family of
threshold the merchant-rule matcher uses. Matches are scoped within a loose
brand/token overlap so "Barilla Spaghetti 500g" joins "BARILLA SPAG. 400G"
without swallowing every pasta.

### 2. Category layer (bank categories × official sub-indices)

Every expense category maps to a Statistics Finland COICOP code (editable in
Settings via the API). Categories with zero spend in the weight window drop
out on their own — petrol falls away for an EV driver. Groceries are omitted
from this layer when the receipt layer is active, so they are not double-counted.

Official point figures come from StatFin PxWeb table
`StatFin/khi/15b5.px` (CPI 2025=100), cached in SQLite. The app refreshes when
the cache is older than a day (or on demand) and otherwise answers offline from
cache.

Default mapping (Balance category → COICOP):

| Category | COICOP | Notes |
|----------|--------|-------|
| Groceries | 01 | Food and non-alcoholic beverages |
| Restaurant / Lunch / Going out | 1111 | Restaurants, cafés |
| Rent / Condo fees | 0411 | Actual rent for main residence |
| Utilities | 0451 | Electricity (dominant Finnish utility bill) |
| Telecom | 0832 | Mobile communication services |
| Insurance | 121 | Insurance |
| Public transportation | 073 | Passenger transport services |
| Gas | 0722 | Fuels — drops out with zero spend |
| Car charging | 0451 | Treated as electricity |
| Car maintenance / parking / payment | 0723 / 0724 / 0711 | Operation / services / cars |
| Clothing | 03 | Clothing and footwear |
| Medical | 06 | Health |
| Entertainment / Exercise / Travel | 09 / 09 / 0733 | Recreation / air transport |
| Home maintenance | 043 | Dwelling maintenance |
| Electronics | 081 | ICT equipment |
| Dog / Gifts / Other / Work / Debt / Investments | 13 / SSS | Residual or headline CPI |

## Index formula — chained Laspeyres

Month-to-month link for a layer:

\[
L_{t-1,t} = \frac{\sum_i w_{i,t-1}\,(p_{i,t}/p_{i,t-1})}{\sum_i w_{i,t-1}}
\]

over items present in both months with positive previous-period weight
\(w_{i,t-1}\). The chain multiplies links; year-on-year is the ratio of the
chained index twelve months apart.

**Why Laspeyres (chained), not Törnqvist.** Receipt baskets turn over hard —
items appear for a month and vanish. A chained Laspeyres only needs the
previous month's weights and tolerates entry/exit by skipping non-overlaps.
Törnqvist wants current *and* previous weights and a geometric mean; with thin
personal data the extra period's weights are noisy and the geometric mean
amplifies zeros. National CPIs themselves are Laspeyres-family for the same
practical reason. We reweight every month (chain) so the basket is not stuck
on day one.

Category-layer links use the same formula with \(p\) = official COICOP point
figures and \(w\) = your spend in that category in the previous month.

## Combining layers

Let \(s_g\) be grocery's share of expense in the weight month and \(L^g\),
\(L^c\) the grocery and category link relatives. The personal link is

\[
L = s_g\,L^g + (1-s_g)\,L^c
\]

when the grocery layer is **sufficient**; otherwise \(L = L^c\) with groceries
folded into the category map (COICOP 01).

**Sufficiency** (honest fallback): at least 8 receipts spanning 3 distinct
months, and at least 5 product pairs overlapping the YoY comparison window.
The UI always names the basis ("based on N receipts over M months" / "category
prices only — not enough receipt history yet").

## What this is not

- Not hedonic quality adjustment.
- Not a scanner-data multilateral index (GEKS / CCDI).
- Not tax-aware and not imputed rent for owner-occupiers (Rent category only
  when you actually pay rent).
- Contributions are approximate Laspeyres attributions, rounded for display.
