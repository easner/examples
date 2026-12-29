import http from "node:http"
import fs from "node:fs"
import { Easner, EasnerError, constructWebhookEvent } from "@easner/node"

const easner = new Easner({ apiKey: process.env.EASNER_SECRET_KEY, baseUrl: process.env.EASNER_BASE_URL })
const site = process.env.SITE_URL ?? "http://localhost:4242"

// A file stands in for your database.
const FILE = "orders.json"
const read = () => (fs.existsSync(FILE) ? JSON.parse(fs.readFileSync(FILE, "utf8")) : { orders: {}, events: [] })
const save = (data) => fs.writeFileSync(FILE, JSON.stringify(data, null, 2))

function markPaid(orderId, event) {
  const data = read()
  // The same event can arrive twice.
  if (event && data.events.includes(event)) return
  if (event) data.events.push(event)
  if (data.orders[orderId]) data.orders[orderId].status = "paid" // Send the order from here.
  save(data)
}

const routes = {
  "GET /": ({ res }) => res.writeHead(200, { "content-type": "text/html" }).end(fs.readFileSync("../page.html")),

  "POST /checkout": async ({ body, redirect }) => {
    const quantity = Math.min(10, Math.max(1, Math.trunc(Number(new URLSearchParams(body.toString()).get("quantity"))) || 1))
    const id = `ord_${crypto.randomUUID()}`
    const session = await easner.checkout.sessions.create(
      {
        // The price is set here, never taken from the page.
        line_items: [{ name: "House blend, 1 kg", amount: 2400, quantity }],
        success_url: `${site}/?order=${id}`,
        cancel_url: site,
        metadata: { order_id: id },
      },
      { idempotencyKey: `checkout-${id}` },
    )
    const data = read()
    data.orders[id] = { status: "open", quantity, session: session.id }
    save(data)
    redirect(session.url)
  },

  "POST /webhooks": ({ req, res, body }) => {
    let event
    try {
      event = constructWebhookEvent(body, req.headers["easner-signature"], process.env.EASNER_WEBHOOK_SECRET ?? "")
    } catch {
      return res.writeHead(400).end()
    }
    if (event.type === "checkout.completed" && event.data.metadata?.order_id) markPaid(event.data.metadata.order_id, event.id)
    res.writeHead(200).end()
  },

  "GET /order": async ({ url, json }) => {
    const id = url.searchParams.get("id")
    const order = read().orders[id]
    if (!order) return json({ status: "unknown" }, 404)
    // The webhook marks it paid. Asking Easner too means this also works before you add one.
    if (order.status !== "paid" && (await easner.checkout.sessions.retrieve(order.session)).payment_status === "paid") {
      markPaid(id)
      return json({ status: "paid" })
    }
    json({ status: order.status })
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

