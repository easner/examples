import http from "node:http"
import fs from "node:fs"
import { Easner, EasnerError, constructWebhookEvent } from "@easner/node"

const easner = new Easner({ apiKey: process.env.EASNER_SECRET_KEY, baseUrl: process.env.EASNER_BASE_URL })
const site = process.env.SITE_URL ?? "http://localhost:4242"

// The seller signed in to your marketplace. Use your own sign-in here.
const user = { reference: "seller_42", name: "Ada Obi", email: "ada@example.com" }

// A file stands in for your database.
const FILE = "sellers.json"
const read = () => (fs.existsSync(FILE) ? JSON.parse(fs.readFileSync(FILE, "utf8")) : {})
const save = (data) => fs.writeFileSync(FILE, JSON.stringify(data, null, 2))

/** Adds the seller to Easner the first time. The same reference returns the same payee. */
async function payeeId() {
  const data = read()
  if (!data.payee) {
    data.payee = (await easner.payees.create(user)).id
    save(data)
  }
  return data.payee
}

const routes = {
  "GET /": ({ res }) => res.writeHead(200, { "content-type": "text/html" }).end(fs.readFileSync("../page.html")),

  "GET /seller": async ({ json }) => {
    const id = await payeeId()
    const [payee, balance] = await Promise.all([easner.payees.retrieve(id), easner.payees.balance(id)])
    json({ linked: payee.status === "linked", earned: balance.available, withdrawable: balance.withdrawable })
  },

  // Your order code calls this when a sale is final. Recording what someone earned moves no money.
  "POST /sale": async ({ redirect }) => {
    const id = await payeeId()
    const sale = `sale_${crypto.randomUUID()}`
    await easner.credits.create(id, { amount: 4000, reference: sale }, { idempotencyKey: sale })
    // Test money, so a withdrawal has something to leave from. In live, you fund your balance in the Console.
    if (process.env.EASNER_SECRET_KEY.startsWith("easner_sk_test_")) await easner.testHelpers.fundBalance({ amount: 4000 })
    redirect("/")
  },

  "POST /connect": async ({ json }) => {
    const verifier = Buffer.from(crypto.getRandomValues(new Uint8Array(32))).toString("base64url")
    const challenge = Buffer.from(await crypto.subtle.digest("SHA-256", Buffer.from(verifier))).toString("base64url")
    const state = crypto.randomUUID()
    const session = await easner.linkSessions.create({ payee: await payeeId(), code_challenge: challenge, state, redirect_uri: `${site}/easner/return` })
    save({ ...read(), link: { session: session.id, verifier, state } })
    json({ client_secret: session.client_secret })
  },

  // Easner sends them back here after they approve.
  "GET /easner/return": async ({ url, json, redirect }) => {
    const { link, ...data } = read()
    if (!link || url.searchParams.get("state") !== link.state) return json({ error: "This link is not the one we started. Connect again." }, 400)
    // A test approval has no code and no account: the payee is already linked. A real one always has both.
    const code = url.searchParams.get("code")
    const account = code ? (await easner.linkSessions.redeem(link.session, { code, code_verifier: link.verifier })).account : null
    save({ ...data, account })
    redirect("/")
  },

  "POST /withdraw": async ({ json }) => {
    const session = await easner.payoutSessions.create({ payee: await payeeId(), source: "payee_balance" })
    json({ client_secret: session.client_secret })
  },

  "POST /webhooks": ({ req, res, body }) => {
    try {
      const event = constructWebhookEvent(body, req.headers["easner-signature"], process.env.EASNER_WEBHOOK_SECRET ?? "")
      if (event.type === "payout.completed") console.log(`Paid ${event.data.payee}: $${(event.data.amount / 100).toFixed(2)}`)
      res.writeHead(200).end()
    } catch {
      res.writeHead(400).end()
    }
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

