# Telegram shop bot with crypto and Stars payments

A ready-made shop for your own Telegram bot. Add products right in the chat, get paid with Telegram Stars or crypto, and the bot delivers digital items by itself. Python, one SQLite file, no website or domain needed.

[Español](README.es.md) · [Português](README.pt-BR.md)

![Buying a mug and a course in the bot, and the seller's side of the same chat](docs/shop.en.webp)

*The pictures are drawn from the bot's real messages.*

## What it does

**For buyers**
- catalog with categories, photos and stock
- payment in Telegram Stars, or in USDT, USDC, BTC, ETH, TON, TRX, BNB, SOL and LTC from any wallet or exchange
- keys, links and files arrive right after payment and stay under "My orders"
- 10 languages, picked from the buyer's Telegram: English, Spanish, Portuguese, German, French, Italian, Polish, Ukrainian, Russian, Chinese

**For you**
- everything is managed inside Telegram: products, prices, stock, orders, sales, texts
- unique keys: paste a list or send a `.txt`, each one is sold once
- physical goods: the bot asks for an address, you answer with a tracking number
- refunds with one button
- a direct link to every product for your channel or bio
- test mode: go through the whole purchase without real money before you open

## Start in 5 minutes

You need Python 3.10+ (or Docker) and two keys.

1. **Bot token.** Open [@BotFather](https://t.me/BotFather), send `/newbot`, copy the token.
2. **Payment key.** Open [OroPay in Telegram](https://t.me/OroPayBot?start=src_g_shopbot) or [sign up by email](https://oropay.app/signup?mode=business&src=g_shopbot). Go to **Shop**, create a shop, choose **Website or bot via API** and copy the key that starts with `cxc_`.
3. **Run it:**

```bash
git clone https://github.com/oropay-app/telegram-shop-bot.git
cd telegram-shop-bot
python -m venv .venv && . .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m shopbot
```

The bot asks for both keys, saves them to `.env` and prints a link. Open the link in Telegram and the shop is yours. Add a product, buy it in test mode, then press **🚀 Open the shop**.

### Keep it running with Docker

```bash
cp .env.example .env      # put both keys into .env
docker compose up -d
docker compose logs       # the owner link is here
```

The database is in the `shop-data` volume and survives updates.

## Stars or crypto?

Telegram allows digital items inside a bot (files, keys, courses, subscriptions) to be sold [only for Telegram Stars](https://telegram.org/tos/bot-developers#6-2-digital-goods-and-services). Physical goods and real-world services can be paid for with crypto. The bot follows this rule: you choose what you are selling, and it offers the right way to pay.

| | Digital items | Goods and services |
|---|---|---|
| Buyer pays | Telegram Stars | crypto from any wallet, or from an OroPay balance |
| You receive | USDT, 21 days after the payment (Telegram holds Stars that long) | the coin the buyer paid with |
| Limit | up to 10,000 Stars per order, about $130 | Bitcoin from $70, the other coins have small minimums |

More about it: [Telegram Stars or crypto for a bot](https://oropay.app/guides/telegram-stars-vs-crypto?src=g_shopbot).

## Questions

**What does it cost?** The bot is free, MIT license. OroPay takes 0% for the first 30 days, then 0.75% of each paid invoice. No monthly fee.

**Who holds the money?** OroPay is custodial: payments stay on your OroPay balance until you withdraw or swap them.

**Do buyers need an OroPay account?** No.

**What about Stars that Telegram takes back?** Within the 21 days you do not get paid for those. So an item bought by a brand-new Telegram account waits for your approval. Turn it off with `HOLD_RISKY_STARS=0`.

**How do refunds work?** Turn them on first in OroPay: Shop → your shop → Payouts (it asks for your PIN). Then press **↩️ Refund the buyer** in the order. Stars go back as Stars, crypto goes to the buyer's OroPay balance. If they paid from an outside wallet, send the money yourself and mark the order as refunded.

**Where is my data?** In `shop.db` next to the bot. It contains buyers' names and delivery addresses: keep the file private and back it up.

**Can I use my own server address?** Yes. By default the bot asks OroPay about unpaid orders every few seconds, which needs no public address. With `PUBLIC_URL` and `OROPAY_WEBHOOK_SECRET` set, OroPay reports payments itself.

## Settings

All of them are optional except the two keys.

| Variable | Default | Meaning |
|---|---|---|
| `BOT_TOKEN` | | token from @BotFather |
| `OROPAY_API_KEY` | | shop key from OroPay |
| `CURRENCY` | `USD` | currency of your prices: `USD`, `EUR`, `UAH`, `RUB` |
| `ADMIN_IDS` | | Telegram IDs of the managers, separated by commas |
| `HOLD_RISKY_STARS` | `1` | approve digital orders from brand-new accounts by hand |
| `DB_PATH` | `shop.db` | where the database is kept |
| `PUBLIC_URL`, `OROPAY_WEBHOOK_SECRET`, `PORT` | | webhook at `PUBLIC_URL/oropay/webhook` |

## For developers

aiogram 3 and [`oropay`](https://pypi.org/project/oropay/), under 2,000 lines.

| File | What is inside |
|---|---|
| `shopbot/buyer.py`, `shopbot/admin.py` | screens of the buyer and the seller |
| `shopbot/shop.py` | what happens to an order: payment, delivery, retries |
| `shopbot/payments.py` | every call to OroPay |
| `shopbot/db.py` | SQLite; stock and order statuses change only here |
| `shopbot/locales/` | texts; add a language by adding a file |

```bash
pip install pytest ruff
python -m pytest
```

The tests run the real bot against a pretend Telegram and a pretend OroPay: double webhooks, late payments, somebody else's orders, test payments in a live shop.

Need only the payment part? See [a minimal bot](https://github.com/oropay-app/oropay-sdk/tree/main/examples/aiogram3-shop) and the [API docs](https://oropay.app/merchant/en).

## License

MIT. Made by [OroPay](https://oropay.app/business/en?src=g_shopbot). Questions: support@oropay.app or [open an issue](https://github.com/oropay-app/telegram-shop-bot/issues).
