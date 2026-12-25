# Portfolio HQ | Discord bot
A private market-information and manual recordkeeping bot for your existing Portfolio HQ server. Uses Discord.py, Finnhub's US trades WebSocket, REST snapshots, and SQLite. No broker account integration, order placement, purchases, trading or investment recommendations. Data may be delayed or unavailable, and market sessions may be closed. The server and Finnhub usage must remain private and for permitted personal use.

## 1. Prepare the existing bot
Keep the Discord server limited to you (owner) and the existing Portfolio HQ Assistant bot. It already has the 18 channels from the installer. Do not run the original installer again.
- In the Discord Developer Portal > Installation, existing guild install scopes should include bot and applications.commands. No privileged gateway intents are needed.
- Give the bot View Channels, Send Messages, Read Message History, Embed Links in the existing channels. It can edit its own posts. Administrator, Manage Roles and Manage Messages are unnecessary. Existing Manage Channels and Pin Messages permissions can be removed once you confirm the setup; do not change the private channel overwrites.
- Stop the old Replit process before running this version; there should be just one instance of the bot.
- Obtain the server ID: in Discord Settings > Advanced, enable Developer Mode. Open the server's menu and copy its Server ID. Your bot token and Finnhub key are already available to you. Never paste them into GitHub, chat, terminal commands, or screenshots.

## 2. GitHub (from iPhone)
Use the private repository named portfolio-hq if you created it already. Download the zip and tap it in iPhone Files to extract. In the repository use Add file > Upload files (Safari desktop site if the app does not show it). Upload the contents of the extracted folder at the root, including main.py, requirements.txt, Dockerfile, README.md, and test_bot.py (the last two are optional for runtime). The hidden .gitignore and .env.example are useful if visible but not required. Do not upload .env, database files, or tokens. Commit only when you've checked the repository is private. Do not publish the repository or add collaborators.

## 3. Railway
Do not pay or upgrade until you have reviewed the plan and budget. Railway may charge for CPU, memory, network and volume usage. Check your free/trial allowance and set a hard usage limit in workspace Usage / Cost Control consistent with your budget; a $5 plan is not necessarily a $5 maximum. Check current fees and eligibility. Keep one replica, and no public domain, serverless sleeping, or HTTP healthcheck (this is a background process, not a web service).

- In your existing Railway project, select GitHub Repository and choose the private portfolio-hq repo. The Dockerfile defines the start command, python main.py.
- Attach a persistent volume at **/data** (Railway service menu > Volume). This is necessary for saved records and alerts to survive redeploys. If your plan has no volume allowance, stop here and review cost/availability. The bot deliberately refuses startup if Railway's expected volume is missing.
- Open the service Variables panel, and add these privately, one at a time. Do not send the values to anyone.

| Variable | Value |
|---|---|
| DISCORD_BOT_TOKEN | Your existing bot token |
| FINNHUB_API_KEY | Your own Finnhub API key |
| DISCORD_GUILD_ID | Your Portfolio HQ server ID (digits only) |
| DATA_DIR | /data |

Do not add a public networking domain. Verify that auto-deployment will not start a paid service unexpectedly. When ready, deploy one replica; logs should report "Registered 14 guild commands" then "Ready in target server". Go to Discord and use /status. A blank or erroring dashboard can occur before symbols are added.

If you use Railway and Replit with the same token, stop Replit and remove its copy of both secrets once migration succeeds. If a token was exposed, reset it, update the Railway variable and restart. Keep access to the Railway project and backing repository limited to yourself. Railway's administrators/infrastructure may have access to hosted data; avoid storing account IDs, brokerage screenshots, or highly sensitive details. Use the Discord channels only for non-sensitive notes and manually recorded values you're comfortable putting on those services. If you no longer want to host the bot, stop the service, remove the bot from Discord, revoke its token and remove the secrets. Delete the volume only if you want to permanently lose stored records. Existing Discord cards will remain unless you delete them yourself.

## 4. Commands
Every command responds privately and the bot verifies the Discord server owner and configured server ID at runtime.

