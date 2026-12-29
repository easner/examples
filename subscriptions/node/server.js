import http from "node:http"
import fs from "node:fs"
import { Easner, EasnerError, constructWebhookEvent } from "@easner/node"

const easner = new Easner({ apiKey: process.env.EASNER_SECRET_KEY, baseUrl: process.env.EASNER_BASE_URL })
const site = process.env.SITE_URL ?? "http://localhost:4242"

// The person signed in to your app. Use your own sign-in here.
const user = { id: "user_42", email: "ada@example.com" }

// A file stands in for your database.
const FILE = "accounts.json"
const read = () => (fs.existsSync(FILE) ? JSON.parse(fs.readFileSync(FILE, "utf8")) : { accounts: {}, events: [] })
const save = (data) => fs.writeFileSync(FILE, JSON.stringify(data, null, 2))

/** Copies the subscription as it is now, so events that arrive late or out of order do no harm. */
async function refresh(subscriptionId) {
  const subscription = await easner.subscriptions.retrieve(subscriptionId)
  const data = read()
  const account = Object.values(data.accounts).find((a) => a.subscription === subscriptionId)
  if (account) Object.assign(account, { status: subscription.status, seats: subscription.quantity })
  save(data)
}

async function join(userId, subscriptionId) {
  const data = read()
  data.accounts[userId] = { ...data.accounts[userId], subscription: subscriptionId }
  save(data)
  await refresh(subscriptionId)
}

const routes = {
  "GET /": ({ res }) => res.writeHead(200, { "content-type": "text/html" }).end(fs.readFileSync("../page.html")),

  "POST /subscribe": async ({ body, redirect }) => {
    const seats = Math.min(50, Math.max(1, Math.trunc(Number(new URLSearchParams(body.toString()).get("seats"))) || 1))
    const session = await easner.checkout.sessions.create({
      mode: "subscription",
      line_items: [{ name: "Team plan", amount: 1200, quantity: seats }],
      recurring: { interval: "month" },
      trial_days: 14,
      customer_email: user.email,
      success_url: `${site}/?welcome=1`,
      cancel_url: site,
      metadata: { user_id: user.id },
    })
    const data = read()
    data.accounts[user.id] = { ...data.accounts[user.id], session: session.id }
    save(data)
    redirect(session.url)
  },

  "POST /webhooks": async ({ req, res, body }) => {
    let event
    try {
      event = constructWebhookEvent(body, req.headers["easner-signature"], process.env.EASNER_WEBHOOK_SECRET ?? "")
    } catch {
      return res.writeHead(400).end()
    }
    // The same event can arrive twice.
    if (read().events.includes(event.id)) return res.writeHead(200).end()
    if (event.type === "checkout.completed" && event.data.subscription_id && event.data.metadata?.user_id) {
      await join(event.data.metadata.user_id, event.data.subscription_id)
    } else if (["subscription.updated", "subscription.canceled", "subscription.payment_failed"].includes(event.type)) {
      await refresh(event.data.subscription_id)
    }
    const data = read()
    data.events.push(event.id)
    save(data)
    res.writeHead(200).end()
  },

  "GET /account": async ({ json }) => {
    let account = read().accounts[user.id]
    // The webhook turns the plan on. Asking Easner too means this also works before you add one.
    if (account?.session && !account.subscription) {
      const session = await easner.checkout.sessions.retrieve(account.session)
      if (session.status === "complete" && session.subscription_id) {
        await join(user.id, session.subscription_id)
        account = read().accounts[user.id]
      }
    }
    json({ status: account?.status ?? "none", seats: account?.seats ?? null })
  },

  // They change their card, seats or plan on Easner's page. Turn it on in Settings, Payments.
  "POST /billing": async ({ redirect }) => {
    const portal = await easner.customerPortal.sessions.create({ customer_email: user.email, return_url: site })
    redirect(portal.url)
  },
}

http.createServer(async (req, res) => {
  const url = new URL(req.url, site)
  const chunks = []
  for await (const chunk of req) chunks.push(chunk)
  const body = Buffer.concat(chunks)
  const json = (value, status = 200) => res.writeHead(status, { "content-type": "application/json" }).end(JSON.stringify(value))
  const redirect = (to) => res.writeHead(303, { location: to }).end()
  try {
    const route = routes[`${req.method} ${url.pathname}`]
    if (!route) return json({ error: "Not found" }, 404)
    await route({ req, res, url, body, json, redirect })
  } catch (error) {
    // The code says what to do: https://docs.easner.com/errors
    if (!(error instanceof EasnerError)) console.error(error)
    else console.error(error.code, error.message, error.meta.requestId)
    json({ error: "Something went wrong. Try again." }, 500)
  }
}).listen(Number(new URL(site).port || 4242), () => console.log(`Open ${site}`))

