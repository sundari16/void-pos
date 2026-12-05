# Marketing: texts and emails to your customers

Back office, **Marketing**. Send an offer to customers who said yes to offers when they ordered, see
what was sent, and let anyone opt out with one tap.

## Sending a campaign

1. Choose **Text message** or **Email** (an email needs a subject).
2. Write the message. `{name}` becomes the customer's first name.
3. Choose who gets it. The list only ever holds customers of this venue who opted in and have a
   phone number (for texts) or an email address (for emails). On top of that you can pick everyone,
   people who ordered in the last N days, people who have not ordered in the last N days, people
   with at least N orders, or at least N loyalty points. The count updates as you change it.
4. Check the preview, and **Send a test** to your own phone or email first.
5. **Send**. A box tells you how many people will get it and whether messages really go out. A
   campaign can only be sent once, and the same phone number or email address is only contacted
   once per campaign.

**Past campaigns** lists everything sent. Open one to see each person, the number or address used,
and whether it went through.

## What every message includes

- The name of your business (set under **Venue**; it falls back to the venue name).
- A way to stop: every text ends with an opt-out line and link, every email has an unsubscribe link
  in its footer. Australian spam rules require both.

Someone who opens the link sees a page saying they are unsubscribed, with a button to undo it. They
are removed from every future campaign straight away. On **Customers** you can see who is opted in
and opt a customer out yourself (for example when they ask you in person).

## Setting it up

Until you connect Twilio (texts) or SendGrid (emails), the shop uses a **log-only sender**: the
screen says so, and nothing is really sent. Test it that way first.

Settings (in the shop's `.env`):

| Setting | What it does |
| --- | --- |
| `VOIDPOS_MARKETING_SMS_SENDER=twilio` plus `VOIDPOS_TWILIO_ACCOUNT_SID`, `_AUTH_TOKEN`, `_FROM_NUMBER` | Real texts |
| `VOIDPOS_MARKETING_EMAIL_SENDER=sendgrid` plus `VOIDPOS_SENDGRID_API_KEY`, `_FROM_EMAIL` | Real emails |
| `VOIDPOS_PUBLIC_WEB_URL` (for example `https://orders.mycurryhouse.com.au`) | The address unsubscribe links point to. If it is not set, the links only work on the shop's own network and the Marketing screen warns you |
| `VOIDPOS_UNSUBSCRIBE_SECRET` (optional) | Signs the unsubscribe links. If you leave it out, a key is derived from the admin token. Changing it makes older links stop working |

The `void-pos send-campaign` command still works as before, but it does not record a history. Use
the Marketing screen for anything you want to keep track of.
