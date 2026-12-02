# Sign in with Google for reply detection: one-time setup

Job Finder can read your Gmail inbox (read only) to mark replies, interviews and rejections. The alternative is an IMAP app password in Settings; that keeps working without any of this.

Google requires every app that signs people in to have its own OAuth client. The app does not ship one, so you create yours once (free, about 10 minutes). Nothing is sent to anyone but Google.

## What the app can and cannot do

- Scope requested: `https://www.googleapis.com/auth/gmail.readonly`. It can read mail. It cannot send, delete, label or mark mail as read.
- It reads the last 30 days of the inbox with the Gmail API (`messages.list` and `messages.get`) and feeds the same classifier as the app password path. The first 3 moves still wait for your yes.
- The token is kept only in `gmail_token.json` in the app's data folder (owner-only permissions). It is never logged or shown. "Sign out of Google" in Settings deletes the file. You can also revoke access at https://myaccount.google.com/permissions.

## Steps

1. Go to https://console.cloud.google.com and create a project (any name, for example "Job Finder").
2. **APIs & Services > Library**: search "Gmail API" and click Enable.
3. **APIs & Services > OAuth consent screen** (called "Google Auth Platform" in newer consoles):
   - User type: External.
   - App name, support email and developer email: yours.
   - Scopes: add `.../auth/gmail.readonly`.
   - Publishing status: leave it in **Testing**, and under **Test users** add your own Gmail address.
4. **APIs & Services > Credentials > Create credentials > OAuth client ID**, application type **Desktop app**. Copy the client ID and client secret (or download the JSON).
5. Give them to the app, either way:
   - add to the `.env` in the data folder:
     ```
     GMAIL_OAUTH_CLIENT_ID="...apps.googleusercontent.com"
     GMAIL_OAUTH_CLIENT_SECRET="..."
     ```
   - or save the downloaded JSON as `gmail_oauth_client.json` in the data folder.

   Environment variables of the same names also work.
6. Settings > Reply detection > **Sign in with Google**. Your browser opens, you approve read-only access, and the page says you can close the tab.

## Things to know

- **Test-user mode**: while the consent screen is in Testing, only the test users you added can sign in, and Google expires the refresh token after 7 days, so you sign in again weekly. That is fine for personal use.
- **Restricted scope**: `gmail.readonly` is a Google "restricted" scope. Taking the app out of Testing (so tokens last and anyone can sign in) requires Google's app verification and, for restricted scopes, an annual third-party security assessment. That is not needed for a single owner in test-user mode. Until verified, Google shows an "unverified app" warning: choose Advanced, then continue.
- The sign-in uses a loopback redirect (`http://127.0.0.1:<random port>`) with PKCE and a state check, in your normal browser.
- This was written against Google's documentation and tested with mocked Google endpoints. It has not been run against real Google; the first real sign-in needs your OAuth client.
