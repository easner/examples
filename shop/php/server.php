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

// A file stands in for your database.
function read(): array
{
    return is_file(__DIR__ . "/orders.json") ? json_decode(file_get_contents(__DIR__ . "/orders.json"), true) : ["orders" => [], "events" => []];
}

function save(array $data): void
{
    file_put_contents(__DIR__ . "/orders.json", json_encode($data, JSON_PRETTY_PRINT), LOCK_EX);
}

/** A whole number from the form, between 1 and the most you allow. */
function number(string $name, int $most): int
{
    return min($most, max(1, (int) ($_POST[$name] ?? 1)));
}

function mark_paid(string $orderId, ?string $event = null): void
{
    $data = read();
    // The same event can arrive twice.
    if ($event !== null && in_array($event, $data["events"], true)) {
        return;
    }
    if ($event !== null) {
        $data["events"][] = $event;
    }
    if (isset($data["orders"][$orderId])) {
        $data["orders"][$orderId]["status"] = "paid"; // Send the order from here.
    }
    save($data);
}

$routes = [
    "GET /" => fn () => readfile(__DIR__ . "/../page.html"),

    "POST /checkout" => function () use ($easner, $site): void {
        $quantity = number("quantity", 10);
        $id = "ord_" . bin2hex(random_bytes(12));
        $session = $easner->checkout->sessions->create([
            // The price is set here, never taken from the page.
            "line_items" => [["name" => "House blend, 1 kg", "amount" => 2400, "quantity" => $quantity]],
            "success_url" => "{$site}/?order={$id}",
            "cancel_url" => $site,
            "metadata" => ["order_id" => $id],
        ], idempotencyKey: "checkout-{$id}");
        $data = read();
        $data["orders"][$id] = ["status" => "open", "quantity" => $quantity, "session" => $session->id];
        save($data);
        redirect($session->url);
    },

    "POST /webhooks" => function (): void {
        try {
            $event = Webhook::constructEvent(file_get_contents("php://input"), $_SERVER["HTTP_EASNER_SIGNATURE"] ?? null, getenv("EASNER_WEBHOOK_SECRET") ?: "");
        } catch (EasnerException) {
            http_response_code(400);
            return;
        }
        if ($event->type === "checkout.completed" && isset($event->data->metadata->order_id)) {
            mark_paid($event->data->metadata->order_id, $event->id);
        }
    },

    "GET /order" => function () use ($easner): void {
        $id = $_GET["id"] ?? "";
        $order = read()["orders"][$id] ?? null;
        if ($order === null) {
            json(["status" => "unknown"], 404);
            return;
        }
        // The webhook marks it paid. Asking Easner too means this also works before you add one.
        if ($order["status"] !== "paid" && $easner->checkout->sessions->retrieve($order["session"])->payment_status === "paid") {
            mark_paid($id);
            $order["status"] = "paid";
        }
        json(["status" => $order["status"]]);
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
