# Where to run the bot

Meta has to reach the bot at a public **https** address, day and night. Three realistic options:

| Option | Good for | Cost | Main risk |
| --- | --- | --- | --- |
| **A. Your PC + ngrok** | testing | free | the PC sleeps or loses internet, and replies stop |
| **C. Oracle Cloud Always Free + ngrok** | running 24/7 for free | free (card needed to sign up) | Oracle can reclaim a machine it sees as idle; keep backups |
| B. A small Linux server (VPS) | if Oracle doesn't work out | a few dollars a month | you maintain it |

Free hosts that **don't** fit (checked 19 Oct 2026):
- **Render free:** sleeps after 15 minutes without traffic, takes about a minute to wake, and loses the local disk on
  every restart or sleep. The chats, follow-ups and reminders live in that disk (`data/bot.sqlite3`).
- **Google Cloud's free e2-micro:** always on, but its public IPv4 address is billed (about $3.65 a month).
- **Google Cloud Run:** needs an external database and a scheduler for the follow-up timer first.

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

## C. Oracle Cloud Always Free + ngrok (recommended free 24/7 option)

What's free (Oracle docs, checked 19 Oct 2026): Arm (Ampere A1) machines up to 2 OCPUs and 12 GB of memory in
total, 200 GB of disk, 10 TB of outbound traffic a month. The Meta settings don't change: ngrok on the server uses
the same dev domain as your PC.

**The idle rule.** Oracle reclaims an Always Free machine when, over 7 days, CPU use (95th percentile) is under
20%, network use is under 20% **and**, on Arm machines, memory use is under 20%. All three must be true. A chat
bot uses little CPU and network, so make the machine small (1 OCPU, 2 GB): Ubuntu, the bot and ngrok then use
more than 20% of the memory. Check with `free -m` after a day. Keep the daily backup below anyway.

1. **Sign up** at oracle.com/cloud/free. Oracle checks a debit or credit card (a temporary hold, refunded);
   some Egyptian cards are refused, so try another if it fails. Pick the home region carefully: it can't be
   changed, and Always Free machines must live there. A region near Egypt keeps replies fast.
2. **Create the machine:** Compute → Instances → Create instance.
   - Image: Canonical Ubuntu 24.04. Shape: Ampere → `VM.Standard.A1.Flex`, **1 OCPU, 2 GB** (it shows
     "Always Free-eligible").
   - Networking: keep the default, with a public IPv4 address.
   - SSH keys: "Generate a key pair for me" and download the private key.
   - "Out of capacity": try another availability domain, or again later.
3. **Connect** from PowerShell on your PC: `ssh -i C:\path\to\key.key ubuntu@<public IP>`
4. **Install** on the server:
   ```bash
   sudo apt update && sudo apt install -y python3-venv git
   curl -sSL https://ngrok-agent.s3.amazonaws.com/ngrok.asc | sudo tee /etc/apt/trusted.gpg.d/ngrok.asc >/dev/null \
     && echo "deb https://ngrok-agent.s3.amazonaws.com buster main" | sudo tee /etc/apt/sources.list.d/ngrok.list \
     && sudo apt update && sudo apt install -y ngrok
   ngrok config add-authtoken <your ngrok token>
   ```
5. **Get the code.** The repo is private: on the server run `ssh-keygen -t ed25519 -f ~/.ssh/github -N ""`,
   add `~/.ssh/github.pub` in GitHub → the repo → Settings → Deploy keys (read-only), then:
   ```bash
   GIT_SSH_COMMAND="ssh -i ~/.ssh/github" git clone git@github.com:BavlyWilliam/ParlaItaliano_chatbot.git ~/parla-sales-bot
   cd ~/parla-sales-bot && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
   ```
6. **Copy what git leaves out.** `.gitignore` keeps `.env`, the database, `business.yaml`, `examples.yaml`,
   `playbook.md`, the sample pages and the demo audio (`knowledge/Audio Sample/`) out of GitHub. Stop the bot on your PC first, then from PowerShell in the
   bot folder:
   ```powershell
   scp -i C:\path\to\key.key .env ubuntu@<public IP>:~/parla-sales-bot/
   scp -i C:\path\to\key.key -r knowledge ubuntu@<public IP>:~/parla-sales-bot/
   scp -i C:\path\to\key.key data\bot.sqlite3 ubuntu@<public IP>:~/parla-sales-bot/data/
   ```
7. **Run both as services** (they restart on their own after a crash or a reboot). **Stop ngrok on your PC
   first**: the dev domain can only be online in one place.
   ```bash
   sudo cp ~/parla-sales-bot/deploy/parla-bot.service ~/parla-sales-bot/deploy/ngrok.service /etc/systemd/system/
   sudo systemctl daemon-reload && sudo systemctl enable --now parla-bot ngrok
   curl -s localhost:8000/health
   ```
   Then open `https://<your dev domain>/health` in a browser (click through ngrok's warning page). Meta's
   callback URL stays as it is.
8. **Daily backup** of the chats (keeps the last 7 days): `crontab -e`, add
   `0 4 * * * cp ~/parla-sales-bot/data/bot.sqlite3 ~/backup-$(date +\%a).sqlite3` (one file per weekday). Copy
   one to your PC now and then with `scp`.

**Day to day:**
- Logs: `journalctl -u parla-bot -f`
- After changing code on GitHub: `cd ~/parla-sales-bot && GIT_SSH_COMMAND="ssh -i ~/.ssh/github" git pull && sudo systemctl restart parla-bot`
- After changing `knowledge/` on your PC: `scp` the file again, then `sudo systemctl restart parla-bot`
- Admin page and playground: `https://<your dev domain>/admin`, with your `ADMIN_TOKEN`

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

- Oracle Always Free resources and the idle rule: https://docs.oracle.com/en-us/iaas/Content/FreeTier/resourceref.htm
- ngrok agent install (Linux): https://ngrok.com/docs/share-localhost/quickstart
- Render free tier: https://render.com/docs/free

Checked on 3 October 2026; hosting options rechecked on 19 October 2026.
