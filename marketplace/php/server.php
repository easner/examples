<?php

declare(strict_types=1);

require __DIR__ . "/vendor/autoload.php";

use Easner\Easner;
use Easner\EasnerException;
use Easner\Webhook;

$easner = new Easner(getenv("EASNER_SECRET_KEY") ?: "", baseUrl: getenv("EASNER_BASE_URL") ?: Easner::DEFAULT_BASE_URL);
$site = getenv("SITE_URL") ?: "http://localhost:4242";

function json(mixed $value, int $status = 200): void
{
    http_response_code($status);
    header("Content-Type: application/json");
    echo json_encode($value);
}

function redirect(string $to): void
{
    header("Location: " . $to, true, 303);
}

// The seller signed in to your marketplace. Use your own sign-in here.
$user = ["reference" => "seller_42", "name" => "Ada Obi", "email" => "ada@example.com"];

// A file stands in for your database.
function read(): array
{
    return is_file(__DIR__ . "/sellers.json") ? json_decode(file_get_contents(__DIR__ . "/sellers.json"), true) : [];
}

function save(array $data): void
{
    file_put_contents(__DIR__ . "/sellers.json", json_encode($data, JSON_PRETTY_PRINT), LOCK_EX);
}

/** Adds the seller to Easner the first time. The same reference returns the same payee. */
$payeeId = function () use ($easner, $user): string {
    $data = read();
    if (!isset($data["payee"])) {
        $data["payee"] = $easner->payees->create($user)->id;
        save($data);
    }
    return $data["payee"];
};

$routes = [
    "GET /" => fn () => readfile(__DIR__ . "/../page.html"),

    "GET /seller" => function () use ($easner, $payeeId): void {
        $payee = $easner->payees->retrieve($payeeId());
        $balance = $easner->payees->balance($payeeId());
        json(["linked" => $payee->status === "linked", "earned" => $balance->available, "withdrawable" => $balance->withdrawable]);
    },

    // Your order code calls this when a sale is final. Recording what someone earned moves no money.
    "POST /sale" => function () use ($easner, $payeeId): void {
        $sale = "sale_" . bin2hex(random_bytes(12));
        $easner->credits->create($payeeId(), ["amount" => 4000, "reference" => $sale], idempotencyKey: $sale);
        // Test money, so a withdrawal has something to leave from. In live, you fund your balance in the Console.
        if (str_starts_with(getenv("EASNER_SECRET_KEY"), "easner_sk_test_")) {
            $easner->testHelpers->fundBalance(["amount" => 4000]);
        }
        redirect("/");
    },

    "POST /connect" => function () use ($easner, $site, $payeeId): void {
        $base64url = fn (string $bytes): string => rtrim(strtr(base64_encode($bytes), "+/", "-_"), "=");
        $verifier = $base64url(random_bytes(32));
        $state = bin2hex(random_bytes(16));
        $session = $easner->linkSessions->create([
            "payee" => $payeeId(),
            "code_challenge" => $base64url(hash("sha256", $verifier, true)),
            "state" => $state,
            "redirect_uri" => "{$site}/easner/return",
        ]);
        save([...read(), "link" => ["session" => $session->id, "verifier" => $verifier, "state" => $state]]);
        json(["client_secret" => $session->client_secret]);
    },

    // Easner sends them back here after they approve.
    "GET /easner/return" => function () use ($easner): void {
        $data = read();
        $link = $data["link"] ?? null;
        unset($data["link"]);
        if ($link === null || ($_GET["state"] ?? "") !== $link["state"]) {
            json(["error" => "This link is not the one we started. Connect again."], 400);
            return;
        }
        // A test approval has no code and no account: the payee is already linked. A real one always has both.
        $code = $_GET["code"] ?? "";
        $account = $code === "" ? null : $easner->linkSessions->redeem($link["session"], ["code" => $code, "code_verifier" => $link["verifier"]])->account;
        save([...$data, "account" => $account]);
        redirect("/");
    },

    "POST /withdraw" => function () use ($easner, $payeeId): void {
        $session = $easner->payoutSessions->create(["payee" => $payeeId(), "source" => "payee_balance"]);
        json(["client_secret" => $session->client_secret]);
    },

    "POST /webhooks" => function (): void {
        try {
            $event = Webhook::constructEvent(file_get_contents("php://input"), $_SERVER["HTTP_EASNER_SIGNATURE"] ?? null, getenv("EASNER_WEBHOOK_SECRET") ?: "");
        } catch (EasnerException) {
            http_response_code(400);
            return;
        }
        if ($event->type === "payout.completed") {
            error_log(sprintf('Paid %s: $%.2f', $event->data->payee, $event->data->amount / 100));
        }
    },
];

$path = parse_url($_SERVER["REQUEST_URI"], PHP_URL_PATH);
$route = $routes[$_SERVER["REQUEST_METHOD"] . " " . $path] ?? null;
try {
    $route ? $route() : json(["error" => "Not found"], 404);
} catch (EasnerException $error) {
    // The code says what to do: https://docs.easner.com/errors
    error_log("{$error->errorCode} {$error->getMessage()} {$error->meta->requestId}");
    json(["error" => "Something went wrong. Try again."], 500);
}
