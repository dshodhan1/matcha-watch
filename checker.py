#!/usr/bin/env python3
"""Matcha restock checker.

Checks every shop in watchlist.toml, compares with the last run (state.json),
and sends a phone push (ntfy) and/or an email when something comes back in
stock. Uses only the Python standard library (3.11+).

Usage:
    python checker.py              # normal run: check, alert, save state
    python checker.py --dry-run    # check and print, send nothing, save nothing
    python checker.py --test-alert # send a test push/email and exit
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import smtplib
import sys
import time
import tomllib
from datetime import datetime, timezone
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from email.message import EmailMessage
from pathlib import Path

HERE = Path(__file__).resolve().parent
WATCHLIST = HERE / "watchlist.toml"
STATE_FILE = HERE / "state.json"

USER_AGENT = "matcha-restock-alert/1.0 (personal stock checker; checks every few minutes)"
TIMEOUT = 30
PAUSE_BETWEEN_REQUESTS = 1.5  # seconds, to be polite to the shops


# --------------------------------------------------------------------------- #
# Data model
# --------------------------------------------------------------------------- #
@dataclass
class Item:
    key: str                      # unique per store, stable across runs
    title: str
    url: str
    available_variants: list[str] = field(default_factory=list)
    price: str = ""

    @property
    def available(self) -> bool:
        return bool(self.available_variants)


@dataclass
class Restock:
    store: str
    item: Item
    new_variants: list[str]
    is_new_product: bool


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
def fetch(url: str) -> bytes:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.8,ja;q=0.6"},
    )
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            # 4xx other than 429 won't fix itself by retrying.
            if e.code != 429 and 400 <= e.code < 500:
                raise
            last_err = e
        except (urllib.error.URLError, TimeoutError) as e:
            last_err = e
        time.sleep(3 * (attempt + 1))
    raise last_err  # type: ignore[misc]


# --------------------------------------------------------------------------- #
# Store readers
# --------------------------------------------------------------------------- #
def _rx(pattern: str | None):
    return re.compile(pattern, re.I) if pattern else None


def read_shopify(store: dict) -> list[Item]:
    base = store["url"].rstrip("/")
    path = f"/collections/{store['collection']}/products.json" if store.get("collection") else "/products.json"
    include, exclude = _rx(store.get("include")), _rx(store.get("exclude"))
    only = set(store.get("only", []))

    try:  # the shop's currency, so the dashboard can show prices properly
        store["_currency"] = json.loads(fetch(f"{base}/meta.json")).get("currency", "")
    except Exception:
        store["_currency"] = ""

    # Shops can show different stock per visitor country, and GitHub's servers
    # move around, so always ask for the same country.
    country = f"&country={store['country']}" if store.get("country") else ""
    products: list[dict] = []
    for page in range(1, 21):  # hard cap: 5,000 products
        data = json.loads(fetch(f"{base}{path}?limit=250&page={page}{country}"))
        batch = data.get("products", [])
        if not batch:  # some shops return slightly under 250 per page, so stop only on an empty page
            break
        products.extend(batch)
        time.sleep(PAUSE_BETWEEN_REQUESTS)

    items: list[Item] = []
    for p in products:
        tags = p.get("tags", [])
        tags = " ".join(tags) if isinstance(tags, list) else str(tags)
        haystack = " ".join([p.get("title", ""), p.get("product_type", ""), tags, p.get("vendor", "")])
        if only and p.get("handle") not in only:
            continue
        if include and not include.search(haystack):
            continue
        if exclude and exclude.search(p.get("title", "")):
            continue

        variants = p.get("variants", [])
        avail = [
            (v.get("title") if v.get("title") not in (None, "Default Title") else "") or "in stock"
            for v in variants
            if v.get("available")
        ]
        prices = sorted({v.get("price") for v in variants if v.get("price")}, key=lambda x: float(x))
        price = prices[0] if len(prices) == 1 else (f"{prices[0]}–{prices[-1]}" if prices else "")
        items.append(
            Item(
                key=str(p["id"]),
                title=p.get("title", "").strip(),
                url=f"{base}/products/{p.get('handle')}",
                available_variants=avail,
                price=price,
            )
        )
    return items


_SAZEN_BLOCK = re.compile(r'<div class="product[ "][^>]*data-name="([^"]*)"(.*?)(?=<div class="product[ "][^>]*data-name=|\Z)', re.S)


def read_sazen(store: dict) -> list[Item]:
    """Sazen Tea category pages only list items that can be ordered."""
    page = fetch(store["url"]).decode("utf-8", errors="replace")
    origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(store["url"]))
    items: list[Item] = []
    seen: set[str] = set()
    for name, block in _SAZEN_BLOCK.findall(page):
        m = re.search(r'href="(/[a-z]{2}/products/p(\d+)-[^"]+)"', block)
        if not m:
            continue
        href, pid = m.groups()
        if pid in seen:
            continue
        seen.add(pid)
        sizes = [
            re.sub(r"<[^>]+>", "", html.unescape(s)).strip()
            for s in re.findall(r"<li[^>]*>(.*?)</li>", block, re.S)
        ]
        if "add-to-basket" not in block:  # defensive: listed but not orderable
            sizes = []
        items.append(
            Item(
                key=pid,
                title=html.unescape(name).strip(),
                url=origin + href,
                available_variants=sizes or (["in stock"] if "add-to-basket" in block else []),
            )
        )
    if not items:
        raise RuntimeError("no products found on page (layout may have changed)")
    return items


READERS = {"shopify": read_shopify, "sazen": read_sazen}


# --------------------------------------------------------------------------- #
# Change detection
# --------------------------------------------------------------------------- #
def still_fresh(lost: dict) -> dict:
    """Drop sizes that went out of stock more than QUIET_HOURS ago."""
    out = {k: {v: t for v, t in vs.items() if hours_since(t) < QUIET_HOURS} for k, vs in lost.items()}
    return {k: vs for k, vs in out.items() if vs}


def hold_back_flickers(restocks: list[Restock], lost: dict) -> list[Restock]:
    """Skip sizes that were in stock moments ago: a shop's list can flicker."""
    kept = []
    for r in restocks:
        r.new_variants = [v for v in r.new_variants if v not in lost.get(r.item.key, {})]
        if r.new_variants:
            kept.append(r)
    return kept


