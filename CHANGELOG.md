# Changelog

## Unreleased

## 1.29.3

PDF receipt text honours `/MacRomanEncoding` (and WinAnsi), so Finnish letters like ä/ö land correctly and YHTEENSÄ totals parse again. Existing rows that still hold the old C1-control mojibake are re-parsed from the stored OCR (or the original PDF when present).

Till chrome dates: a K-register line's trailing `d.m.yyyy` wins over the HH.MM time beside it, and that chrome is no longer treated as a product line.

Manual "Find transaction…" picker: fits the viewport with a fixed header/footer and a scrollable list, search (focused on open), ±14-day and same-amount filters, closest-date then store-similarity ordering, and arrow/Enter/Esc — clicking a row links and refreshes the list and badge.

## 1.29.2

Receipts sidebar badge: counts existing unlinked receipts only, and clears immediately after delete, link or unlink (and after inbox imports).

Personal CPI: Finland's comparison uses the latest Statistics Finland month on or before the card's month, labeled when StatFin has not published that month yet.

Send to Balance: sharing the same file again after its receipt was deleted imports it again, instead of skipping it as a duplicate.

Deleting a linked transaction (or undoing the import that created it) unlinks the receipt so it can be matched again. The transaction edit modal closes after delete, and the Receipts badge refreshes.

Merchant-rule hit counts scan unique store names instead of every transaction once per rule, so Settings and start-up stay quick on a full history.

## 1.29.1

iPhone inbox fixes: watch the Shortcuts iCloud Documents `Balance Inbox` (where Save File actually writes) as well as CloudDocs; PDF receipts no longer crash the packaged app (`kCGPDFMediaBox` + Flate text extraction); failed inbox files retry after an update or via **Retry failed**; Set up the Shortcut installs as **Send to Balance** (not `.signed`).

## 1.29.0

Personal CPI: Dashboard and Trends show your own year-on-year inflation beside Finland's official CPI. When grocery receipts are dense enough, till unit prices drive the grocery part (pack-size changes included); otherwise Balance reweights Statistics Finland sub-indices to your category spending. Balance AI can answer the same figures.

Receipt originals: every photo, PDF or CSV is kept on this Mac, so opening a receipt shows a preview of the original, Save original… exports a copy, and Show in Finder reveals the file. Identical files are stored once. Deleting a receipt removes its file when nothing else points at it. Older receipts are re-linked when the bytes still exist; otherwise the detail says Original not saved. Settings → Receipt originals shows the folder and how much space it uses.

## 1.28.0

Receipts from iPhone: an opt-in setting watches a Balance Inbox folder in iCloud Drive. One-click **Set up the Shortcut** signs the bundled recipe on the Mac (`shortcuts sign`) and opens Shortcuts’ Add Shortcut sheet; it syncs to the iPhone over iCloud. Manual build / sign steps stay as a collapsed fallback. Share-sheet photos and PDFs land in the inbox; Balance OCR-matches them on this Mac, skips duplicates and half-synced placeholders, and badges Receipts when a charge needs a pick. AirDrop / Open With Balance feed the same pipeline. Manual import on the Receipts page is unchanged.

## 1.27.0

Receipts: a new sidebar page to add one grocery receipt at a time (photo, PDF or CSV). On macOS, Apple Vision OCR stays on-device; Balance AI (or a Finnish grocery heuristic when the model is off) turns the text into line items. Receipts match bank charges by amount and date (±3 days), auto-link when exactly one fits, and can be linked or unlinked by hand. Opening a transaction shows its receipt lines. Balance AI can answer product questions like "how much on pasta?".

## 1.26.0

One keystroke hides every euro amount for screen-sharing. Press ⇧⌘P (or Ctrl+Shift+P) from anywhere, or use the Privacy control in the sidebar footer beside Dark mode. Amounts blur across the app — charts included — while dates, categories, percentages and navigation stay readable. The choice persists and is applied before the first paint, so a reload never flashes the figures.

## 1.25.1

The Subscriptions tab opens faster. List, calendar, month switches and history now share one recurring-detection cache (with single-flight locking), so detection runs once instead of up to three times per open. Balance also warms that cache in the background when it launches, without blocking startup.

## 1.25.0

The in-app updater no longer hides behind the loading overlay, leaves Settings stuck on checking, or ignores the sidebar pill. Cancelling an update no longer claims the new version is installed. Checking, downloading and preparing each have their own phase, with progress in the update card and inline in Settings.

