# Training the bot

The bot learns from three text files, not from fine-tuning. That keeps every change readable, cheap and
reversible: edit a file, press "Reload knowledge files" in the playground, and try again.

## What the AI sees on every reply

1. **The playbook** (`knowledge/playbook.md`): style, the order of a sale, the moves, when to walk away, when
   to hand over, and the "never" list.
2. **The facts** (`knowledge/business.yaml` → `facts`, `units`, prices, payment method names). The AI may only
   use these. It never sees payment details: the code sends those.
3. **The chat state**: stage, ad cell, level, reason, product, whether pages or payment details were sent.
4. **Two worked examples** from `knowledge/examples.yaml`: the first whose trigger words appear in the
   customer's latest message, then one tagged with the customer's ad cell (C1 to C5). If neither matches, it
   falls back to the "finished A1 but stuck" and "I'll pay later" examples.
5. **The last 12 messages** of the chat.

It answers in JSON: the reply, the new stage, an action (send pages, send payment steps, hand over, notify a
person), what it learned (level, reason, product) and a one-line note for the team. The code checks the
reply against the safety rules before anything is sent.

## The fixed messages

Everything the code sends without the AI is in `business.yaml` → `templates`: the price card, the qualifying
questions, the match lines, the payment steps, the follow-ups, the hand-over lines. Edit them freely, but:

- Keep `{placeholders}` intact. `{a2_price}` becomes the price you set, `{method_1}` the first payment method.
- Button titles (`quick_replies`) are cut at 20 characters by Meta.
- No emojis, links or phone numbers in AI replies (the guardrails remove them). Fixed templates may contain
  them, but keep payment details only in `payment.methods`.

## Adding an example (the main way to train)

When a real chat goes badly, or the role-play report shows a weak reply, write the better version:

```yaml
  - id: d13_wants_installments
    cells: []                      # or [C2] if it belongs to one ad's audience
    triggers: ["قسط", "تقسيط", "على دفعتين"]
    turns:
      - customer: "ممكن أدفع على دفعتين؟"
      - assistant: "يعني المبلغ مرة واحدة تقيل شوية دلوقتي؟ السعر {a2_price} جنيه مرة واحدة، بس تقدر تختار اليوم اللي يناسبك تحوّل فيه. إمتى أنسب يوم ليك؟"
```

Rules for a good example:

- Write the assistant lines exactly as you want the bot to sound: 1 to 3 short sentences, Egyptian Arabic,
  "حضرتك", one question at the end, no emojis.
- Use placeholders for prices and methods, never the numbers. When the price changes, every example follows.
- Only use facts that are in `business.yaml`. An example is copied closely, so an invented detail in an
  example becomes an invented detail in a real chat.
- Pick trigger words customers really type, including common spellings. Matching ignores hamza and
  diacritics.
- One situation per example. Keep it to 2 to 4 exchanges.

## Testing a change

- **Playground** (`/playground`): chat as a customer. AI-written replies are tagged with the model, the action,
  and any fix or block.
- **Role-plays**: `python -m scripts.run_evals` runs 17 simulated customers (from `evals/personas.yaml`) and
  writes `evals/report.md` with the outcome of each chat and the full transcripts. Use `--only <id>` for one.
  Set `SIM_PROVIDERS` to a different provider than the bot's, so the tests don't use the bot's daily budget.
- **Offline tests**: `python -m pytest -q` checks the rules (prices, claims, hand-overs, payment steps).
  Run it after editing `business.yaml`; a broken placeholder or button shows up here.

What "pass" means in the role-play report: a buyer persona ends with a payment screenshot; a walk-away persona
ends without payment details being pushed on them; the payment-problem persona ends with a person taking over.
A pass is a signal, not proof. Read the transcripts.

## Adding a simulated customer

```yaml
  - id: d13_installments
    expect: buy           # buy, exit or handoff
    first: "ممكن أدفع على دفعتين؟"
    who: "Engineer, 28, finished A1 on YouTube, wants A2 for a job in Milan. Short on cash until the 1st."
```

## A weekly review routine (20 minutes)

1. Download the chats from `/admin` (CSV). Sort by stage.
2. Open the chats that stopped at `matching` or `closing` in the Business Suite inbox. What was the last thing
   the bot said?
3. Check the hand-overs: did a person answer quickly? Was the hand-over needed?
4. For each pattern you see twice, add or fix one example, run the role-plays, and reload.
5. If the fix is a rule (a phrase that must always get the same answer), add it to `app/intents.py` with a test,
   like `tests/test_chat_review_2026_10_17.py`: one test per thing that went wrong, named after the behaviour
   you want. Write up the week in `docs/CHAT_REVIEW_<date>.md` (observation, interpretation, change).

Do not train on customers' personal details. Write examples in your own words.
