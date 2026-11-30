# Changelog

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