def diff(store: dict, items: list[Item], prev: dict) -> tuple[list[Restock], dict]:
    """Return (restocks, new_store_state).

    prev is {item_key: {"title":..., "available_variants": [...]}} from last run.
    """
    restocks: list[Restock] = []
    now_state: dict = {}
    current_keys = set()
    for it in items:
        current_keys.add(it.key)
        before = prev.get(it.key)
        before_avail = set(before["available_variants"]) if before else set()
        newly = [v for v in it.available_variants if v not in before_avail]
        if newly:  # a size that wasn't orderable last run now is
            restocks.append(Restock(store["name"], it, newly, before is None))
        now_state[it.key] = {"title": it.title, "url": it.url, "price": it.price,
                             "available_variants": it.available_variants}

    # Sazen hides sold-out items, so an item that vanished is "sold out" and
    # its return is a restock. On Shopify, sold-out products stay listed, so a
    # vanished product was unpublished or filtered out: forget it.
    if store["kind"] == "sazen":
        for key, old in prev.items():
            if key not in current_keys:
                now_state[key] = {**old, "available_variants": []}
    return restocks, now_state


# --------------------------------------------------------------------------- #
# Notifications
# --------------------------------------------------------------------------- #
def _headers_safe(s: str) -> str:
    # ntfy headers must be latin-1; it accepts RFC 2047 encoding for unicode.
    try:
        s.encode("latin-1")
        return s
    except UnicodeEncodeError:
        import base64
        return "=?UTF-8?B?" + base64.b64encode(s.encode()).decode() + "?="


