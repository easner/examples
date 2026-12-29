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

# The person signed in to your app. Use your own sign-in here.
user = {"id": "user_42", "email": "ada@example.com"}

# A file stands in for your database.
FILE = Path("accounts.json")


def read():
    return json.loads(FILE.read_text()) if FILE.exists() else {"accounts": {}, "events": []}


def save(data):
    FILE.write_text(json.dumps(data, indent=2))


def number(request, name, most):
    """A whole number from the form, between 1 and the most you allow."""
    text = parse_qs(request.body.decode()).get(name, ["1"])[0]
    return min(most, max(1, int(text))) if text.isdecimal() else 1


def page(request):
    request.reply(200, Path("../page.html").read_bytes(), Content_Type="text/html")


def refresh(subscription_id):
    """Copies the subscription as it is now, so events that arrive late or out of order do no harm."""
    subscription = easner.subscriptions.retrieve(subscription_id)
    data = read()
    for account in data["accounts"].values():
        if account.get("subscription") == subscription_id:
            account.update(status=subscription.status, seats=subscription.quantity)
    save(data)


def join(user_id, subscription_id):
    data = read()
    data["accounts"].setdefault(user_id, {})["subscription"] = subscription_id
    save(data)
    refresh(subscription_id)


def subscribe(request):
    session = easner.checkout.sessions.create(
        mode="subscription",
        line_items=[{"name": "Team plan", "amount": 1200, "quantity": number(request, "seats", 50)}],
        recurring={"interval": "month"},
        trial_days=14,
        customer_email=user["email"],
        success_url=f"{site}/?welcome=1",
        cancel_url=site,
        metadata={"user_id": user["id"]},
    )
    data = read()
    data["accounts"].setdefault(user["id"], {})["session"] = session.id
    save(data)
    request.redirect(session.url)


def webhooks(request):
    try:
        event = construct_webhook_event(
            request.body, request.headers.get("easner-signature"), os.environ.get("EASNER_WEBHOOK_SECRET", "")
        )
    except EasnerError:
        return request.reply(400)
    # The same event can arrive twice.
    if event.id in read()["events"]:
        return request.reply(200)
    user_id = (event.data.get("metadata") or {}).get("user_id")
    if event.type == "checkout.completed" and event.data.get("subscription_id") and user_id:
        join(user_id, event.data.subscription_id)
    elif event.type in ("subscription.updated", "subscription.canceled", "subscription.payment_failed"):
        refresh(event.data.subscription_id)
    data = read()
    data["events"].append(event.id)
    save(data)
    request.reply(200)


def account(request):
    mine = read()["accounts"].get(user["id"], {})
    # The webhook turns the plan on. Asking Easner too means this also works before you add one.
    if mine.get("session") and not mine.get("subscription"):
        session = easner.checkout.sessions.retrieve(mine["session"])
        if session.status == "complete" and session.subscription_id:
            join(user["id"], session.subscription_id)
            mine = read()["accounts"][user["id"]]
    request.json({"status": mine.get("status", "none"), "seats": mine.get("seats")})


def billing(request):
    # They change their card, seats or plan on Easner's page. Turn it on in Settings, Payments.
    portal = easner.customer_portal.sessions.create(customer_email=user["email"], return_url=site)
    request.redirect(portal.url)


routes = {
    "GET /": page,
    "POST /subscribe": subscribe,
    "POST /webhooks": webhooks,
    "GET /account": account,
    "POST /billing": billing,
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

