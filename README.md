# Parla Italiano Sales Bot

![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-webhook-009688?logo=fastapi&logoColor=white)
![Messenger](https://img.shields.io/badge/Meta-Messenger%20Platform-0866FF?logo=messenger&logoColor=white)
![Models](https://img.shields.io/badge/AI-Gemini%20%7C%20Groq%20%7C%20Ollama-8E75B2)
![Tests](https://img.shields.io/badge/tests-331-2ea44f)
![Status](https://img.shields.io/badge/status-dry%20run%20until%20approved-orange)

A Facebook Messenger and Instagram sales assistant for **Parla Italiano** and Prof. Marco Ashraf. It greets as
Prof. Marco's personal assistant, learns why the buyer wants Italian, their level and what they need (one tap
each) before any price, offers the book with its Audio Books and Prof. Marco's sessions, sends a demo (sample pages
plus an Audio Books track) to anyone who wants to see or hear it first, closes with a payment choice only after a
yes, and hands the chat to a person the moment money or trust is on the line.

It was built from an audit of the Page's real chats, and retuned on 17 Oct 2026 from a review of all 37 chats of
11–17 October ([docs/CHAT_REVIEW_2026-10-17.md](docs/CHAT_REVIEW_2026-10-17.md)). The fixes for what went wrong there are in the design:
no price dumps without a question, no silent leads, no "permission" closes, no answering school-admission
questions, and no 13-day gaps after a buyer says "I'll pay".

> **Nothing reaches customers until you say so.** `LIVE_MODE=false` (the default) prints replies instead of
> sending them, and live mode refuses to start while a price, delivery time or payment detail is blank.

---

## Contents

- [Features](#features)
- [How a sale flows](#how-a-sale-flows)
- [Architecture](#architecture)
- [Component map](#component-map)
- [Data model](#data-model)
- [Quick start (10 minutes, no Meta account needed)](#quick-start)
- [Training the bot](#training-the-bot)
- [Going live](#going-live)
- [Admin page, alerts and the kill switch](#admin-page-alerts-and-the-kill-switch)
- [Models, limits and cost](#models-limits-and-cost)
- [Safety rules](#safety-rules)
- [Privacy](#privacy)
- [Configuration reference](#configuration-reference)
- [Tests](#tests)
- [Known limits](#known-limits)

## Features

**Selling**
- Motive first (since 5 Nov 2026): the opener greets as «المساعد الشخصي لـ Prof. Marco» and asks what makes
  them want to learn Italian (one tap); then the level; then what they need most (speaking, grammar or both, or
  the interview date for Concentrix); then the offer with the price. Each step is skipped when they already said
  it in their own words, and the AI answers what they ask before its one question. The price is never in the
  bot's first two messages (unless the customer wrote it themselves); the third ask gets every package.
  `OPENER_STYLE=price` brings back the 17 Oct price card in the first reply.
- The demo (5 Nov 2026): «ديمو», «سيشن تجريبية», «نموذج صفحة ودقيقة صوت», «أشوف المحاضر» get two pages of the
  right book and an Audio Books track in Prof. Marco's voice (`sample_pages` and `sample_audio` in
  `business.yaml`), at any step, then «إيه رأيك في الشرح والنطق؟». Local files are uploaded to Meta once.
- Flexible Sessions (5 Nov 2026): one a week, morning or evening as the customer asks; Prof. Marco sets the time
  with each student according to his schedule and theirs. The bot never names a fixed day or hour.
- Name and WhatsApp number before the transfer (5 Nov 2026): after a yes and a payment method, the bot asks for them
  first, then sends the amount and the transfer details (`payment.ask_contact_first`).
- «عايز أكلم بروف ماركو»: the bot takes their WhatsApp number and the time that suits them, tells them Prof. Marco
  will call, and alerts the team (CALLBACK). The number never leaves the chat.
- Meta's suggested questions («كم سعر الدورة التدريبية؟», «ما هي الكتب…», «…كل يوم؟») are answered by code with
  no AI call. Two taps in a row get one card; "every day" adds the private-class line.
- Beginner first: «هبدأ من الصفر» is the first button (8 of the 10 leads who said their level or named a book were beginners).
  «درست شوية» gets the free level test link; «كورس في السنتر» gets the centre's place and price, then the
  student's name, age and WhatsApp go to a person with an alert.
- «الكتابين» / «الاتنين» switch the chat to the bundle, and the payment message quotes its price.
- The level test goes out as a message with a named link button ("Parla Italiano test"), never as a long
  address, and Franco-Arabic asks («fy test?», «e5tbar», «fen el link?») get it too.
- «لسه مهتم؟» once, before Meta's 24-hour window closes, with one-tap answers. A "no" asks why (price, timing,
  another course, no need, or their own words); the reason is saved and in the CSV export, and "price" goes to a
  person.
- «فكرني بعد 15 دقيقة» / «tfakarny ba3d sa3a» sets a reminder at that time (the test, the payment, or a check-in);
  past 24 hours it alerts a person instead.
- A promise with a time ("tomorrow morning") is confirmed, nothing is sent before it, and at that time the
  customer gets the amount and the number. A day past Meta's 24-hour window alerts a person instead.
- Two-tap qualification with quick-reply buttons: level (finished A1 / studying A1 / beginner) and reason
  (work, study, travel, school, other). Beginners are routed honestly to A1.
- A match line per reason, tied to real units of the book, then a no-oriented offer of two sample pages.
- Choice close ("InstaPay or wallet?") with buttons. Each method sends its own payment details, and a typed
  "I don't have InstaPay, only a wallet" gets the wallet details, never the refused method's.
- Typed button text works like a tap, but only for the buttons the customer was just shown, so a beginner
  offered A1 can't land in the A2 flow by typing "send the pages".
- Saving the free AI quota: a burst of 2-3 messages gets one AI reply, «ok» after a statement gets none,
  "I want to talk to Marco" goes straight to a person, one chat can use at most 10 AI replies a day, the daily
  count survives restarts and includes the playground, and the team is alerted at 80% of the day's allowance.
- Free text goes to the AI, which follows a written playbook (rapport, BANT-lite, Voss labels and mirrors,
  calibrated questions, Fisher and Ury's interests-over-positions) and 16 worked role-plays.
- Follow-ups inside Meta's 24-hour window: one nudge after 2 hours, one no-oriented question at 20 hours,
  then an alert asking a person whether to send a last message.

**Privacy**
- `/privacy` serves a bilingual privacy policy (`docs/privacy.html`) and `/data-deletion` links to its deletion
  steps, so Meta's App settings get both URLs without a domain.
- «احذف بياناتي» / "delete my data" deletes the person's conversation, messages and events at once, confirms, and
  tells the team to remove them from the Desk.

**Handing over**
- Payment claims and "the book didn't arrive" are detected by code, never left to the AI. "I'll transfer
  tonight", "if I pay now...", "I paid another page before" and "I haven't reached A2 yet" are not mistaken for
  them (43 test phrasings). A complaint goes to a person at once, with an alert; "I paid" after the payment
  details gets a request for the screenshot.
- Once a person, a payment claim or a hand-over is involved, automatic follow-ups stop in that chat: a buyer
  never gets "reminder: please pay".
- A payment screenshot pauses the bot in that chat and alerts the team to check the transfer and deliver.
- A person replying from the Business Suite inbox pauses the bot in that chat (12 hours by default).
  Meta's own automations (an ad greeting, an instant reply) are told apart by timing, and the bot's own
  messages by a metadata tag.
- An alert when any customer has waited 15 minutes with no reply, from the bot or a person.
- Catch-up (since 24 Oct 2026): every 2 minutes, and right after a start, the bot reads the Messenger and
  Instagram inbox through the Conversations API and answers every chat where the customer wrote last, within
  Meta's 24 hours, with a message the bot never received (the PC was off, the internet or ngrok dropped, or Meta
  didn't deliver the webhook). Several missed messages get one answer; one more than 10 minutes late starts with
  «آسفين جداً على التأخير في الرد». Business Suite's Instagram auto-reply doesn't count as an answer: the bot
  continues from its question. A chat a person answered while the bot was offline is left alone and paused, as
  if the echo had arrived. `/health` and the admin page show the last run, per channel, with any read error.
- A person who took over a chat but hasn't answered the customer's new message for 20 minutes (`PERSON_REPLY_GRACE_MINUTES`) gets
  covered: the bot answers, takes the chat back and alerts the team; the person's next reply pauses it again.
  Chats the bot handed over itself and payment checks stay with the person.
- The bot never asks the same question twice in a day. An answer that would end on a question it already asked goes
  out without it; with nothing else to say, the chat goes to a person with an alert (25 Oct: «تحب تدفع بإنستاباي ولا
  محفظة؟» went to one customer four times). «انستا», «فودافون كاش» and the like pick the payment method.
- A Page message that arrives seconds after the customer's is a person when the chat was already going (only a
  conversation's first message gets Meta's automatic replies). A reply on its way is dropped if a person took the chat.
- A Business Suite label named `Admin` (`HUMAN_LABELS`) puts a chat on a person: no replies, follow-ups or stepping
  in until the label is removed. Meta doesn't tell apps who a chat is assigned to, so the label is the switch.
- A follow-up that fails on a network error is tried again every 15 minutes (8 times) instead of being dropped;
  only Meta's "outside the 24 hours" or "person unavailable" errors stop it for good.

**Running it**
- Admin page: funnel by ad cell (C1 to C5), every chat with its stage, "waiting" flags, and buttons to mark
  Paid, Not qualified, Close, or switch the bot back on in one chat. One button pauses the whole bot.
- Playground: chat as a customer in your browser, with Arabic shown right-to-left, AI replies tagged, and the
  team alerts the chat would have triggered.
- Optional: Business Suite labels kept in sync (C1..C5, Qualified, Price sent, Not qualified, Paid).
- Optional: comment automation (one private reply with the opener, plus a short public reply).
- Telegram alerts to your phone, CSV export with hashed lead ids, 30-day message retention.

**Models**
- One OpenAI-compatible client for Gemini, Groq, OpenRouter, DeepSeek or a local Ollama.
- A router with your own per-minute and per-day caps for each provider, automatic fallback to the next one,
  and a hand-over to a person if every model is unavailable. A sale never waits on a rate limit.

## How a sale flows

```mermaid
flowchart TD
    A[Customer writes or taps the ad] --> B[Opener: Prof. Marco's personal assistant<br/>+ 'what makes you want Italian?' + motive buttons]
    B -->|asks the price again| B2[Honest reason + the open question;<br/>third ask: every package]
    B -->|taps a motive / types it| L[Label + level buttons]
    L -->|taps a level| N[Label + need buttons<br/>speaking / grammar / both]
    N -->|taps a need| D[Summary in their words + offer:<br/>Audio Books, Prof. Marco, sessions, price<br/>+ 'would it be a bad idea if I sent a demo?']
    N -->|not sure of the level| D2[Offer + 'would it be a bad idea<br/>if I sent the free test?']
    B & L & N -.->|asks for a demo| DM[Demo: 2 pages + Audio Books track<br/>+ 'what do you think?'; discovery goes on]
    D -->|send the demo| E[2 pages + Audio Books track<br/>+ 'what do you think?' + 'I want to book' button]
    D -->|has a question / types freely| AI[AI reply from the playbook]
    AI --> D
    E -->|taps a method| F[Exact amount + that method's details<br/>+ 'send the screenshot here']
    F -->|screenshot| G[Bot pauses in this chat<br/>alert: check transfer, send PDF]
    F -->|says 'I paid' without screenshot| F2[Asks for the screenshot + alert]
    F -->|silent| H[Follow-up at 2 h, then at 20 h]
    X[Says it didn't arrive / paid elsewhere] --> P[Person takes over at once + alert]
```

## Architecture

```mermaid
flowchart LR
    subgraph Meta
        M1[Messenger / ad clicks]
        M2[Page comments]
        INBOX[Business Suite inbox]
    end
    subgraph Bot["parla-sales-bot (FastAPI)"]
        WH["/webhook<br/>signature check"]
        BOT[bot.py<br/>flow + hand-over rules]
        BR[brain.py<br/>prompt + checks]
        GR[guardrails.py]
        RT[llm.py router<br/>caps + fallback]
        KN[(knowledge/<br/>business.yaml<br/>playbook.md<br/>examples.yaml)]
        DB[(SQLite)]
        ADM["/admin + /playground"]
    end
    subgraph Models
        G[Gemini]
        Q[Groq]
        O[Ollama local]
    end
    M1 -->|webhook| WH
    M2 -->|feed webhook| WH
    INBOX -->|echo of a person's reply| WH
    WH --> BOT
    BOT --> BR --> RT --> G & Q & O
    BR --> GR
    BOT <--> DB
    KN --> BOT & BR
    BOT -->|Send API| M1
    BOT -->|alerts| TG[Telegram]
    ADM --> DB
```

The rule that shapes everything: **code owns the money moments, the AI owns the conversation.** Prices,
payment details, screenshots, payment complaints and hand-overs never depend on a model. The AI writes the
free-text replies, inside a prompt that holds only verified facts, and every reply is checked before it is sent.

## Component map

| File | What it does |
| --- | --- |
| `app/main.py` | FastAPI app: `/webhook` (verify + signed POST), `/health`, admin API, admin page, playground, background timers |
| `app/bot.py` | The conversation engine: buttons, samples, payment steps, payment-claim detection, echoes, comments, follow-ups, unanswered alerts, labels |
| `app/brain.py` | Builds the prompt (playbook, facts, state, two matching role-plays), calls the router, validates the JSON answer, applies guardrails |
| `app/guardrails.py` | Checks AI replies clause by clause: wrong prices (per product), forbidden claims unless negated in the same clause; strips emojis, links and phone numbers; shortens long replies |
| `app/intents.py` | Rules that never go to the AI: "I paid", "it didn't arrive" (word-level, with conditionals and "before" excluded), which payment method a message picks or refuses, courtesy messages |
| `app/llm.py` | OpenAI-compatible client, per-provider minute and day caps, fallback router, tolerant JSON parsing, offline mock |
| `app/knowledge.py` | Loads `knowledge/`, fills templates, builds buttons, payment texts, readiness checks |
| `app/messenger.py` | Send API, image upload, private replies, public comment replies, labels, signature check, dry-run recorder |
| `app/store.py` | SQLite: conversations, messages, events, dedupe, settings; funnel stats; CSV export; retention purge |
| `app/notifier.py` | Alerts to the log and, optionally, Telegram |
| `app/config.py` | Settings from `.env`, provider defaults, live-mode readiness checks |
| `knowledge/business.yaml` | Prices, payment methods, hours, verified facts, unit list, sample pages, buttons, fixed message texts |
| `knowledge/playbook.md` | How the AI sells: style, order of a sale, moves, when to walk away, when to hand over, what never to say |
| `knowledge/examples.yaml` | 23 worked role-plays the AI sees as examples, 6 of them better versions of real chats that stalled |
| `evals/personas.yaml` | 23 simulated customers for role-play tests, 6 of them from the real chats of 11–17 Oct |
| `scripts/chat_cli.py` | Chat with the bot in a terminal |
| `scripts/run_evals.py` | Run the simulated customers against the bot and write `evals/report.md` |
| `tests/` | 185 tests (one skips where the sample images are absent): flow, payment phrasings, guardrail phrasings, echoes, comments, labels, follow-ups, router, webhook, admin, playground, review regressions, and the 17 Oct chat review |
| `docs/CHAT_REVIEW_2026-10-17.md` | What the week's chats showed, and the change each finding led to |

## Data model

SQLite file at `data/bot.sqlite3`. One row per person in `conversations`; message text in `messages` is
deleted after `RETENTION_DAYS`.

**`conversations`**

| Column | Meaning |
| --- | --- |
| `psid` | Meta's page-scoped id for the person (pseudonymous; hashed to a 12-character lead id everywhere outside the database) |
| `source` | `ad`, `comment` or `page` |
| `cell` | `C1`..`C5`, read from the ad's pre-filled question |
| `stage` | see the stages below |
| `level` | `finished_a1`, `studying_a1`, `beginner` |
| `promise_at` / `promise_said` | when the customer said they'd pay, and their words; the bot reminds them then |
| `reason` | `work`, `study`, `travel`, `school`, `class`, `busy`, `other` |
| `product` | `a1`, `a2`, `bundle` (both books) or `print` (printed copy: a person confirms shipping) |
| `qualified` | 1 once level and reason are known |
| `samples_sent` | 1 once pages were sent |
| `payment_sent_at` | when the payment details were sent |
| `pay_method` | `1` or `2`, the method they picked |
| `screenshot_at` / `paid_at` | screenshot received / marked Paid on the admin page |
| `paused_until` | the bot is quiet in this chat until then (a person owns it) |
| `last_customer_at` / `last_bot_at` | drive follow-ups and unanswered alerts (`last_bot_at` includes a person's replies) |
| `followups_sent` | 0, 1, 2, or 3 (= person alerted after 2 quiet days) |
| `note` | the AI's one-line note for the team |

**Other tables:** `messages` (role `customer` / `bot` / `human`, text, time), `events` (AI calls, hand-overs,
echoes, marks; phone numbers masked, ids hashed), `seen_mids` (Meta can deliver a webhook twice),
`kv` (the global pause switch and alert bookkeeping).

**Stages**

```mermaid
stateDiagram-v2
    [*] --> new
    new --> qualifying_level: opener (rapport + level question)
    qualifying_level --> qualifying_reason: level (beginner = A1)
    qualifying_reason --> matching: goal, then the offer with the price
    matching --> closing: pages sent
    closing --> awaiting_payment: method picked
    awaiting_payment --> payment_claimed: screenshot
    payment_claimed --> paid: marked on the admin page
    matching --> not_qualified: needs audio, a teacher, a certificate...
    closing --> not_qualified
```

## Quick start

You need Python 3.10 or newer. On Windows, use PowerShell; the commands are the same except for activating
the virtual environment.

```bash
git clone <your repo url> parla-sales-bot
cd parla-sales-bot
python -m venv .venv
# Windows:  .venv\Scripts\activate      macOS/Linux:  source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # Windows: copy .env.example .env
python -m pytest -q             # 185 tests, about 15 seconds, no internet needed
```

Try it without any API key, with a canned stand-in for the AI:

```bash
python -m scripts.chat_cli --mock
```

Then put your Gemini key in `.env` (`GEMINI_API_KEY=...`) and chat with the real model:

```bash
python -m scripts.chat_cli
```

Or run the server and use the browser playground (easier for Arabic):

```bash
# set ADMIN_TOKEN in .env first (16+ random characters)
uvicorn app.main:app --port 8000
# open http://localhost:8000/admin, paste the token, then "Try a conversation"
```

Blanks in `business.yaml` (price, delivery time, payment details) show as `[brackets]` until you fill them.

## Training the bot

The bot is trained by example, not by fine-tuning, so every change is a text edit you can read and undo.
See [docs/TRAINING.md](docs/TRAINING.md) for the full loop. In short:

1. **Facts** live in `knowledge/business.yaml`. The AI may only use what is listed there. Fill the blanks
   marked REQUIRED, add 2 or 3 sample-page images, and correct anything that isn't true.
2. **Behaviour** lives in `knowledge/playbook.md`: the order of a sale, the moves, when to walk away, when to
   hand over, and what it must never say.
3. **Examples** live in `knowledge/examples.yaml`. Each reply, the bot shows the AI two of them: one whose
   trigger words match the customer's message, and one for the ad cell. When a real chat goes badly, add the
   better version as a new example.
4. **Test** with the playground or `python -m scripts.run_evals` (17 simulated customers, scored).
   `--mock` only checks the plumbing.
5. **Reload** without restarting: the playground's "Reload knowledge files" button.

## Going live

The click-by-click is in [docs/META_SETUP.md](docs/META_SETUP.md); hosting options are in
[docs/HOSTING.md](docs/HOSTING.md). The short version:

1. Fill `business.yaml` and run the role-play tests with your real model.
2. Run the bot where Meta can reach it (your PC with an ngrok address for the test week, or a small server).
3. Create a Meta app with Messenger, connect the Page, set the webhook to `https://<address>/webhook`, and
   subscribe to `messages`, `messaging_postbacks`, `message_echoes` and `messaging_referrals`.
4. Turn off Business Suite's instant reply, away message and FAQ automations for Messenger, so two systems
   don't answer the same person.
5. Message the Page from an account with **no role** on the app or the Page. If the bot never hears it, the
   app needs Advanced Access for `pages_messaging` (App Review). Allow time for that.
6. Set `LIVE_MODE=true`, restart, and watch the admin page during the first hours.

## Admin page, alerts and the kill switch

- `http://<address>/admin`: type the admin token once; it is kept in a cookie for 30 days and never appears in
  the address bar or the server logs.
- **Pause the whole bot:** the red button. Customers' messages are still recorded, and unanswered alerts keep
  coming, so the team can answer by hand.
- **One chat:** reply from the Business Suite inbox and the bot steps back in that chat. "Bot back on"
  returns it early.
- **Alerts** (log and Telegram) name a chat by lead id, ad cell, stage and the time of the customer's last
  message, which is enough to find it in the inbox. No names or message text are sent to Telegram.
- **Marking Paid** is a person's job: check the transfer, send the PDF, then press Paid. The funnel's
  "Marked paid" column counts only those.

API equivalents: `GET /admin/stats`, `GET /admin/export.csv`, `POST /admin/pause`, `POST /admin/resume`,
`POST /admin/mark` (form fields `lead`, `outcome`), all with the `X-Admin-Token` header.

## Models, limits and cost

| Option | Use it for | Limits that matter | Cost |
| --- | --- | --- | --- |
| **Gemini 3.1 Flash-Lite, paid Tier 1** (recommended) | every AI reply | per-project limits shown in AI Studio; Tier 1 needs a linked billing account | $0.25 per 1M input tokens, $1.50 per 1M output |
| Gemini free tier | trying things out only | small limits; free-tier content may be used to improve Google's products | free |
| Groq free (`openai/gpt-oss-120b`) | emergency spare | 30 RPM, 1K a day, but 8K tokens a minute and 200K a day: about 2 replies a minute, 60 a day | free |
| Ollama on your PC | last resort, or fully offline tests | your hardware; slow on a laptop CPU | free |

One AI reply sends about 7,800 characters of prompt (playbook, facts, two role-plays, the chat so far), which
is roughly 2,000 to 3,500 tokens, and gets 150 to 250 back. On Gemini 3.1 Flash-Lite that is about
**$0.0007 to $0.0013 per AI reply**. Button taps, prices and payment steps cost nothing. At 200 AI replies a
day, the bill is about $0.14 to $0.26 a day.

Rate limits: the router counts calls per provider per minute and per Cairo day, using the caps you set in
`.env`. When a provider is full, cooling down after a 429, or failing, the next one answers. If none can,
the customer gets "a person will continue with you" and the team gets an alert.

## Safety rules

Enforced in code (`app/guardrails.py`), whatever the model writes:

- A reply that names a price not in `business.yaml` is never sent: the chat goes to a person.
- Claims are blocked unless negated nearby: audio (except A1 if its `includes` says so), certificates,
  guarantees, discounts, "same as the school syllabus", visas or jobs, and social proof ("hundreds bought it").
- Emojis, links and phone numbers are removed. Payment details are only ever sent by the code.
- In live mode, a message containing a blank from `business.yaml` (like `[السعر]`) is held back, the chat goes
  to a person, and you get an alert to fill the blank.
- Replies are cut at a sentence end if they run long.

Enforced by the prompt: Egyptian Arabic, "حضرتك", one question per message, no "ليه", no school-admission
answers, honest A1 routing, walk away politely when the book can't meet the need.

## Privacy

- No names or profile data are fetched. Meta's page-scoped id is the only identifier, and it is hashed in
  alerts, exports and the event log.
- Phone numbers are masked in the event log and the admin page's message preview.
- Message text is deleted after 30 days (`RETENTION_DAYS`).
- Practice chats in the playground stay in memory and never alert the team.
- `.env`, the database and sample-page images are git-ignored.

## Configuration reference

All settings are environment variables; `.env.example` lists every one with a comment. The main ones:

| Variable | Default | Purpose |
| --- | --- | --- |
| `LLM_PROVIDERS` | `gemini` | Providers in fallback order, e.g. `gemini,groq,ollama` |
| `<NAME>_API_KEY`, `<NAME>_MODEL`, `<NAME>_RPM`, `<NAME>_RPD` | per provider | Key, model and your own caps |
| `LIVE_MODE` | `false` | `true` sends real replies; refuses to start while anything required is blank |
| `META_VERIFY_TOKEN`, `META_APP_SECRET`, `META_APP_ID`, `META_PAGE_ID`, `META_PAGE_ACCESS_TOKEN` | | Meta connection |
| `HUMAN_PAUSE_HOURS` | `12` | Quiet time after a person replies from the inbox |
| `FOLLOWUP_1_MINUTES` / `FOLLOWUP_2_MINUTES` | `120` / `1200` | Follow-up timing (sent only inside team hours, 10:00-22:00) |
| `OPENER_STYLE` | `discovery` | `discovery`: motive, level, need, then the offer (5 Nov 2026). `price`: the price card in the first reply |
| `UNANSWERED_ALERT_MINUTES` | `15` | Alert when a customer waits this long |
| `CATCHUP_ENABLED` / `CATCHUP_EVERY_MINUTES` | `true` / `2` | Read the inbox and answer chats whose messages never reached the bot |
| `PERSON_REPLY_GRACE_MINUTES` | `20` | The bot answers when a person took a chat and left the customer waiting this long (0 = never) |
| `AUTOMATION_ECHO_SECONDS` / `ECHO_IGNORE_APP_IDS` | `15` / empty | Telling Meta's automations from a person |
| `AD_CELLS` | empty | Optional `ad_id:C1,ad_id:C2,...`; attributes a chat to its ad even if the customer deletes the pre-filled text |
| `INBOX_LABELS` | `false` | Keep Business Suite labels in sync |
| `HUMAN_LABELS` | `Admin` | Business Suite labels that keep the bot out of a chat (empty = off; Messenger only) |
| `COMMENTS_ENABLED` | `false` | Private replies to comments |
| `ADMIN_TOKEN` | | Admin page and API |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | | Alerts on your phone |

## Tests

```bash
python -m pytest -q                      # 331 offline tests
python -m scripts.run_evals --mock       # plumbing check with a scripted customer
python -m scripts.run_evals              # 17 role-plays with your real model (about 150-400 calls)
python -m scripts.run_evals --only d2_haggler
```

## Known limits

- **WhatsApp is not covered yet.** Many chats move to WhatsApp, where this bot can't see them. Phase 2 is a
  WhatsApp Cloud API channel for the same engine.
- **App Review may be needed** before the bot can talk to people with no role on the Meta app; Meta's own
  documentation is inconsistent on this, so test it early.
- **The AI's quality has to be checked with your model and key.** The offline tests prove the rules and the
  plumbing, not the tone of every AI reply. Run the role-plays and read the report before going live.
- **Paid is marked by a person.** The bot can see a screenshot, not a bank transfer.
- Business Suite labels through the API are optional because Meta does not document whether API labels show
  in the inbox. Test with `INBOX_LABELS=true` once.

## Project layout

```
parla-sales-bot/
├── app/            # the bot (FastAPI app, engine, AI, guardrails, Meta client, storage)
├── knowledge/      # what the bot knows and how it sells: edit these to train it
├── evals/          # simulated customers for role-play tests
├── scripts/        # terminal chat, role-play runner
├── tests/          # offline tests
├── docs/           # Meta setup, hosting, training
├── data/           # SQLite database (git-ignored)
├── .env.example
└── requirements.txt
```