- /status — connection and updates status
- /help — list commands
- /watch ticker: AAPL add: True — follow a public ticker (example only)
- /price ticker: AAPL — most recent observed price and timestamp
- /chart ticker: AAPL — recorded history (starts empty)
- /holding ticker: AAPL shares: 0.5 total_cost: 100 — example manual record; use actual total cost for the shares you already have recorded. Zero shares removes the entry.
- /cash balance: 0 — manually recorded cash
- /portfolio — estimated value and unrealized gain/loss for manually recorded entries
- /alert ticker: AAPL direction: above level: 200 — example informational threshold; not an order. A recent observed quote meeting the level triggers once. To cancel, use /alert_remove id.
- /record kind: dividend body: Example day: 2026-12-24 amount: 1 — manually record a past event. Choose goal, deposit, transaction, dividend, research, note, review, milestone or reminder. Use negative amounts for recorded withdrawals. No automatic changes to holdings/cash from journal entries.
- /records kind: dividend — view last 20 entries (may truncate long descriptions). /record_remove id removes one record.
- /updates enabled: True — checks existing private channels and solo membership, enables automatic cards. Use False to pause posts (existing cards stay).

Start with /status, then add the stocks you're researching with /watch and enable /updates. The bot's private dashboards should appear within approximately 30 seconds. If you don't see slash commands, restart the Discord app and verify the guild ID and applications.commands scope. If a channel fails privacy checks, ensure its exact name is present, @everyone cannot view it, only the bot may explicitly view it and the bot has Embed Links. The bot also refuses automated posting when there are extra server members. Do not invite anyone.

## 5. How channels update

| Existing channel | Data |
|---|---|
| start-here | Quick command guide |
| portfolio-overview | Estimates, manual cash, status, tracked quotes |
| financial-goals | Manual goal entries |
| weekly-deposits | Manual deposits/withdrawals and recorded total |
| current-holdings | Shares, estimates, latest quote timestamps |
| transaction-history | Manual dated records |
| dividends | Manual dividend entries and recorded total |
| profits-and-losses | Unrealized difference versus recorded total cost, excluding realized gains |
| watchlist | Most recent observed prices and daily change where available |
| company-research | Provider company profiles and manual research |
| market-news | Recent linked company headlines |
| earnings-calendar | Provider dates when available |
| investment-notes | Manual records |
| weekly-review | Manual review entries |
| milestones | Manual milestones |
| price-alerts | Configured thresholds and one-time notifications |
| stock-charts | Sparklines from up to 40 saved minute observations |
| reminders | Manual checklist entries |

Socket trades arrive asynchronously. The bot refreshes cards about every 30 seconds, REST snapshots roughly every three minutes, and news, earnings, company profiles and market status about every 20 minutes. Provider coverage and availability depend on your API plan. The bot subscribes when you add a symbol, reconnects on disconnect, and limits the list to 15 tickers. The chart begins collecting when you run it, retains up to 14 days of minute samples, and does not purchase historical chart data. A prior close or quote may be missing. Values use the last observed quote, not guaranteed exchange-wide real-time prices. Alerts can miss brief moves between dashboard intervals, do not fire on quotes older than two minutes, and will only send with channel updates enabled. Charts and market data are in USD when supplied for supported US symbols. Portfolio totals are estimates, with stale or missing data flagged. Personal amounts are input manually. Weekly reviews and reminders are saved entries, not timed notifications. SQLite and dashboard message IDs persist on the attached volume. Backups are your responsibility.

## 6. Test results and troubleshooting
Local offline checks: `python -m pip install -r requirements.txt`, then `python -m unittest -v test_bot` (10 tests). Tests simulate market and Discord responses, verify subscription, quote ordering, missing quote totals, alerts, private access, persistence, all 18 cards and 14 commands. The bot has NOT been connected to your live credentials or deployed. Real service authentication, Finnhub entitlements and Railway volume mounting must be verified during deployment. 

- Discord 403: check channel permissions, Guild Install, and server ID.
- No market data: check the Finnhub key, ticker availability and market hours. Provider restrictions may prevent some endpoints from responding. Use timestamps as data-age indicators.
- Volume error: attach the volume and ensure DATA_DIR matches /data.
- No dashboards: /status, then /updates enabled:True. The server must be solo and channels private. 
- If you are using a local computer, set environment variables through a private local environment and use DATA_DIR=./data; the volume check applies only on Railway. Never publish or expose the keys.

Official resources:
- Discord: https://docs.discord.com/developers/quick-start/getting-started
- Finnhub: https://finnhub.io/docs/api
- Railway volume: https://docs.railway.com/volumes
- Railway usage control: https://docs.railway.com/pricing/cost-control
