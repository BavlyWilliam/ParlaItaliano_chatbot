# Messenger review, 11–17 October 2026

Source: the Page's Business Suite inbox, every conversation with activity from Sunday 11 to Saturday 17 October,
read on 17 October. WhatsApp isn't connected to the inbox, so the one confirmed sale (closed on WhatsApp) isn't
visible here. Names are left out of this file; the Desk has them.

## The numbers

| What | Count | How it was counted |
| --- | --- | --- |
| Conversations | 37 | All Messenger chats with a message in the 7 days |
| Not sales leads | 2 | "Ciao"; a request for another teacher's phone number |
| Leads | 35 | 37 − 2 |
| Opened with one of Meta's suggested questions | ≈24 | «كم سعر الدورة التدريبية؟», «ما هي الكتب…», «هل يمكنني… كل يوم؟», «ما تكلفة الخدمات…», «ممكن تفاصيل أكثر» |
| **Never got a price, in text or image** | **20 of 35 (57%)** | 16 of the 20 had asked for the price, the books or details |
| Got the price in the first human reply | 2 of 33 | 33 got any human reply |
| Asked "why" or "what's your goal" before any price, then went silent | 4 | |
| Asked where we are / for an offline course | 3 | Place and price never given together; 2 more were offered the centre |
| Asked for lessons every day | 5 | Meta's suggested question |
| Said their level or named a book | 10 | **8 beginners** (6 said "from zero", 2 asked for A1), 2 with some Italian |
| Payment details sent | 3 (+1 Meta order for EGP 300) | Amount in the same message: 1 |
| Promised a time to pay | 1 | «بكرة الصباح… احولك الفلوس ٣٥٠»; follow-up came the next afternoon as «جاهزين؟»; no reply |
| Said no | 2 | Not eligible for the institute (age); "busy" |
| Said "too expensive" | 0 | |
| Paid in Messenger | 0 | 1 sale closed on WhatsApp |
| Median first-reply time | about 2 h 40 min | 13 chats where both times are visible; 4 of 13 waited 14 h or more (overnight) |
| Different offers quoted | 6+ | 4 sessions vs "8 free lectures"; 1 h vs 1.5 h; 350 vs a Meta order for 300; "private" vs group |

## Observation → interpretation → action

| # | Observation | Interpretation (not proven) | Change in the bot |
| --- | --- | --- | --- |
| 1 | 20 of 35 never saw a price | The funnel leaks at step one, not at the price | Every Meta suggested question gets the price card from code, at once, with no AI call |
| 2 | Often two suggested questions arrive together | A second card would look like a broken bot | The exact second tap within 3 minutes is skipped; "every day" adds one line instead |
| 3 | 8 of 10 who said their level or named a book were beginners | The ads bring beginners, so A1 is the main product | First question is "from zero or studied before?"; «هبدأ من الصفر» is the first button |
| 4 | 3 asked for the centre or the place; 2 more were offered it | Offline demand is real and was answered with more questions | «كورس في السنتر» button and offline keywords → place, price, online alternative, then name/age/WhatsApp → person with an alert |
| 5 | A beginner got the level test instead of a price, then said he was busy | The test adds a step for people who don't need it | Test link only for «درست شوية» or a typed «اختبار»; «اختبار القبول» is not our test |
| 6 | "Tomorrow morning I'll transfer" was followed up the next afternoon with «جاهزين؟» | A commitment with a time was the hottest lead of the week | The bot confirms the time, sends nothing before it, and at that time sends the amount and the number; past 24 h it alerts a person |
| 7 | "Both books" got the payment number with no amount | No books-only price existed | «الكتابين» / «الاتنين» → bundle; the payment message quotes 600 |
| 8 | Voice notes waited 3.5 hours | The bot can't hear them | It still asks to type, and now alerts a person at once |
| 9 | Session facts differed between chats | Customers hear different deals | One set of facts: groups of up to 8, Saturday 12:00, 1 hour, Google Classroom; written test 20 minutes |
| 10 | The two A2 sample images had wrong file names in business.yaml | Every A2 "send pages" would have failed | Paths fixed; a test checks the files exist; `/admin` warnings list missing files |

## Not fixable in code

- **Speed.** The median human reply was about 2 h 40 min and overnight chats waited 14–19 h. Only a live bot
  (or someone on shift) fixes this. This is the largest single cause, and it's why going live matters more
  than any wording change.
- **Meta's suggested questions.** Replace them in Ads Manager with buttons that classify the lead
  («هبدأ من الصفر», «خلصت A1», «كورس في السنتر», «اختبار مستوى مجاني») and change the English greeting to Arabic.
- **Most of the follow-up list from 12 Oct wasn't sent.** 24 leads have had no message from either side since
  Monday 12 Oct. They're past Meta's 24-hour window, so only a person can write, from the inbox, and Meta allows
  that for 7 days after the customer's last message: until about Monday 19 Oct for most of them.
- **Attribution of the WhatsApp sale.** Log it in the Desk under the Messenger chat it came from, with the ad
  as the source, so cost per sale can be worked out.

## How to check the changes

```bash
python -m pytest -q tests/test_chat_review_2026_10_17.py   # 34 tests, one per behaviour above
python -m scripts.run_evals --only w1_icebreaker_beginner_tourism   # real-model role-play (needs a key)
```