Subscriptions is its own sidebar tab again, between Trends and Reports, with the `#subscriptions` deep link and shortcuts updated to ⌘1–9.

On Import review, Enter steps through rows. On an uncategorised row it opens the category picker; Shift+Enter opens it on any row. Keycap hints beside the active chip match Ask Balance AI.

## 1.24.1

A small visual polish pass. Curved line charts across Trends, Net Worth, Portfolio and Planning now stay between your real monthly figures instead of overshooting into false peaks. Nested corners inside Balance AI and import cards match their outer padding, sidebar icons stay on one vertical line, and summary card amounts line up cleanly even when labels wrap.

## 1.24.0

You can now give Balance AI standing context about your finances — why your salary dipped in a certain month, or how specific expenses work — and it remembers that on future questions. Everything stays on your Mac in a plain Markdown file (`ai_memory.md`) beside your database. Open the Memory button in Balance AI to view or edit it, or tell Balance AI to remember something in chat and confirm with the Save to memory card before anything is written.

## 1.23.0

Subscriptions under Trends opens as a calendar. It shows the full month of your latest import, with three cards above it for that month's total, the yearly run rate, and the category that costs the most. Filter by category, and a side list shows that month's charges. Click one for a detail panel where you can hide it or move it to another group. List view keeps the full recurring table you already had.

Behind the calendar, recognition is sharper. Status and history follow your latest imported month rather than today's date, so a statement you import once a month is no longer marked overdue simply because today has moved on. Yearly subscriptions are found. Spotify, Apple and Amazon descriptions that used to scatter across the list now group together, and separate Apple subscriptions that share one descriptor are split by amount.

## 1.22.0

When a new version is available, the sidebar pill, the Settings dot and Check for updates open one card in Balance's own style. It shows the new version, the version you have, and the release notes when there are any. The download shows its progress, then the card says Ready to install, with Install and relaunch. If you are offline, the same card offers Try again. Automatic download and install still works.

This update itself still arrives through the old dialog, one last time.

## 1.21.2

The annual report's bars now use the same colours as the Dashboard, in light and dark mode. Dropdowns for merchant rules, categories, subscriptions and the report year use the same chevron as the rest of the app.

## 1.21.1

Balance AI answers sooner. It now reads its instructions when Balance opens, not when you ask, so the first question of the day no longer takes 20 seconds longer than the rest. Each question after that is a second or two quicker too.

While it works, the line under your question changes as it goes: what it is looking up, then that it is reading what came back, then that it is writing. After eight seconds it counts the seconds.

Asked about last month, Balance AI now looks at last month. Asked for your biggest expense last month, it used to search your whole history, and could name a charge from another year or a shop that does not exist. When a question names a month and the lookup does not match it, Balance AI looks again.

The message box grows as you type a longer question, and no longer shows a scrollbar.

## 1.21.0

You can now move the Balance window by dragging the empty band along the top. The drag area used to sit along the bottom edge instead, where it also blocked clicks.

Balance AI can help with your long-term plan. Ask it to help set up your plan and it says what Balance already knows from your data, then asks for what it cannot know, such as your age and when you would like to retire. Ask it to change something, like "retire two years earlier", and it shows the exact change with an Apply button; nothing changes until you click it. Ask "what if I retire at 60?" and it runs your plan with that change without saving anything. The bar at the top of every page reads "Ask Balance AI", is easier to read, and shows its ⌘ L shortcut.

Portfolio is reorganised. A new chart shows every holding as a tile sized by its value, coloured by fund type or by yearly fee. Below it, the holdings list keeps each holding to one line, with its fee in a coloured label; hover over the fee to see whether the figures are actual or estimated. A new card shows where your yearly fund fees go. Target vs actual now compares regions: the US shares inside a world fund count toward your US share along with your US funds. Five starting points for your targets, from a simple global mix to 60/40, fill in the target boxes for you to adjust and save. Dates read day-first, and the wording is plainer throughout.

On Net Worth, accounts are grouped under each bank or broker with its total, and each account's holdings sit right under it, lined up with its balance. Dates show only where they differ, and the hint is one line.

On Transactions, the From and To filters open a calendar, and the amount boxes take a comma and lose the stock arrows. The same goes for the Planning assumptions, whose sliders also have a new look. Planning saves a change you have just made before the window closes or Balance quits.

In dark mode the Dashboard bars use the app's own green and red. Cards are spaced the same on every page.

