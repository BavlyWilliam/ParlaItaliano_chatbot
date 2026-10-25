# Where to run the bot

Meta has to reach the bot at a public **https** address, day and night. The bot also needs two things many free
hosts don't give:
- **It never sleeps.** Every 60 seconds it runs the inbox catch-up, follow-ups and the unanswered-chat alerts
  (`app/main.py` → `_background`). A host that sleeps when no request comes in stops all of that.
- **A disk that survives restarts.** Chats, stages, follow-up timers and the day's AI count live in
  `data/bot.sqlite3`. A host that wipes its disk on restart makes the bot forget every chat.

| Option | Good for | Cost | Main risk |
| --- | --- | --- | --- |
| **A. Your PC + ngrok** | testing | free | the PC sleeps or loses internet, and replies stop |
| **C. A free cloud server + ngrok** (AWS Free plan, or Oracle Always Free) | running 24/7 for free | free (card checked at sign-up, not charged) | AWS: 6 months only. Oracle: may reclaim an idle machine |
| B. A small Linux server (VPS) | after the free options | a few dollars a month | you maintain it |

Free hosts checked again on 24 Oct 2026:

| Host | Never sleeps? | Disk kept? | Verdict |
| --- | --- | --- | --- |
| **AWS Free plan (EC2 t4g.micro)** | yes, a real server | yes | **in use**: free for 6 months on the sign-up credit, no charges on the Free plan |
| **Oracle Always Free (Arm A1)** | yes, a real server | yes (200 GB) | free with no time limit, but its card check refused Bavly's card. Arm allowance halved on 15 Jun 2026 (now 2 OCPU / 12 GB), still far more than the bot needs |
| Northflank Sandbox | yes ("always on, no sleeping") | no volume on the free plan | no: its docs require a card anyway and say the free plan is not for production |
| Render free | sleeps after 15 min idle | wiped on restart | only as plan B (no card), with an external Postgres and a pinger |
| Koyeb | - | - | no free compute any more (only a free Postgres) |
| Google Cloud e2-micro | yes | yes | not free: its IPv4 address costs $0.005 an hour (about $3.65 a month) |
| Google Cloud Run | sleeps between requests | wiped | needs an external database and a scheduler first |
| Fly.io, Railway, Heroku | - | - | trial or paid only |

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

## C. A free cloud server + ngrok (AWS Free plan now, Oracle if its sign-up works)

Both are an Ubuntu 24.04 machine you reach with SSH. Two scripts do the work, both in `deploy/`: `server.ps1` runs
on your PC and calls `server_setup.sh` on the server. Meta's settings don't change: ngrok on the server uses the
same dev domain as your PC.

