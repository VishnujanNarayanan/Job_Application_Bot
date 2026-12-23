"""Deploy the questions bot's always-on tap receiver (cloudflare/questions-relay/worker.js).

    python -m tools.questions_relay deploy     # upload the Worker and its secrets
    python -m tools.questions_relay on         # Telegram sends taps to the Worker (webhook)
    python -m tools.questions_relay off        # back to the laptop's own polling (getUpdates)
    python -m tools.questions_relay status

Reads from .env: CLOUDFLARE_API_TOKEN, CLOUDFLARE_ACCOUNT_ID, TELEGRAM_QUESTIONS_BOT_TOKEN,
TELEGRAM_CHAT_ID. Writes to .env (once): QUESTIONS_RELAY_URL, QUESTIONS_RELAY_KEY (the laptop's
key to collect taps) and QUESTIONS_RELAY_TG_SECRET (Telegram's webhook header). With
QUESTIONS_RELAY_URL set, the endpoint collects taps from the Worker instead of polling Telegram;
turn the webhook "on" only after that endpoint is running, and "off" before removing it.
"""

from __future__ import annotations

import json
import secrets
import sys
from pathlib import Path

import requests
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / ".env"
WORKER = ROOT / "cloudflare" / "questions-relay" / "worker.js"
NAME = "questions-relay"
CF = "https://api.cloudflare.com/client/v4"


def _env() -> dict[str, str]:
    return {k: v for k, v in dotenv_values(ENV).items() if v}


def _ensure(env: dict[str, str], name: str) -> str:
    """A generated secret, written to .env the first time."""
    if env.get(name):
        return env[name]
    value = secrets.token_urlsafe(32)
    with ENV.open("a") as fh:
        fh.write(f"{name}={value}\n")
    env[name] = value
    return value


def _cf(env: dict[str, str], method: str, path: str, **kw) -> dict:
    r = requests.request(method, f"{CF}/accounts/{env['CLOUDFLARE_ACCOUNT_ID']}{path}", timeout=60,
                         headers={"Authorization": f"Bearer {env['CLOUDFLARE_API_TOKEN']}"}, **kw)
    body = r.json()
    if not body.get("success"):
        raise SystemExit(f"Cloudflare {path}: {[e.get('message') for e in body.get('errors', [])]}")
    return body.get("result") or {}


def _url(env: dict[str, str]) -> str:
    sub = _cf(env, "GET", "/workers/subdomain")["subdomain"]
    return f"https://{NAME}.{sub}.workers.dev"


def deploy(env: dict[str, str]) -> None:
    meta = {
        "main_module": "worker.js",
        "compatibility_date": "2025-01-01",
        "bindings": [{"type": "durable_object_namespace", "name": "QUEUE", "class_name": "Queue"}],
        "keep_bindings": ["secret_text"],
    }
    existing = requests.get(f"{CF}/accounts/{env['CLOUDFLARE_ACCOUNT_ID']}/workers/scripts/{NAME}/settings",
                            headers={"Authorization": f"Bearer {env['CLOUDFLARE_API_TOKEN']}"}, timeout=30)
    if not existing.json().get("success"):  # first upload: the Durable Object class is created
        meta["migrations"] = {"new_tag": "v1", "new_sqlite_classes": ["Queue"]}
    files = {"metadata": (None, json.dumps(meta), "application/json"),
             "worker.js": ("worker.js", WORKER.read_bytes(), "application/javascript+module")}
    _cf(env, "PUT", f"/workers/scripts/{NAME}", files=files)
    _cf(env, "POST", f"/workers/scripts/{NAME}/subdomain", json={"enabled": True})
    for name, value in (("TG_TOKEN", env["TELEGRAM_QUESTIONS_BOT_TOKEN"]), ("CHAT_ID", env["TELEGRAM_CHAT_ID"]),
                        ("TG_SECRET", _ensure(env, "QUESTIONS_RELAY_TG_SECRET")),
                        ("RELAY_KEY", _ensure(env, "QUESTIONS_RELAY_KEY"))):
        _cf(env, "PUT", f"/workers/scripts/{NAME}/secrets", json={"name": name, "text": value, "type": "secret_text"})
    url = _url(env)
    if env.get("QUESTIONS_RELAY_URL") != url:
        with ENV.open("a") as fh:
            fh.write(f"QUESTIONS_RELAY_URL={url}\n")
    print(f"deployed: {url}")


def _tg(env: dict[str, str], method: str, **payload) -> dict:
    r = requests.post(f"https://api.telegram.org/bot{env['TELEGRAM_QUESTIONS_BOT_TOKEN']}/{method}",
                      json=payload, timeout=30)
    return r.json()


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    env = _env()
    if cmd == "deploy":
        deploy(env)
    elif cmd == "on":
        body = _tg(env, "setWebhook", url=f"{env['QUESTIONS_RELAY_URL']}/tg",
                   secret_token=env["QUESTIONS_RELAY_TG_SECRET"],
                   allowed_updates=["callback_query", "message"], drop_pending_updates=False)
        print("webhook on:", body.get("ok"), body.get("description"))
    elif cmd == "off":
        body = _tg(env, "deleteWebhook", drop_pending_updates=False)
        print("webhook off:", body.get("ok"), body.get("description"))
    info = _tg(env, "getWebhookInfo").get("result") or {}
    print("webhook:", (info.get("url") or "(none: the laptop polls)").split("?")[0],
          "| pending:", info.get("pending_update_count"), "| last error:", info.get("last_error_message"))


if __name__ == "__main__":
    main()
