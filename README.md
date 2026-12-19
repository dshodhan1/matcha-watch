# Matcha Watch: matcha restock alerts

Get a phone notification and an email when hard-to-get matcha comes back in stock.

- **Checker** (`checker.py`): runs on GitHub Actions, started every 3 minutes by a free timer, 24/7.
- **Alerts**: push notifications to your phone through the free [ntfy](https://ntfy.sh) app, plus an email.
- **Dashboard** (`index.html`): a web page that shows what's in stock now, what's sold out, and recent restocks. It's hosted free on GitHub Pages.

## What it watches

| Brand | Where it's checked | How |
|---|---|---|
| Ippodo Tea | global.ippodo-tea.co.jp and ippodotea.com (US) | Shopify stock feed, every size |
| Marukyu Koyamaen | Sazen Tea (Marukyu's own shop blocks automated checks) | item appears on Sazen's list = in stock |
| Horii Shichimeien | horiishichimeien.com | Shopify stock feed |
| Yamamasa Koyamaen | yamamasa-koyamaen.com, plus Sazen Tea | Shopify feed + Sazen list |
| Kanbayashi Shunsho | Sazen Tea (no official online shop found) | Sazen list |
| Nakamura Tokichi | tokichi.jp | Shopify stock feed |
| Suikaen (chasen) | Yunomi and Slow Pour Supply | Shopify stock feed |
| Hoshino Seichaen | Japanese Select (no official English shop found) | Shopify stock feed |
| Kettl | kettl.co | Shopify stock feed |

You can change any of this in `watchlist.toml`. Each shop has short comments explaining it.

## Setup (about 15 minutes)

### 1. Put the files on GitHub
1. Create a free account at github.com if you don't have one.
2. Create a **new public repository**, e.g. `matcha-watch`. Public repos get unlimited free Actions minutes. Your alert settings stay private in Secrets (step 3).
3. Upload every file in this folder, including the hidden `.github` folder. Easiest: on the repo page choose **Add file → Upload files** and drag the folder contents in.

### 2. Get phone alerts (ntfy)
1. Install **ntfy** on your phone (App Store / Google Play, free).
2. Make up a long, hard-to-guess topic name, e.g. `matcha-k7f2q9xw3`. Anyone who knows the name can read your alerts, so keep it random.
3. In the app tap **+**, then subscribe to that topic.

### 3. Get email alerts (Gmail)
1. Turn on 2-Step Verification for your Google account.
2. Go to <https://myaccount.google.com/apppasswords>, create an app password named "Matcha Watch" and copy the 16-character code.

### 4. Add your secrets
In the repo: **Settings → Secrets and variables → Actions → New repository secret**. Add:

| Name | Value |
|---|---|
| `NTFY_TOPIC` | your topic name from step 2 |
| `SMTP_USER` | your Gmail address |
| `SMTP_PASSWORD` | the 16-character app password |
| `EMAIL_TO` | where alerts go (optional; defaults to `SMTP_USER`) |

Leave either one out if you only want push or only want email.

### 5. Turn it on
1. Go to the **Actions** tab and enable workflows if asked.
2. Open **Check matcha stock** and click **Run workflow** once. The first check saves a baseline and sends no alerts. For checks every 3 minutes, add the timer in step 7.

### 6. Turn on the dashboard
**Settings → Pages → Build and deployment → Deploy from a branch → `main` / `(root)` → Save.**
After a minute your dashboard is at `https://<your-username>.github.io/matcha-watch/`.

### 7. Add the timer
GitHub's own schedule only starts a check every few hours, so use a free [cron-job.org](https://cron-job.org) timer.

1. On GitHub, go to **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**. Choose **Only select repositories** → this repo, and the repository permission **Actions: Read and write**. Nothing else. Copy the token.
2. On cron-job.org, create a cronjob:
   - URL: `https://api.github.com/repos/<your-username>/matcha-watch/actions/workflows/check-stock.yml/dispatches`
   - Schedule (custom crontab): `*/3 * * * *`
   - Request method: `POST`, request body: `{"ref":"main"}`
   - Headers: `Authorization` = `Bearer <your token>`, `Accept` = `application/vnd.github+json`
   - Turn on the failure and disabled notifications.

When the token expires the timer stops working. Make a new one and replace it in the `Authorization` header.

### Test your alerts
In the **Actions** tab, open **Send a test alert** and click **Run workflow**. Your phone and inbox should get a test within a minute. If the run turns red, open it to see which one failed and why.

## Everyday use

- **Only care about a few tins?** On the dashboard, heart them, then use **⋯ → Copy favourites as alert list** and paste the `only = [...]` line under that shop in `watchlist.toml`.
- **Watch a new product:** use **Watch a new product** on the dashboard. Paste the product link and it gives you the lines to add to `watchlist.toml`.
- **Pause a shop:** add `enabled = false` under it.
- **Run locally:** `python3 checker.py --dry-run` (needs Python 3.11+; nothing to install).

## Good to know

- **How often:** the timer starts a check every 3 minutes, and each takes about a minute. Change the pace on cron-job.org. Going much faster isn't worth it: it puts more load on the shops and makes them more likely to block you.
- Alerts usually arrive within about 4 minutes of a restock. The dashboard can be 15–20 minutes behind, because routine "last checked" times are only saved every 15 minutes.
- If the timer stops, GitHub's own schedule still checks every few hours.
- **Private repo instead?** A private repo gets 2,000 free Actions minutes a month, so set the timer to every 30 minutes or slower. GitHub Pages on a private repo needs a paid plan.
- If a shop fails every check for about 6 hours (site down or redesigned), you get one email about it.
- The checker reads only public product listings, identifies itself honestly and waits between requests.

---

## Design checklist (how the dashboard was built)

Every item below was applied to `index.html` and checked in the browser at desktop width and at 375 px on a phone, in light and dark mode.

### 17 polish tips
| # | Tip | Where |
|---|---|---|
| 1 | Fewer alignment lines | Hero text, stats, avatars and buttons share one left edge; cards use one padding |
| 2 | Meta tags + preview image | `description`, Open Graph, Twitter card, `og.png` (1200×630) |
| 3 | 24 fps or more | All motion is `transform`/`opacity`; confetti on one canvas with `requestAnimationFrame` |
| 4 | All shades the same hue | Every neutral and green is `oklch(… 128)`; only the vermilion accent differs |
| 5 | Buttons on one line | `.btn { white-space: nowrap }` on every button and link-button |
| 6 | Eased gradients | Hero fade-out uses 16 eased stops, not a linear 2-stop gradient |
| 7 | Slashed zeros in code | `font-variant-numeric: slashed-zero` on `code`/`pre` (JetBrains Mono) |
| 8 | Fade overlaps as a group | Tab and search swaps fade the whole grid; avatars fade in as one group |
| 9 | Highlights stick out | Restocked and favourite cards get the vermilion accent, the only off-hue colour |
| 10 | Use my design system | Tokens are defined once at the top of the CSS. Swap in your own values there |
| 11 | Keep the focus ring | 3 px accent `:focus-visible` ring on every control; arrow keys work in tabs and the menu |
| 12 | Nothing scrolls sideways | `overflow-x: clip`, `min-width: 0`; checked: page width = viewport at 375 px |
| 13 | No thin small text | Nothing under 13 px or below weight 400 |
| 14 | Urgency in words | "Get the tin before it sells out again", "Order before it's gone", "Buy it now" |
| 15 | Full screens in svh | Hero height uses `100svh` |
| 16 | Tint shadows on color | Shadows use the matcha hue (and the accent's own hue under red elements) |
| 17 | Hang the quote marks | Tea-ceremony quote uses `hanging-punctuation` with a negative-indent fallback |

### 20 transitions
| Transition | Where on the page |
|---|---|
| 3D tilt | Product cards follow the pointer (mouse only) |
| Number pop-in | Hero stats count up and pop |
| Tab swaps | Sliding pill between In stock / Sold out / Favourites / All |
| Confetti burst | Successful "Make my alert", and when a favourite has restocked since your last visit |
| Plus reveal | Round + button turns into × and reveals the add-product form |
| Icon swap | Stock badge ✓↔✗, Copy → ✓ |
| Success check | Circle and tick draw in after a valid product link |
| Avatar group hover | Shop avatars spread apart with name tooltips; click to filter |
| Card stack hover | "Back on the shelf" restock stack fans out on hover or tap |
| Error state shake | Invalid product link shakes the field and explains the fix |
| Input clear with dissolve | Clearing search makes each letter float away |
| Skeleton loader and reveal | Shimmering placeholder cards, then cards rise in |
| Text reveal | Hero headline rises in word by word |
| Shimmer text | "Checking 12 shops every few minutes" status pill |
| Organic shimmer | Slow drifting blobs behind the hero |
| Dropdown menu (More) | ⋯ menu scales from its corner, items stagger in |
| Toast open/close | Bottom toasts spring in, auto-close or close with × |
| Like button | Heart pops with a ring and particle burst |
| Learn more hover | "Buy it now →" underline grows and arrow slides |
| Checkbox check | Shop filter ticks draw in |

All motion turns off for people who set "reduce motion" on their device.
