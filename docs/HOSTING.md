# Where to run the bot

Meta has to reach the bot at a public **https** address, day and night. Three realistic options:

| Option | Good for | Cost | Main risk |
| --- | --- | --- | --- |
| **A. Your PC + ngrok** | the 7-day test | free | the PC sleeps or loses internet, and replies stop |
| **B. A small Linux server (VPS)** | after the test | a few dollars a month | you maintain it |
| C. Oracle Cloud Always Free | trying a free server | free | idle machines can be reclaimed |

Google Cloud Run's free tier (2 million requests a month) doesn't fit as-is: the bot keeps its data in a local
SQLite file and runs a timer for follow-ups, and Cloud Run instances are short-lived. It would need an external
database and an always-on instance first.

## A. Your PC + ngrok (recommended for the test week)

ngrok's free plan gives you one fixed address that ngrok picks (`something.ngrok-free.app`), 20,000 requests
and 1 GB of traffic a month. Each customer message and each message the Page sends is one request, so a
typical chat uses 10 to 30, which leaves room for several hundred chats a month. ngrok shows a warning page to
people who open the address in a browser; Meta's webhook calls are not browsers and go straight through
(step 4 below confirms it).

1. Install Python 3.10+ from python.org (tick "Add python.exe to PATH" on Windows).
2. In the project folder:
   ```powershell
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   copy .env.example .env
   ```
   Fill `.env` (at least `GEMINI_API_KEY`, `META_VERIFY_TOKEN`, `ADMIN_TOKEN`).
3. Start the bot:
   ```powershell
   uvicorn app.main:app --port 8000
   ```
4. Install ngrok from ngrok.com, sign up, run `ngrok config add-authtoken <your token>`, then in a second
   window:
   ```powershell
   ngrok http 8000 --url <your-dev-domain>.ngrok-free.app
   ```
   (Your dev domain is shown in the ngrok dashboard; plain `ngrok http 8000` also uses it.)
   Open `https://<your-dev-domain>.ngrok-free.app/health`. If it shows `"ok": true`, use
   `https://<your-dev-domain>.ngrok-free.app/webhook` as the callback URL in [META_SETUP.md](META_SETUP.md).
5. Keep the PC awake for the whole test: Windows Settings → System → Power → "When plugged in, put my device
   to sleep after: Never". Plug it in, and turn off automatic restarts for updates during the test week.
6. If the PC restarts: start both windows again (steps 3 and 4). The address stays the same, so nothing
   changes on Meta's side. Messages Meta couldn't deliver while you were down are retried for a while, but
   Meta disables a webhook that keeps failing for about an hour, so restart quickly.

## B. A small Linux server

Any 1 vCPU / 1 GB RAM Linux server is enough (the AI runs at Google, not on the server).

```bash
sudo apt update && sudo apt install -y python3-venv git caddy
git clone <your repo url> /opt/parla-sales-bot && cd /opt/parla-sales-bot
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env && nano .env
```

`/etc/systemd/system/parla-bot.service`:

```ini
[Unit]
Description=Parla sales bot
After=network-online.target

[Service]
WorkingDirectory=/opt/parla-sales-bot
ExecStart=/opt/parla-sales-bot/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
Restart=always
User=www-data

[Install]
WantedBy=multi-user.target
```

`/etc/caddy/Caddyfile` (Caddy gets the https certificate by itself; point your domain's DNS at the server
first):

```
bot.your-domain.com {
    reverse_proxy 127.0.0.1:8000
}
```

```bash
sudo chown -R www-data /opt/parla-sales-bot/data
sudo systemctl enable --now parla-bot && sudo systemctl reload caddy
curl https://bot.your-domain.com/health
```

Run one instance only: the database is a single SQLite file.

## C. Oracle Cloud Always Free

Oracle's Always Free Arm allowance is now 2 OCPUs and 12 GB of memory in total (cut in June 2026). Oracle
reclaims Always Free machines that look idle: under 20% CPU, network and memory use (95th percentile) over
7 days. A chat bot is idle most of the time, so this is a real risk. Keep a backup of `data/` and `.env` if
you try it.

## Running a local model with Ollama (optional)

Ollama runs a model on your own computer: free and private, but slow without a good graphics card.
Use it as the last fallback, not the main model, for live customers.

1. Install from ollama.com, then `ollama pull qwen3:8b`.
2. In `.env`: `LLM_PROVIDERS=gemini,groq,ollama` and uncomment `OLLAMA_MODEL=qwen3:8b`.
3. Try it in the playground before relying on it. If replies take more than a few seconds, keep it as an
   emergency fallback only.

## Backups

Everything that matters is `knowledge/` (in git), `.env` (keep a private copy) and `data/bot.sqlite3`
(copy it daily during the test if you want the chat records kept).

## Sources

- ngrok free plan limits: https://ngrok.com/docs/pricing-limits/free-plan-limits
- Oracle Always Free resources: https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm
- Oracle's June 2026 change, as reported by InfoQ (3 July 2026): https://www.infoq.com/news/2026/07/oracle-cloud-free-tier-limits/
- Cloud Run pricing: https://cloud.google.com/run/pricing
- Ollama OpenAI compatibility: https://docs.ollama.com/api/openai-compatibility
- Meta webhook retries: https://developers.facebook.com/docs/messenger-platform/webhooks

Checked on 3 October 2026.
