# Meta Business Suite playbook

This is the working setup for Parla Italiano's Page inbox and the Messenger bot. Menu names can move in Meta; use the closest Inbox, Automations, Labels, and Page access controls if your view differs.

## Who owns a conversation

- **The bot** handles eligible new Messenger chats while `LIVE_MODE=true` and the bot is not paused.
- **A person** handles anything labeled **Needs human**, payment verification, school or centre questions, and conversations where someone has already replied from the Page inbox.
- The bot only covers Facebook Messenger. Instagram and WhatsApp conversations may appear in the same Business Suite inbox, but they are not handled by this bot. Treat those channels as human-owned until a separate integration is built and tested.
- A Page reply from a person pauses the bot in that chat for the configured human-pause period. Do not have a person and the bot compose replies to the same customer at once.

## Set up access and channels

1. Keep the Facebook Page and the Meta app in the Business portfolio that owns the Page. Give each teammate their own named account and only the Page, inbox, or ad permissions they need. Keep at least two trusted portfolio admins; do not share a personal login.
2. Connect the Page to the Messenger app and webhook using [META_SETUP.md](META_SETUP.md). Store app secrets and access tokens in the host's private `.env`, never in GitHub, chat text, or a saved reply.
3. Connect Instagram or WhatsApp to the Business Suite inbox only if the team wants to handle those channels there. Connecting a channel to the inbox does not add that channel to this Messenger bot.
4. Use a non-admin test account for the end-to-end customer test. Development-mode access can differ from access for ordinary customers; confirm the app's current access requirements in Meta before opening the pilot.

Meta's current help page describes Inbox as the place to reply across connected Facebook, Instagram, and WhatsApp assets, with Inbox automations managed separately. [Meta Business Help: Reply to messages in Inbox](https://www.facebook.com/business/help/27148728838061242)

## Give every label one meaning

The bot can create and apply custom Page labels when `INBOX_LABELS=true`. It creates these labels on demand; first test them on a staff conversation and confirm that they appear in the Business Suite Inbox.

| Label | Meaning | Applied by |
| --- | --- | --- |
| `C1` to `C5` | The ad cell that started the chat | Bot, from the ad referral mapping or the pre-filled message |
| `Qualified` | The lead fits a book and reason-to-learn path | Bot |
| `Price sent` | Payment instructions were sent | Bot |
| `Needs human` | A person needs to review, reply, or verify something | Bot on handoff, payment claim or screenshot, unanswered chat, or blocked reply |
| `Paid` | Payment was checked and the order was marked paid | Human marks it from the bot admin page |
| `Not qualified` | The lead was closed as not a fit | Human marks it from the bot admin page |

`Needs human` is a work queue: open these chats first, take ownership in Inbox, then remove the label after the human task is handled. A screenshot is a payment claim, not proof that a transfer cleared. Only mark `Paid` after checking the account.

Do not use a custom label as a second copy of the same lead stage. Use Meta's lead stage for broad intake/closed reporting if it is already enabled; use the table above for the bot's chat-level details.

## Keep one automatic Messenger responder

When the bot is live, turn off competing Messenger automations in **Inbox → Automations**: Instant reply, Away message, Frequently asked questions, and Meta Business Agent if it is replying to these chats. This prevents the Page and the bot from sending separate answers.

Keep the click-to-Messenger ad's own greeting and pre-filled question if they carry the ad/referral information needed for C1–C5 attribution. Do not add a second general price response there; `knowledge/business.yaml` is the source for the bot's price and offer wording. Meta documents the Page greeting as an Inbox Instant reply automation, separate from the ad message template. [Create an automated Messenger greeting](https://www.facebook.com/help/1698046970464236/)

If `LIVE_MODE=false`, the bot only logs the answer it would send. Leave Business Suite automations off while verifying the dry run so a Meta automation does not make a bot test look successful.

## Organize human fallback replies

Create a small set of saved replies for human-owned conversations. Prefix names so they stay together in the picker:

| Saved reply name | Use it for | Canonical source |
| --- | --- | --- |
| `PI 01 · السعر والباقات` | A human needs to answer a price question | `templates.first_reply` in `knowledge/business.yaml` |
| `PI 02 · تحديد المستوى` | Explain the free written test or route a speaking-test question | `facts` and current test decision in `knowledge/business.yaml` |
| `PI 03 · معاينة الصفحات` | Send A1/A2 pages by hand while sample images are not configured | The sample-page files approved by the team |
| `PI 04 · تأكيد التحويل` | Request transfer screenshot, customer name, and WhatsApp number | `templates.screenshot_received` and `templates.ask_screenshot` |
| `PI 05 · محتاج متابعة من الفريق` | Don Bosco, centre classes, schedules, B1/B2, or a complaint | `templates.handoff_open` / `templates.handoff_closed` |
| `PI 06 · اعتذار عن التأخير` | A customer waited too long for a reply | Team-approved apology plus the current price answer if they asked about price |

These replies are for human fallback only. Do not paste an old price or payment number from a saved reply; refresh the text from `knowledge/business.yaml` whenever an offer changes. Keep payment details out of the AI examples and out of generic replies.

## Ad and inbox routine

- Name each click-to-Messenger ad so the team can map it to C1–C5, and set the ad ID mapping in `AD_CELLS` when the ad referral does not provide the cell in its pre-filled text.
- In Inbox, work in this order: **Needs human**, customer payment claims/screenshots, unread messages, then the remaining sales conversations.
- If a person takes over, reply from Business Suite so the bot sees the Page echo and pauses in that chat. Resolve or mark the customer outcome after the reply.
- Use the bot admin page to review the funnel and export the chat CSV. Mark `Paid` only after verifying the transfer; mark `Not qualified` only when the team has closed the lead.
- Once a week, review waiting chats, chats labeled `Needs human`, and the C1–C5 results. Update examples only for repeated patterns, and keep customer names, phone numbers, and payment screenshots out of training material.

## Before enabling live replies

- Confirm the account name shown at the configured payment destination, whether both methods should use that destination, the delivery promise, and whether the four sessions are private or group sessions. These are called out for confirmation in `knowledge/business.yaml` and PR #1.
- Add two or three approved sample-page images for both A1 and A2. Until then, a customer's request for samples is deliberately handed to a person.
- Confirm the written and speaking placement-test wording and any credit policy. Do not invent a credit value in a reply.
- Complete the no-role customer test in [META_SETUP.md](META_SETUP.md), confirm human replies pause the bot, and keep the global bot pause control available during the pilot.
- Start with `INBOX_LABELS=false`; turn it on only after a label appears correctly in Business Suite. Labels are optional and must not block message delivery.