def send_push(title: str, body: str, click_url: str | None = None, priority: str = "high") -> None:
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        return
    server = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    headers = {"Title": _headers_safe(title), "Priority": priority, "Tags": "tea", "User-Agent": USER_AGENT}
    if click_url:
        headers["Click"] = click_url
        headers["Actions"] = f"view, Open shop, {click_url}"
    if os.environ.get("NTFY_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['NTFY_TOKEN']}"
    req = urllib.request.Request(f"{server}/{urllib.parse.quote(topic)}", data=body.encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=TIMEOUT):
        pass


def send_email(subject: str, text: str) -> None:
    user = os.environ.get("SMTP_USER", "").strip()
    password = os.environ.get("SMTP_PASSWORD", "").strip()
    to = os.environ.get("EMAIL_TO", "").strip() or user
    if not (user and password and to):
        return
    host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    port = int(os.environ.get("SMTP_PORT", "465"))
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = f"Matcha Alert <{user}>"
    msg["To"] = to
    msg.set_content(text)
    with smtplib.SMTP_SSL(host, port, timeout=TIMEOUT) as s:
        s.login(user, password)
        s.send_message(msg)


def notify(restocks: list[Restock]) -> None:
    if not restocks:
        return
    lines = []
    for r in restocks:
        tag = "NEW" if r.is_new_product else "BACK IN STOCK"
        variants = ", ".join(r.new_variants[:6])
        lines.append(f"[{tag}] {r.store}: {r.item.title}\n    {variants}\n    {r.item.url}")

    # Phone: one push per item (each tappable), capped so a big restock
    # doesn't flood you; the rest are summarised in one extra push.
    cap = 8
    for r in restocks[:cap]:
        try:
            send_push(
                f"🍵 {r.item.title}",
                f"{'New at' if r.is_new_product else 'Back in stock at'} {r.store}\n{', '.join(r.new_variants[:6])}",
                r.item.url,
            )
        except Exception as e:  # keep going; email may still work
            print(f"  ! push failed: {e}", file=sys.stderr)
    if len(restocks) > cap:
        try:
            send_push(f"🍵 +{len(restocks) - cap} more matcha restocks", "Check your email for the full list.")
        except Exception as e:
            print(f"  ! push failed: {e}", file=sys.stderr)

    subject = (
        f"🍵 {restocks[0].item.title} is back in stock"
        if len(restocks) == 1
        else f"🍵 {len(restocks)} matcha restocks"
    )
    try:
        send_email(subject, "Matcha restock alert\n\n" + "\n\n".join(lines) + "\n")
    except Exception as e:
        print(f"  ! email failed: {e}", file=sys.stderr)


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
BROKEN_AFTER_HOURS = 6
QUIET_HOURS = 1  # no alert for a size that was in stock this recently


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def hours_since(iso: str) -> float:
    return (datetime.now(timezone.utc) - datetime.fromisoformat(iso.replace("Z", "+00:00"))).total_seconds() / 3600


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"stores": {}}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True) + "\n")


