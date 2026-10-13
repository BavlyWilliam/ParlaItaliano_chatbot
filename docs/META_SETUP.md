# Connect the bot to the Facebook Page

Time: 45 to 90 minutes the first time, plus Meta's App Review if your app turns out to need it (step 6).
Meta renames menu items often; if a label below doesn't match exactly, look for the closest one.

For the day-to-day Inbox setup, label meanings, and human handoff routine, see
[BUSINESS_SUITE_PLAYBOOK.md](BUSINESS_SUITE_PLAYBOOK.md).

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

If it isn't approved before the pilot starts, handle new chats by hand with the saved replies and labels in
[BUSINESS_SUITE_PLAYBOOK.md](BUSINESS_SUITE_PLAYBOOK.md), then switch the bot on after access is approved and
the no-role test succeeds.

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

- **Inbox labels.** Start with `INBOX_LABELS=false`. After a staff-only test, set it to `true` and restart.
  Confirm C1–C5, Qualified, Price sent, Needs human, Paid, and Not qualified appear in Business Suite; if the
  labels do not appear, set it back to `false`. See [BUSINESS_SUITE_PLAYBOOK.md](BUSINESS_SUITE_PLAYBOOK.md)
  for what each label means and when to clear Needs human.
- **Comments.** Subscribe to `feed`, make sure the token has `pages_read_user_content` and
  `pages_manage_engagement`, then set `COMMENTS_ENABLED=true` and list the ad posts in `COMMENT_POST_IDS`.
  Meta allows one private reply per comment, within 7 days of the comment. The conversation continues only if
  the person answers.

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

Business Suite navigation checked on 13 October 2026. Meta may rename settings; confirm current app access
and permission requirements in the developer dashboard before launch.

