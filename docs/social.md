# Social posts (Facebook and Instagram)

The back office has a **Social** page (`/admin/social`). You pick a dish or a theme and a
tone, get a few wordings, change one, add a picture address, and post to Facebook,
Instagram or both. Every post, draft, success and failure is kept in the history.

Writing the wording costs nothing and calls no outside service. It is built from templates
with your venue name, a sensible set of hashtags, and the dish price from your menu.

## Out of the box nothing is published

Until you finish the setup below, posting is **log only**: pressing Post writes the post to
the server's log and goes nowhere. The page says so in a yellow box, the button reads
"Post (log only)", and the history marks those posts "Logged only. Nothing was published."
That lets you try everything with no accounts.

## What each network needs

- **Facebook**: text alone is fine. A picture and a link are optional.
- **Instagram**: a picture is required. It must be a **JPEG** at a public web address (not
  a page, not a link that needs a login). A caption holds up to 2,200 characters, 30
  hashtags and 20 @ mentions. Links in a caption are not clickable on Instagram. A square
  photo always works; the shape must be between 4:5 and 1.91:1.

Meta fetches the picture itself, so host it somewhere public (your website, or a file link
that opens the photo directly).

## Switching real posting on, step by step

You need to be an administrator of the Facebook Page.

1. **A Facebook Page** for the venue. Note its name.
2. **An Instagram professional account** (Business or Creator) for the venue. In the
   Instagram app: Settings, Account type and tools, switch to a professional account.
3. **Link them.** On the Facebook Page: Settings, Linked accounts (or "Instagram"), connect
   the Instagram account.
4. **A Meta developer account** at developers.facebook.com (log in with the Facebook
   account that administers the Page, and accept the developer terms).
5. **Create an app** there ("Create app", type Business). You can leave it in
   **Development mode**: people with a role on the app (you, as its admin) can post to their
   own Page and Instagram account without Meta's app review. Review is only needed to let
   other people's accounts use your app.
6. **Get a user token** in the Graph API Explorer (developers.facebook.com/tools/explorer):
   choose your app, "Get User Access Token", and tick these permissions:
   `pages_show_list`, `pages_manage_posts`, `pages_read_engagement`, `instagram_basic`,
   `instagram_content_publish`. Approve the dialogs, choosing your Page and Instagram
   account.
7. **Make it long-lived, then get the Page token.** Exchange the user token for a long-lived
   one (Access Token Debugger, "Extend Access Token", or the `fb_exchange_token` request in
   Meta's docs). In the Explorer, call `GET /me/accounts` with the long-lived token. The
   entry for your Page holds the **Page id** (`id`) and the **Page access token**
   (`access_token`). A Page token made from a long-lived user token does not expire on a
   timer.
8. **Find the Instagram account id.** Call `GET /<page id>?fields=instagram_business_account`
   with the Page token. The `id` inside is the **Instagram account id**.
9. **Put them in the server's settings** (the same `.env` as `VOIDPOS_ADMIN_TOKEN`), then
   restart the server:

   ```
   VOIDPOS_SOCIAL_POSTER=meta
   VOIDPOS_META_PAGE_ID=<the Page id>
   VOIDPOS_META_INSTAGRAM_ACCOUNT_ID=<the Instagram account id>
   VOIDPOS_META_PAGE_ACCESS_TOKEN=<the Page access token>
   ```

   The token is a secret. Keep it only here: Void POS never shows it on a page, never
   returns it from the API and never writes it to the log. Leave
   `VOIDPOS_META_INSTAGRAM_ACCOUNT_ID` out to post to Facebook only.
10. **Check the Social page.** The yellow box is gone and it says "Posting for real through
    Meta", with Facebook and Instagram each marked set up or not. Make a small test post.
    You can delete it on Facebook or Instagram afterwards (Void POS cannot delete a
    published post).

The server talks to Graph API version **v27.0** (the current version when this was written,
December 2026). `VOIDPOS_META_GRAPH_VERSION` changes it if Meta retires that version.

## When a post fails

The history shows the reason in plain words, and **Try again** is on the row. Common ones:

- **The access token has expired or is no longer valid.** Repeat steps 6 to 7 and update
  `VOIDPOS_META_PAGE_ACCESS_TOKEN`. This also happens if the Facebook password is changed or
  the app is removed.
- **The token isn't allowed to post.** A permission from step 6 was not ticked, or the
  person is not allowed to create content on the Page. Instagram also needs the account to be
  professional and linked to the Page.
- **Instagram couldn't fetch the image.** The picture address is private, is a web page
  rather than the photo, or is not a JPEG.
- **Limits.** Instagram allows a limited number of posts through the API each day.

If the message says it couldn't reach Meta, look at the Facebook or Instagram page before
trying again, in case the post did go out.

## Not included

Scheduling a post for later, making pictures, and reading comments or insights.
