# Connect the bot to the Facebook Page

## Where you are (18 Oct 2026, checked in the app)

| Item | State |
| --- | --- |
| Bot on your PC + ngrok | Running: `/health` ok, `LIVE_MODE=false` |
| Callback URL | Set to `https://daytime-eternal-sensation.ngrok-free.dev/webhook`, verify token set |
| Page | «Italiano con Prof. Marco» (108313314436553) connected |
| Webhook fields | Done 18 Oct: `messages`, `messaging_postbacks`, `message_echoes`, `messaging_referrals`, app level and Page level |
| App settings → Basic | Done 18 Oct: icon, category "Messenger bots for business", privacy policy `https://bavlywilliam.github.io/Audio-Books-website/privacy.html`, data deletion `…/privacy.html#delete`. The "ineligible for submission" banner is gone |
| Permissions | `pages_messaging`, `pages_manage_metadata`, `business_management`: "Ready for testing" (Standard Access) |
| Publish | **Greyed out**: "not all requirements are complete". Open items on the dashboard: Business and access verification, App Review, Facebook Login for Business (added by Meta to business apps; the bot doesn't use it) |
| Business verification | Portfolio "Marco Ashraf": "Eligible for verification", not started. **Blocked (19 Oct):** Meta accepts only a business registration or licence, a government tax certificate, or a business bank statement as proof of the legal name (a utility bill proves only address/phone). Marco has a national ID and a driving licence, which are not accepted. Route: tax card (بطاقة ضريبية) → verification ("Egypt", Sole Proprietorship) → App Review → Publish |
| App Review | Draft "Not submitted" with 6 permissions: `pages_messaging`, `pages_manage_metadata`, `pages_show_list`, `pages_read_engagement`, `pages_utility_messaging`, `public_profile`. The bot doesn't send utility templates, so `pages_utility_messaging` can be removed before submitting |
| No-role test (19 Oct, 00:26–00:31) | LIVE_MODE=true. Every webhook call came from one account (yours, a role holder): the bot answered it. A second account with no role got only the Business Suite automations; **none of its messages reached the bot**. Confirms: customers reach the bot only after Publish |
| Your `.env` | Filled 18 Oct: `/health` shows every `meta_filled` value `true`, `setup_problems` empty |

You don't need a domain or a website. The bot serves its own privacy page at `/privacy` and the deletion steps at
`/data-deletion`, and `docs/privacy.html` can also go on any free public page (GitHub Pages).

The app's own Messenger setup page says all Messenger apps must pass App Review before they can talk to everyone;
until then, only people with a role on the app get answers. Meta's overview page says review isn't needed for
your own Page. Step 9 below (the no-role test) settles it for your app.

## Where you were (17 Oct 2026)

The app **Parla Italiano Messenger Bot** exists and is **Unpublished**. On its dashboard, "Customize the Engage
with customers on Messenger use case" and "Review and complete testing requirements" are ticked. Next, in order:

| # | Step | Where | Done when |
| --- | --- | --- | --- |
| 1 | Run the bot at a public https address | Your PC + ngrok ([HOSTING.md](HOSTING.md), option A) | `https://<address>/health` shows `"ok": true` |
| 2 | Copy App ID and App secret into `.env` | App settings → Basic | `META_APP_ID`, `META_APP_SECRET` filled |
| 3 | Connect the Page, generate the token | Use cases → Messenger → Customize → Messenger API Setup → Generate access tokens → Connect | `META_PAGE_ACCESS_TOKEN` and `META_PAGE_ID` filled; token has `pages_messaging` (Access Token Debugger) |
| 4 | Webhook | same page → Configure webhooks: `https://<address>/webhook` + `META_VERIFY_TOKEN` | "Verify and save" succeeds |
| 5 | Page subscriptions | Generate access tokens → Add Subscriptions | `messages`, `messaging_postbacks`, `message_echoes`, `messaging_referrals` ticked |
| 6 | Dry run from your own account | Messenger, `LIVE_MODE=false` | The reply prints in the terminal and the chat shows on `/admin` |
| 7 | App settings for publishing | App settings → Basic | App icon (512–1024 px), category, privacy policy URL, data deletion URL |
| 8 | Publish | Publish (left menu) | Status shows Published |
| 9 | No-role test | A friend with no role on the app or Page messages the Page | The chat shows on `/admin` → go live. Nothing → App Review (step 6 below) |
| 10 | Turn off Business Suite automations, then `LIVE_MODE=true` | Inbox → Automations | Only the bot answers |

"Facebook Login for Business", "Business and access verification" and "App Review" stay unticked unless step 9
fails. Meta's use-case guide puts Business Verification under the Tech Provider path (apps that reach other
businesses' data), which this bot doesn't need for your own Page.

Time: 45 to 90 minutes the first time, plus Meta's App Review if your app turns out to need it (step 6).
Meta renames menu items often; if a label below doesn't match exactly, look for the closest one.

## Before you start

- You are an admin of the Page and of the Business portfolio that owns it.
- You can log in at [developers.facebook.com](https://developers.facebook.com) with your Facebook account.
- The bot runs at a public **https** address (see [HOSTING.md](HOSTING.md)). Check: `https://<address>/health`
  opens in a browser and shows `"ok": true`.
- `.env` has `META_VERIFY_TOKEN` (any long random string) and `ADMIN_TOKEN` set.

## 1. Create the app

1. developers.facebook.com → **My Apps** → **Create app**.
2. Pick the **Messenger** use case ("Engage with customers on Messenger" or similar). If asked for an app type,
   choose Business, and connect the app to the Business portfolio that owns the Page.
3. **App settings → Basic**: copy the **App ID** into `META_APP_ID` and the **App secret** into
   `META_APP_SECRET`. Add a privacy policy URL now; Meta asks for one before the app can be switched to Live.

## 2. Connect the Page and get a token

1. In the app's Messenger settings, add the Page and accept the permissions Meta shows.
2. Generate a **Page access token** for the Page and put it in `META_PAGE_ACCESS_TOKEN`.
   Put the Page's numeric id in `META_PAGE_ID`.
3. Paste the token into Meta's [Access Token Debugger](https://developers.facebook.com/tools/debug/accesstoken/).
   Check it has `pages_messaging`, and note whether it expires. A token that expires will stop the bot on that
   date. For a token that doesn't, create a **system user** in Business settings, assign it the Page and the
   app, and generate the token there.

Permissions the bot uses:

| Permission | Needed for |
| --- | --- |
| `pages_messaging` | receiving and sending Messenger messages, private replies to comments |
| `pages_manage_metadata` | subscribing the Page to the webhook |
| `pages_read_engagement`, `pages_show_list` | listed by Meta for Messenger webhooks |
| `pages_read_user_content`, `pages_manage_engagement` | only if comment automation is on (reading comments, public replies) |

## 3. Set the webhook

1. Start the bot (`LIVE_MODE=false` is fine: verification works in a dry run).
2. In the app's Messenger settings → **Webhooks**:
   - Callback URL: `https://<address>/webhook`
   - Verify token: the same value as `META_VERIFY_TOKEN`
   - **Verify and save.** If it fails, open `https://<address>/health` to check the address, and check the token
     has no extra spaces.
3. Subscribe the Page to: `messages`, `messaging_postbacks`, `message_echoes`, `messaging_referrals`.
   Add `feed` only if you will turn on comment automation.

`message_echoes` matters: it is how the bot sees that a person replied from the inbox and steps back.

## 4. Turn off what would answer twice

In **Business Suite → Inbox → Automations**, for Messenger, turn off **Instant reply**, **Away message** and
**Frequently asked questions**. If Meta's Business AI (Business Agent) is switched on for Messenger, turn it
off too. Leave the ads' greeting and pre-filled question as they are: the question carries the C1 to C5 code.

## 5. Dry run with real messages

With `LIVE_MODE=false`, message the Page from your own account. The bot's terminal prints the reply it would
have sent, and the chat appears on `/admin`. Nothing is sent to anyone.

## 6. Can the bot hear ordinary customers? (test this early)

Meta's documentation says two different things:

- The Messenger Platform overview says App Review is not required if you only send and receive messages for
  your own Page.
- The webhooks page says Standard Access only delivers messages from people with a role on the app, and that
  messages from customers need Advanced Access, which requires App Review.

Test it instead of guessing:

1. Switch the app to **Live** (App settings; the privacy policy URL is needed).
2. Ask someone with **no role** on the app or the Page to message the Page.
3. If the chat shows up on `/admin`, you're fine.
4. If it doesn't, request **Advanced Access for `pages_messaging`** in App Review. Meta will want Business
   Verification and a screen recording of the bot. This can take days or weeks.

If it isn't approved before the test starts on 10 October, run the test by hand with the closing script and
the Business Suite labels, and switch the bot on when the review passes.

## 7. Go live

1. Fill every REQUIRED value in `knowledge/business.yaml` and add the sample-page images.
2. Run the role-play tests with your real model: `python -m scripts.run_evals`, then read `evals/report.md`.
3. Set `LIVE_MODE=true` and restart. If anything required is blank, the bot refuses to start and says what.
4. From the no-role account, run through a sale:
   - The price card arrives with buttons.
   - A payment button sends the right method's details.
   - Sending any image after that pauses the bot and sends you an alert.
   - Replying from the inbox keeps the bot quiet in that chat.
5. Watch `/admin` for the first two hours. The red button pauses everything at once.

## 8. One check after the first ad chats

At the bottom of `/admin`, "Page echo app ids seen" lists the apps that sent messages as the Page. If ad chats
get paused right after Meta's ad greeting (the 15-second rule should prevent it), put that app id in
`ECHO_IGNORE_APP_IDS` and restart.

## 9. Optional extras

- **Inbox labels.** Set `INBOX_LABELS=true`, restart, and send a test message. If the C1 to C5, Qualified and
  Price sent labels appear in Business Suite, keep it on. If they don't, set it back to `false`.
- **"A person has this chat" label.** Business Suite's Assign isn't visible to apps, so the team uses a label: in
  the chat's right panel → Labels → add `Admin` (the name in `HUMAN_LABELS`). From then on the bot doesn't answer,
  follow up or step in there; remove the label to give the chat back. Test once with your own account: add the
  label, send a message, and check that no reply comes and the log shows `held_by_label`. If the bot answers
  anyway, the log shows "could not read the labels": accept the Page Contact Terms (Meta asks a Page admin the
  first time labels are used) and try again. Messenger only: Meta has no label API for Instagram chats.
- **Comments.** Subscribe to `feed`, make sure the token has `pages_read_user_content` and
  `pages_manage_engagement`, then set `COMMENTS_ENABLED=true` and list the ad posts in `COMMENT_POST_IDS`.
  Meta allows one private reply per comment, within 7 days of the comment. The conversation continues only if
  the person answers.

## Instagram Direct (added 23 Oct 2026)

The same app and the same Page token answer Instagram DMs to @italianoconprofmarco; Instagram webhooks arrive as
object `instagram`. The code is ready (`INSTAGRAM_ENABLED`, tests in `tests/test_instagram_2026_10_23.py`).
Until it is switched on, Business Suite's own **Auto reply** (Instagram only) answers the first DM with the prices
and the free test link (set up 23 Oct).

What differs on Instagram: the test link goes in the text (no button template), no Page labels, and sample pages
must be public `https://` images (local files hand the chat to a person). Alerts say "Instagram" so you answer from
the right inbox.

| # | Step | Where | Done when |
| --- | --- | --- | --- |
| 1 | Allow connected tools | Instagram app (phone) → Settings → Messages and story replies → Message controls → Connected tools → **Allow access to messages** | Switch on |
| 2 | Add Instagram messaging to the app | developers.facebook.com → «Parla Italiano Page Bot» → Use cases → Messenger → Customize → Instagram settings (or Permissions: `instagram_basic`, `instagram_manage_messages`) | Both permissions listed as "Ready for testing" |
| 3 | Instagram webhook | same place → Webhooks → object **Instagram** → same callback URL and verify token → subscribe `messages`, `messaging_postbacks`, `message_reactions` (optional) | "Verify and save" succeeds; fields show Subscribed |
| 4 | New Page token | Generate access tokens → the Page (it now lists the linked Instagram account) | Token Debugger shows `instagram_manage_messages`; paste it into `META_PAGE_ACCESS_TOKEN` |
| 5 | `.env` | your PC | `INSTAGRAM_ENABLED=true` (+ `META_IG_ACCOUNT_ID` if you have it) |
| 6 | Update and restart the bot | `git pull` in the bot folder, then restart it | `/health` shows `"instagram": true` |
| 7 | Switch off the duplicate greeting | Business Suite → Inbox → Automations → **Auto reply** → Off | Only the bot answers Instagram DMs |
| 8 | No-role test | DM @italianoconprofmarco from an Instagram account with no role on the app | The bot answers. If nothing reaches the bot, Instagram needs Advanced Access (App Review) for `instagram_manage_messages`: turn **Auto reply back on** until then |

## Rules the bot already follows

- It replies only inside Meta's 24-hour window after the customer's last message. Its last follow-up goes out
  before 24 hours; after that it alerts a person instead.
- It doesn't use message tags. A person answering after 24 hours does so from the Business Suite inbox.

## Sources

- Messenger Platform overview: https://developers.facebook.com/documentation/business-messaging/messenger-platform/overview
- Messenger webhooks (permissions, access levels, signatures): https://developers.facebook.com/docs/messenger-platform/webhooks
- Message echoes (`app_id`, `metadata`): https://developers.facebook.com/docs/messenger-platform/reference/webhook-events/message-echoes/
- App modes (development mode only reaches people with a role): https://developers.facebook.com/docs/development/build-and-test/app-modes/
- Permissions reference: https://developers.facebook.com/docs/permissions/
- 24-hour window: https://developers.facebook.com/docs/messenger-platform/policy/policy-overview/
- Private replies: https://developers.facebook.com/docs/messenger-platform/discovery/private-replies/
- Custom labels API: https://developers.facebook.com/docs/messenger-platform/identity/custom-labels/
- Graph API versions (v26.0, released 29 July 2026): https://developers.facebook.com/docs/graph-api/changelog/versions/

Checked on 3 October 2026.
