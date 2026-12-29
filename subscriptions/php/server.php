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

// The person signed in to your app. Use your own sign-in here.
$user = ["id" => "user_42", "email" => "ada@example.com"];

// A file stands in for your database.
function read(): array
{
    return is_file(__DIR__ . "/accounts.json") ? json_decode(file_get_contents(__DIR__ . "/accounts.json"), true) : ["accounts" => [], "events" => []];
}

function save(array $data): void
{
    file_put_contents(__DIR__ . "/accounts.json", json_encode($data, JSON_PRETTY_PRINT), LOCK_EX);
}

/** A whole number from the form, between 1 and the most you allow. */
function number(string $name, int $most): int
{
    return min($most, max(1, (int) ($_POST[$name] ?? 1)));
}

/** Copies the subscription as it is now, so events that arrive late or out of order do no harm. */
$refresh = function (string $subscriptionId) use ($easner): void {
    $subscription = $easner->subscriptions->retrieve($subscriptionId);
    $data = read();
    foreach ($data["accounts"] as &$account) {
        if (($account["subscription"] ?? null) === $subscriptionId) {
            $account["status"] = $subscription->status;
            $account["seats"] = $subscription->quantity;
        }
    }
    unset($account);
    save($data);
};

$join = function (string $userId, string $subscriptionId) use ($refresh): void {
    $data = read();
    $data["accounts"][$userId]["subscription"] = $subscriptionId;
    save($data);
    $refresh($subscriptionId);
};

$routes = [
    "GET /" => fn () => readfile(__DIR__ . "/../page.html"),

    "POST /subscribe" => function () use ($easner, $site, $user): void {
        $session = $easner->checkout->sessions->create([
            "mode" => "subscription",
            "line_items" => [["name" => "Team plan", "amount" => 1200, "quantity" => number("seats", 50)]],
            "recurring" => ["interval" => "month"],
            "trial_days" => 14,
            "customer_email" => $user["email"],
            "success_url" => "{$site}/?welcome=1",
            "cancel_url" => $site,
            "metadata" => ["user_id" => $user["id"]],
        ]);
        $data = read();
        $data["accounts"][$user["id"]]["session"] = $session->id;
        save($data);
        redirect($session->url);
    },

    "POST /webhooks" => function () use ($join, $refresh): void {
        try {
            $event = Webhook::constructEvent(file_get_contents("php://input"), $_SERVER["HTTP_EASNER_SIGNATURE"] ?? null, getenv("EASNER_WEBHOOK_SECRET") ?: "");
        } catch (EasnerException) {
            http_response_code(400);
            return;
        }
        // The same event can arrive twice.
        if (in_array($event->id, read()["events"], true)) {
            return;
        }
        if ($event->type === "checkout.completed" && isset($event->data->subscription_id, $event->data->metadata->user_id)) {
            $join($event->data->metadata->user_id, $event->data->subscription_id);
        } elseif (in_array($event->type, ["subscription.updated", "subscription.canceled", "subscription.payment_failed"], true)) {
            $refresh($event->data->subscription_id);
        }
        $data = read();
        $data["events"][] = $event->id;
        save($data);
    },

    "GET /account" => function () use ($easner, $user, $join): void {
        $account = read()["accounts"][$user["id"]] ?? [];
        // The webhook turns the plan on. Asking Easner too means this also works before you add one.
        if (isset($account["session"]) && !isset($account["subscription"])) {
            $session = $easner->checkout->sessions->retrieve($account["session"]);
            if ($session->status === "complete" && isset($session->subscription_id)) {
                $join($user["id"], $session->subscription_id);
                $account = read()["accounts"][$user["id"]];
            }
        }
        json(["status" => $account["status"] ?? "none", "seats" => $account["seats"] ?? null]);
    },

    // They change their card, seats or plan on Easner's page. Turn it on in Settings, Payments.
    "POST /billing" => function () use ($easner, $site, $user): void {
        $portal = $easner->customerPortal->sessions->create(["customer_email" => $user["email"], "return_url" => $site]);
        redirect($portal->url);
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
