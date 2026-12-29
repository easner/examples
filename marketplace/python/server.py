import base64
import hashlib
import json
import os
import secrets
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

# The seller signed in to your marketplace. Use your own sign-in here.
user = {"reference": "seller_42", "name": "Ada Obi", "email": "ada@example.com"}

# A file stands in for your database.
FILE = Path("sellers.json")


def read():
    return json.loads(FILE.read_text()) if FILE.exists() else {}


def save(data):
    FILE.write_text(json.dumps(data, indent=2))


def page(request):
    request.reply(200, Path("../page.html").read_bytes(), Content_Type="text/html")


def payee_id():
    """Adds the seller to Easner the first time. The same reference returns the same payee."""
    data = read()
    if "payee" not in data:
        data["payee"] = easner.payees.create(**user).id
        save(data)
    return data["payee"]


def seller(request):
    payee = easner.payees.retrieve(payee_id())
    balance = easner.payees.balance(payee_id())
    request.json({"linked": payee.status == "linked", "earned": balance.available, "withdrawable": balance.withdrawable})


def sale(request):
    # Your order code calls this when a sale is final. Recording what someone earned moves no money.
    reference = f"sale_{uuid.uuid4()}"
    easner.credits.create(payee_id(), amount=4000, reference=reference, idempotency_key=reference)
    # Test money, so a withdrawal has something to leave from. In live, you fund your balance in the Console.
    if os.environ["EASNER_SECRET_KEY"].startswith("easner_sk_test_"):
        easner.test_helpers.fund_balance(amount=4000)
    request.redirect("/")


def connect(request):
    verifier = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = str(uuid.uuid4())
    session = easner.link_sessions.create(
        payee=payee_id(), code_challenge=challenge, state=state, redirect_uri=f"{site}/easner/return"
    )
    save({**read(), "link": {"session": session.id, "verifier": verifier, "state": state}})
    request.json({"client_secret": session.client_secret})


def came_back(request):
    # Easner sends them back here after they approve.
    data = read()
    link = data.pop("link", None)
    if not link or request.query.get("state") != link["state"]:
        return request.json({"error": "This link is not the one we started. Connect again."}, 400)
    # A test approval has no code and no account: the payee is already linked. A real one always has both.
    code, account = request.query.get("code"), None
    if code:
        account = easner.link_sessions.redeem(link["session"], code=code, code_verifier=link["verifier"]).account
    save({**data, "account": account})
    request.redirect("/")


def withdraw(request):
    session = easner.payout_sessions.create(payee=payee_id(), source="payee_balance")
    request.json({"client_secret": session.client_secret})


def webhooks(request):
    try:
        event = construct_webhook_event(
            request.body, request.headers.get("easner-signature"), os.environ.get("EASNER_WEBHOOK_SECRET", "")
        )
    except EasnerError:
        return request.reply(400)
    if event.type == "payout.completed":
        print(f"Paid {event.data.payee}: ${event.data.amount / 100:.2f}")
    request.reply(200)


routes = {
    "GET /": page,
    "GET /seller": seller,
    "POST /sale": sale,
    "POST /connect": connect,
    "GET /easner/return": came_back,
    "POST /withdraw": withdraw,
    "POST /webhooks": webhooks,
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