## 1.20.1

The close, minimise and zoom buttons at the top left now look like the ones macOS draws. Each shows a centred icon in a dark shade of its own colour, and zoom shows two arrows instead of a plus.

## 1.20.0

Balance tells you when a new version is out. A quiet pill at the bottom of the sidebar says "Update to" the new version, and Settings gets a small dot. Click the pill to install it, or close it until the next version. Balance checks shortly after it opens and then every six hours.

Trends opens on all your spending instead of an empty page. A Categories card lists your top spending categories, each with a line over the last 12 full months, the total and the change from the period before. Click one to narrow every chart to that category. Subscriptions has moved into Trends, beside Spending.

Categories and their merchant rules have moved into Settings, below the general settings. Each category list scrolls on its own, and each card has its own Add button. The shortcuts now run from ⌘1 to ⌘8, and Portfolio has one.

## 1.19.0

Balance AI opens from a bar at the top of every page. Click it or press ⌘L, and the chat drops down under it. It is centred and grows with the window up to a set width. Esc or a click outside closes it, and the conversation stays for next time. ⌘1 to ⌘9 switch tabs and ⌘, opens Settings. Hold ⌘ to see the shortcuts beside each tab.

Each Dashboard card has its own period. A stepper in the card's header steps through months or ranges, and its menu lists ranges and single months. Set all, in the page header, points every card at one period. Clicking a month in Monthly Overview opens it in both category cards. The heatmap's year selector matches.

Categories have new icons, one for each category. When you add a category, Balance suggests an icon from its name and you can pick another icon and colour. If no keyword fits and the model is already running, the local model picks from the icon list. Nothing leaves your Mac. The category bars now put the name and amount on one line with a thin bar below, so long names are no longer cut.

Hovers, tooltips and menus look the same across the app.

## 1.18.0

Dark mode is calmer. The background is a near-black with no colour cast, and cards and fields step up in plain grey. The palette is muted, and the accent is a mint, #6cc59a, so charts, buttons and positive amounts stay clear without glowing. Light mode is unchanged.

## 1.17.0

Planning projects your cash flow and net worth from your current age out to the age you choose. Income, spending, rent and today's net worth start from your own figures: the average of the last 12 months, and the net worth the Net Worth tab shows. Every figure is editable, and Reset puts those Balance figures back. Spending leaves out money categorised as Investments, because that is a transfer into savings and the plan invests whatever is left over.

You can add a home, a car, a child, time off, an inheritance, extra income, a one-off cost, a market crash, or a custom event. A custom event can be paid partly with a loan, and it can keep a value that counts in net worth. The summary, the charts and the year-by-year table update as you move the sliders. Today's euros are adjusted for inflation. Future euros are the amounts in the year they happen. A second scenario can be drawn on the net worth chart beside the first.

The plan is saved on this Mac, in the same database as the rest of Balance.

## 1.16.0

Another assistant on this Mac can read your Balance books, import a bank CSV, and change categories, through Balance's own code. The program is called `balance_mcp`. It speaks MCP over standard input and output, so Claude Desktop, Cursor, or a similar assistant on this Mac can use it.

It runs only on this Mac, for the assistant that starts it, and it uses the same database file as the app. You start it from a checkout of this repository. Setup for Claude Desktop and Cursor, including the config to paste, is in [Other assistants on this Mac](https://github.com/JuliusPaulin/balance-app/blob/main/README.md#other-assistants-on-this-mac).

The tools are:

- `list_accounts`, `net_worth`, `search_transactions`, `spending_by_category`, `cash_flow`, `list_categories`, `list_category_rules` — read accounts, net worth, transactions, category totals, cash flow, categories, and merchant rules
- `preview_bank_import`, `commit_bank_import` — preview a bank CSV, then import it
- `set_transaction_category`, `create_category`, `rename_category`, `create_category_rule`, `preview_recategorise`, `apply_recategorise` — change a category, add or rename one, add a merchant rule, and preview or apply recategorising
- `suggest_categories`, `apply_category_suggestions` — suggest categories for transactions in Other, and apply the ones you choose
- `list_audit_log`, `undo_change` — list recent writes and undo one

An import keeps every row the file parsed. The same charge twice in one file becomes two transactions, and importing that file again creates a second batch. Undo removes that batch.

Pull requests and pushes to main now run `python3 scripts/verify.py` (a lint pass and the full test suite). The result is reported on the pull request. Merging stays available until that check is marked required.
