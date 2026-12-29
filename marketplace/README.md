# Marketplace

Record what a seller earns, connect their Easner account, and let them withdraw. The page is `page.html`. The server is the same app in Node, Python and PHP, so keep the one you use.

## Run it

1. In the [Easner Console](https://business.easner.com), stay in **Test**. Open Settings, API keys, and create a key with **Connect** ticked. The business must be in Connect mode.
2. Start one of these, then open http://localhost:4242.

```bash
export EASNER_SECRET_KEY=easner_sk_test_…

cd node && npm install && npm start
cd python && pip install -r requirements.txt && python server.py
cd php && composer install && php -S localhost:4242 server.php
```

3. Make a test sale, press **Get paid with Easner**, then **Approve as a test payee**, then **Withdraw**.

Is there nothing to withdraw? In Connect settings, **Payout timing** may be **Automatically**: Easner then pays each person what’s available, at most once a day. Make another test sale, or choose **Payee requests**.

## Add webhooks

It works without them on your computer, because the server also asks Easner. For a real site, add them: people close tabs.

1. Give your computer a public address with a tunnel.
2. In Settings, Webhooks, add that address with `/webhooks` at the end, and tick `payout.completed`.
3. Start the server again with `EASNER_WEBHOOK_SECRET` set to the secret you were shown.

## Before you go live

- Use your own sign-in and database. This keeps one person and a file.
- Set `SITE_URL` to your address.

The guide behind it: [Pay people on your platform](https://docs.easner.com/pay-people).