| | **AWS Free plan** (chosen 24 Oct 2026) | Oracle Always Free |
| --- | --- | --- |
| Free for | 6 months from sign-up, or until the credit runs out | no time limit |
| Charges | none on the Free plan: when it ends, the account stops until you upgrade (90 days to decide) | none unless you upgrade |
| Card | checked at sign-up | checked at sign-up (it refused Bavly's card on 24 Oct 2026) |
| Machine | `t4g.micro`: Arm, 2 vCPU (burst), 1 GB | `VM.Standard.A1.Flex`: 1 OCPU, 1 GB |
| Credit used | about $11-12 a month (machine about $7, IPv4 address $3.65, disk under $1) of the $100 sign-up credit, so it lasts the 6 months; up to $100 more can be earned | - |
| Catch | move or pay before the 6 months end | reclaims machines it sees as idle |

### 1a. AWS: sign up and create the machine (once)

1. aws.amazon.com/free → Create a free account. When asked for the account plan, pick **Free plan** (not Paid).
   AWS checks the card with a small temporary hold and verifies your phone. Support plan: Basic (free).
2. Top right, pick the region **Europe (Frankfurt) eu-central-1**: it is on by default and close to Egypt.
3. EC2 → Launch instance:
   - **Name:** `parla-bot`
   - **AMI:** Ubuntu → Ubuntu Server 24.04 LTS, architecture **64-bit (Arm)**.
   - **Instance type:** **t4g.micro** (marked Free tier eligible).
   - **Key pair:** Create new key pair → name `parla-bot`, type ED25519, format `.pem`. The file downloads; keep it
     somewhere safe, not in the bot folder and never in git.
   - **Network settings:** "Allow SSH traffic from: Anywhere". Only your key can log in, and a home IP in Egypt
     changes, so "My IP" would lock you out later. Leave HTTP and HTTPS unticked: ngrok connects out.
   - **Storage:** the default 8 GiB gp3 is enough.
   - **Advanced details → Credit specification: Standard**, so CPU bursts can't spend extra credit.
   - Launch instance. Open the instance and copy its **Public IPv4 address**.
4. The address changes if you **Stop** and **Start** the instance (a reboot keeps it). If it changes, run any
   `server.ps1` command once with `-Ip <new address>`. Meta and ngrok don't care.
5. Billing and Cost Management shows the credit and days left. Optional, $20 more credit each: create a cost-alert
   budget (Budgets), and launch and terminate a throwaway instance (not the bot's).

### 1b. Oracle: sign up and create the machine (once)

What's free (Oracle docs, checked 24 Oct 2026): Arm (Ampere A1) machines up to 2 OCPUs and 12 GB of memory in
total, 200 GB of disk, 10 TB of outbound traffic a month, with no time limit.

**The idle rule.** Oracle may reclaim an Always Free machine when, over 7 days, CPU use (95th percentile) is under
20%, network use is under 20% **and**, on Arm machines, memory use is under 20%. All three must be true. The bot
uses almost no CPU or network, so memory is what keeps the machine: Ubuntu, the bot (about 65 MB) and ngrok use
about 400 MB, which is about 40% of a **1 GB** machine but only about 20% of a 2 GB one. So make it 1 OCPU, 1 GB.
On Oracle, `server.ps1 status` warns when memory use is under 25%.

1. oracle.com/cloud/free → Start for free. Oracle's fraud check refuses many cards that work elsewhere. What
   helps: no VPN or proxy, home internet, one incognito window from start to end, and the name and billing address
   typed exactly as on the bank statement. If it still fails, the chat on the sign-up page can ask for a manual
   review.
2. **Home region:** pick one near Egypt (Milan, Marseille, Frankfurt, Jeddah, Dubai...). It can't be changed later.
3. Compute → Instances → Create instance: image Canonical Ubuntu 24.04; Change shape → Ampere →
   `VM.Standard.A1.Flex`, **1 OCPU, 1 GB memory** ("Always Free-eligible"); networking default with a public IPv4
   address; SSH keys "Generate a key pair for me" → Save private key. "Out of capacity": try another availability
   domain, or later. Copy the **Public IP address** when it shows Running.

### 2. Prepare the server (once, about 10 minutes; the PC bot keeps running)

From PowerShell in the bot folder (VS Code → Terminal works):

```powershell
git pull
powershell -ExecutionPolicy Bypass -File deploy\server.ps1 setup -Ip <public IP> -Key <path to the .pem or .key file>
```

It connects, makes a read-only GitHub deploy key on the server (it copies the key to your clipboard and opens
GitHub's Deploy keys page: paste, leave "Allow write access" off, Add key), clones the same branch your PC runs,
installs Python and ngrok, and runs the test suite there. It asks once for your ngrok authtoken
(dashboard.ngrok.com → Your Authtoken, the same account as the PC). The IP and key path are remembered in
`.server.json`, so later commands need neither.

### 3. Move the bot (about a minute without replies)

Commit and push first (the script refuses otherwise: the server runs what is on GitHub). Then:

```powershell
powershell -ExecutionPolicy Bypass -File deploy\server.ps1 move
```

It stops the bot, its `.bat` window and ngrok on the PC, copies `.env`, `knowledge\Pages` and `data\bot.sqlite3`
to the server, and starts the bot and ngrok there. Then it renames the PC's `.env` to `.env.moved-to-server` and
`Restart Parla bot.bat` to `...bat.moved-to-server`. **Why:** the catch-up reads the inbox directly, so a second
copy of the bot left running on the PC would answer the same customers again, even without ngrok. Without `.env`
the PC bot can only start as a dry run.

Check it: send the Page a message from a test account, then `server.ps1 status` (and `server.ps1 logs` to watch).
The PC can be switched off.

### Day to day

All from the bot folder: `powershell -ExecutionPolicy Bypass -File deploy\server.ps1 <command>`

| Command | When |
| --- | --- |
| `status` | is it up? live mode, catch-up, AI use today, public address, memory, last backup |
| `logs` | watch the bot's log live (Ctrl+C stops watching, not the bot) |
| `update` | after you commit and push code: the server pulls, runs the tests, restarts only if they pass |
| `settings` | after you edit `.env.moved-to-server` on the PC (it stays the master copy): sends it as `.env`, restarts |
| `pages` | after you change `knowledge\Pages`: copies them again, restarts |
| `backup` | downloads a copy of the server's chat database to `data\server-backups\` |
| `back` | moves the bot back to the PC: stops the server, copies the chats back, restores `.env` and the `.bat` |

The server also keeps its own copy every night at 04:17 Cairo time (`~/backups/bot-Mon.sqlite3` ...
`bot-Sun.sqlite3`). Download one now and then with `backup`.

Run one copy only: the database is a single SQLite file, and two bots would both answer.

### Moving to another server (before the AWS 6 months end)

`back` (the bot returns to the PC with all chats), then `setup -Ip <new IP> -Key <new key>` and `move`. The
options then: Oracle (if its sign-up works by then), keep AWS on the Paid plan (about $12 a month), or plan B
below.

### Limits to watch

- **ngrok: 20,000 requests a month** on the free plan (dashboard.ngrok.com → Usage). Every webhook event is one
  request (a customer message, a button tap, each message the Page sends), roughly 10-30 per chat. That leaves room
  for several hundred chats a month. A 50-conversations-a-day ad burst for a whole month would pass it. If usage
  passes about 15,000, move from ngrok to Caddy on the server's own address (option B's Caddyfile, with
  `<ip-with-dashes>.sslip.io` as a free hostname and ports 80 and 443 opened in the firewall: the security group on
  AWS, the subnet's security list and the machine's iptables on Oracle). Meta's callback URL then changes once.
- **AWS:** the credit and the 6 months (Billing → Free plan). **Oracle:** the memory line in `status`.
- **One place at a time:** the ngrok dev domain can be online in only one place. If `start` says the endpoint is
  already online, ngrok is still running on the PC.

### Plan B: no card at all

Render's free web service (no card, but it sleeps after 15 minutes without requests and its disk is wiped on
every restart) plus Supabase's free Postgres. It needs the database moved from SQLite to Postgres (a change to
`app/store.py` and its tests), a free pinger hitting `/health` every 10 minutes, and a new Meta callback URL.
Northflank was ruled out: its docs say a card is required anyway and that the free plan "should not be used for
production applications".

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
- ngrok agent install (Linux) and the automatic dev domain: https://ngrok.com/docs/share-localhost/quickstart
- Oracle Always Free resources and the idle rule: https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm
- Oracle Free Tier FAQ (card hold, no charge without upgrading): https://www.oracle.com/cloud/free/
- A1.Flex memory range (1 GB minimum): https://docs.oracle.com/en-us/iaas/Content/Compute/References/computeshapes.htm
- Oracle's June 2026 change, as reported by InfoQ (3 July 2026): https://www.infoq.com/news/2026/07/oracle-cloud-free-tier-limits/
- Google Cloud external IP pricing: https://cloud.google.com/vpc/network-pricing
- Northflank Sandbox: https://northflank.com/pricing and https://northflank.com/docs/v1/application/billing/pricing-on-northflank
- AWS Free plan (2025 change): https://aws.amazon.com/blogs/aws/aws-free-tier-update-new-customers-can-get-started-and-explore-aws-with-up-to-200-in-credits
- EC2 Free plan instance types: https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-free-tier-usage.html
- Oracle sign-up card checks: https://itnext.io/why-creating-an-oci-free-tier-account-is-so-hard-and-what-you-can-do-instead-7a06b83ec576
- Koyeb pricing: https://www.koyeb.com/pricing
- Render free tier: https://render.com/docs/free
- Supabase free project pausing: https://supabase.com/docs/guides/platform/free-project-pausing
- Cloud Run pricing: https://cloud.google.com/run/pricing
- Ollama OpenAI compatibility: https://docs.ollama.com/api/openai-compatibility
- Meta webhook retries: https://developers.facebook.com/docs/messenger-platform/webhooks

Checked on 3 October 2026; hosting options rechecked on 19 and 24 October 2026.
