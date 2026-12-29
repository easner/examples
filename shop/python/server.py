import json
import os
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from easner import Easner, EasnerError, construct_webhook_event

easner = Easner(
    os.environ["EASNER_SECRET_KEY"],
    base_url=os.environ.get("EASNER_BASE_URL", "https://api.easner.com/v1"),
)
site = os.environ.get("SITE_URL", "http://localhost:4242")

# A file stands in for your database.
FILE = Path("orders.json")


def read():
    return json.loads(FILE.read_text()) if FILE.exists() else {"orders": {}, "events": []}


def save(data):
    FILE.write_text(json.dumps(data, indent=2))


def number(request, name, most):
    """A whole number from the form, between 1 and the most you allow."""
    text = parse_qs(request.body.decode()).get(name, ["1"])[0]
    return min(most, max(1, int(text))) if text.isdecimal() else 1


def page(request):
    request.reply(200, Path("../page.html").read_bytes(), Content_Type="text/html")


def mark_paid(order_id, event=None):
    data = read()
    # The same event can arrive twice.
    if event in data["events"]:
        return
    if event:
        data["events"].append(event)
    if order_id in data["orders"]:
        data["orders"][order_id]["status"] = "paid"  # Send the order from here.
    save(data)


def checkout(request):
    quantity = number(request, "quantity", 10)
    order_id = f"ord_{uuid.uuid4()}"
    session = easner.checkout.sessions.create(
        # The price is set here, never taken from the page.
        line_items=[{"name": "House blend, 1 kg", "amount": 2400, "quantity": quantity}],
        success_url=f"{site}/?order={order_id}",
        cancel_url=site,
        metadata={"order_id": order_id},
        idempotency_key=f"checkout-{order_id}",
    )
    data = read()
    data["orders"][order_id] = {"status": "open", "quantity": quantity, "session": session.id}
    save(data)
    request.redirect(session.url)


def webhooks(request):
    try:
        event = construct_webhook_event(
            request.body, request.headers.get("easner-signature"), os.environ.get("EASNER_WEBHOOK_SECRET", "")
        )
    except EasnerError:
        return request.reply(400)
    if event.type == "checkout.completed" and (event.data.get("metadata") or {}).get("order_id"):
        mark_paid(event.data.metadata.order_id, event.id)
    request.reply(200)


def order(request):
    order_id = request.query.get("id")
    found = read()["orders"].get(order_id)
    if not found:
        return request.json({"status": "unknown"}, 404)
    # The webhook marks it paid. Asking Easner too means this also works before you add one.
    if found["status"] != "paid" and easner.checkout.sessions.retrieve(found["session"]).payment_status == "paid":
        mark_paid(order_id)
        return request.json({"status": "paid"})
    request.json({"status": found["status"]})


routes = {
    "GET /": page,
    "POST /checkout": checkout,
    "POST /webhooks": webhooks,
    "GET /order": order,
}


class Server(BaseHTTPRequestHandler):
    def reply(self, status, body=b"", **headers):
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def json(self, value, status=200):
        self.reply(status, json.dumps(value).encode(), Content_Type="application/json")

    def redirect(self, to):
        self.reply(303, Location=to)

    def handle_route(self):
        url = urlsplit(self.path)
        self.query = {name: values[0] for name, values in parse_qs(url.query).items()}
        self.body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        route = routes.get(f"{self.command} {url.path}")
        if route is None:
            return self.json({"error": "Not found"}, 404)
        try:
            route(self)
        except EasnerError as error:
            # The code says what to do: https://docs.easner.com/errors
            print(error.code, error.message, error.meta.request_id)
            self.json({"error": "Something went wrong. Try again."}, 500)

    do_GET = do_POST = handle_route


if __name__ == "__main__":
    port = urlsplit(site).port or 4242
    print(f"Open {site}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Server).serve_forever()