def test_alert() -> int:
    """Send one test push and one test email, and say plainly what worked."""
    has = lambda k: bool(os.environ.get(k, "").strip())
    link = "https://global.ippodo-tea.co.jp"
    channels = [
        ("Phone", has("NTFY_TOPIC"), "NTFY_TOPIC",
         lambda: send_push("🍵 Test alert", "Your matcha alerts are working.", link)),
        ("Email", has("SMTP_USER") and has("SMTP_PASSWORD"), "SMTP_USER and SMTP_PASSWORD",
         lambda: send_email("🍵 Test alert", f"Your matcha alerts are working.\n\n{link}\n")),
    ]
    sent = failed = 0
    for name, ready, needs, send in channels:
        if not ready:
            print(f"{name}: skipped, {needs} not set")
            continue
        try:
            send()
            print(f"{name}: sent")
            sent += 1
        except Exception as e:
            print(f"{name}: FAILED, {e}")
            failed += 1
    return 0 if sent and not failed else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="check and print only")
    ap.add_argument("--test-alert", action="store_true", help="send a test push and email")
    ap.add_argument("--store", help="only check the store with this id")
    args = ap.parse_args()

    if args.test_alert:
        return test_alert()

    watchlist = tomllib.loads(WATCHLIST.read_text())
    stores = watchlist["store"]
    for store in stores:
        store.setdefault("country", watchlist.get("country", ""))
    state = load_state()
    all_restocks: list[Restock] = []
    failures: list[str] = []

    for store in stores:
        if store.get("enabled", True) is False or (args.store and store["id"] != args.store):
            continue
        sid = store["id"]
        try:
            items = READERS[store["kind"]](store)
        except Exception as e:
            failures.append(f"{store['name']}: {e}")
            print(f"✗ {store['name']}: {e}", file=sys.stderr)
            if sid in state["stores"]:
                state["stores"][sid]["error"] = str(e)[:200]
            else:
                state["stores"][sid] = {"name": store["name"], "url": store["url"], "items": {}, "error": str(e)[:200]}
            continue

        prev_store = state["stores"].get(sid)
        restocks, new_items_state = diff(store, items, (prev_store or {}).get("items", {}))
        first_run = prev_store is None
        lost = still_fresh((prev_store or {}).get("lost", {}))
        restocks = hold_back_flickers(restocks, lost)
        for key, old in (prev_store or {}).get("items", {}).items():
            for v in set(old["available_variants"]) - set(new_items_state.get(key, {}).get("available_variants", [])):
                lost.setdefault(key, {})[v] = now_iso()
        n_avail = sum(i.available for i in items)
        print(f"✓ {store['name']}: {len(items)} watched, {n_avail} in stock"
              + (" (first run: saving baseline, no alerts)" if first_run else f", {len(restocks)} restocked"))
        for r in restocks if not first_run else []:
            print(f"    → {r.item.title}: {', '.join(r.new_variants[:6])}")

        if not first_run:
            all_restocks.extend(restocks)
        state["stores"][sid] = {"name": store["name"], "url": store["url"], "items": new_items_state,
                                "currency": store.get("_currency", ""), "lost": lost, "checked_at": now_iso()}
        time.sleep(PAUSE_BETWEEN_REQUESTS)

    # Note when each shop started failing, so you hear about a broken shop
    # once, after it has been down for a while, not on every run.
    state.pop("consecutive_failures", None)
    failing = state.get("failing", {})
    for store in stores:
        name = store["name"]
        if any(f.startswith(name + ":") for f in failures):
            failing.setdefault(name, {"since": now_iso(), "told": False})
        elif not args.store:
            failing.pop(name, None)
    state["failing"] = failing

    if args.dry_run:
        print("\n(dry run: no alerts sent, state not saved)")
        return 0

    notify(all_restocks)
    # Keep the last 100 restocks for the dashboard's "Recent restocks" list.
    stamp = now_iso()
    history = [
        {"at": stamp, "store": r.store, "title": r.item.title, "url": r.item.url,
         "variants": r.new_variants[:6], "new": r.is_new_product}
        for r in all_restocks
    ] + state.get("history", [])
    state["history"] = history[:100]
    state["checked_at"] = stamp
    broken = [n for n, f in failing.items() if not f["told"] and hours_since(f["since"]) >= BROKEN_AFTER_HOURS]
    if broken:
        title = "⚠️ Matcha Alert: a shop can't be checked"
        text = (f"Every check has failed for {BROKEN_AFTER_HOURS} hours or more:\n"
                + "\n".join(f"- {b}" for b in broken)
                + "\nThe site may be down or its layout may have changed.")
        for send in (lambda: send_push(title, text, priority="default"), lambda: send_email(title, text + "\n")):
            try:
                send()
            except Exception as e:
                print(f"  ! warning not sent: {e}", file=sys.stderr)
        for b in broken:
            failing[b]["told"] = True

    save_state(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
