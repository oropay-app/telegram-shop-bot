"""A pretend Telegram and a pretend OroPay on localhost: the real bot runs against them."""

import asyncio
import json
import re
import time
from datetime import datetime, timezone
from html.parser import HTMLParser

from aiogram.methods import GetMe
from aiohttp import web

KEY = "cxc_test"
SECRET = "webhook-secret"


class Html(HTMLParser):
    """Telegram refuses a message with a broken tag, so we do too."""

    def __init__(self):
        super().__init__()
        self.open = []

    def handle_starttag(self, tag, attrs):
        assert tag in ("b", "i", "code", "a"), "tag <%s>" % tag
        self.open.append(tag)

    def handle_endtag(self, tag):
        assert self.open and self.open.pop() == tag, "tag </%s>" % tag


class Telegram:
    def __init__(self):
        self.chats = {}  # chat id -> {message id: message}
        self.alerts = []
        self.blocked = set()
        self.refuse_files = False
        self.files = {}
        self._updates, self._new = [], asyncio.Event()
        self._id = 100

    def next_id(self):
        self._id += 1
        return self._id

    async def handle(self, request):
        method = request.match_info["method"]
        data = {k: v for k, v in (await request.post()).items()}
        for k in ("reply_markup", "link_preview_options", "allowed_updates", "commands", "media"):
            if k in data:
                data[k] = json.loads(data[k])
        try:
            result = await getattr(self, "on_" + method.lower(), self.default)(data)
        except web.HTTPException as e:
            return web.json_response({"ok": False, "error_code": e.status, "description": e.text}, status=e.status)
        return web.json_response({"ok": True, "result": result})

    async def default(self, data):
        return True

    async def on_getme(self, data):
        fields = GetMe.__returning__.model_fields  # the class and its required fields differ between aiogram versions
        flags = {name: False for name, f in fields.items() if f.is_required()}
        return {**flags, "id": 1, "is_bot": True, "first_name": "Test Shop", "username": "test_shop_bot"}

    async def on_getupdates(self, data):
        offset = int(data.get("offset") or 0)
        self._updates = [u for u in self._updates if u["update_id"] >= offset]
        if not self._updates:
            self._new.clear()
            try:
                await asyncio.wait_for(self._new.wait(), 0.2)
            except asyncio.TimeoutError:
                pass
        return self._updates

    def push(self, **update):
        self._updates.append({"update_id": self.next_id(), **update})
        self._new.set()

    def check(self, data, limit):
        text = data.get("text", data.get("caption", ""))
        parser = Html()
        parser.feed(text)
        assert not parser.open, "unclosed tag in " + text
        assert 0 < len(re.sub(r"<[^>]+>", "", text)) <= limit, len(text)
        for row in (data.get("reply_markup") or {}).get("inline_keyboard", []):
            assert row
            for b in row:
                assert b["text"]
                assert ("url" in b) != ("callback_data" in b)
                assert len(b.get("callback_data", "").encode()) <= 64

    def store(self, data, **extra):
        chat = int(data["chat_id"])
        if chat in self.blocked:
            raise web.HTTPForbidden(text="Forbidden: bot was blocked by the user")
        message = {
            "message_id": self.next_id(), "date": int(time.time()), "chat": {"id": chat, "type": "private"},
            "from": {"id": 1, "is_bot": True, "first_name": "Test Shop"},
            "reply_markup": data.get("reply_markup"), **extra,
        }
        self.chats.setdefault(chat, {})[message["message_id"]] = message
        return {k: v for k, v in message.items() if v is not None}

    async def on_sendmessage(self, data):
        self.check(data, 4096)
        return self.store(data, text=data["text"])

    async def on_sendphoto(self, data):
        self.check(data, 1024)
        photo = {"file_id": data["photo"], "file_unique_id": "u", "width": 1, "height": 1}
        return self.store(data, caption=data["caption"], photo=[photo])

    async def on_senddocument(self, data):
        self.check(data, 1024)
        if self.refuse_files:
            raise web.HTTPBadRequest(text="Bad Request: wrong file identifier/HTTP URL specified")
        return self.store(data, caption=data["caption"], document={"file_id": data["document"], "file_unique_id": "u"})

    async def on_editmessagetext(self, data):
        self.check(data, 4096)
        message = self.chats.get(int(data["chat_id"]), {}).get(int(data["message_id"]))
        if not message:
            raise web.HTTPBadRequest(text="Bad Request: message to edit not found")
        if message["text"] == data["text"] and message["reply_markup"] == data.get("reply_markup"):
            raise web.HTTPBadRequest(text="Bad Request: message is not modified")
        message.update(text=data["text"], reply_markup=data.get("reply_markup"))
        return {k: v for k, v in message.items() if v is not None}

    async def on_editmessagemedia(self, data):
        media = data["media"]
        assert media["type"] == "photo" and media["parse_mode"] == "HTML"
        self.check({**data, "caption": media["caption"]}, 1024)
        message = self.chats[int(data["chat_id"])][int(data["message_id"])]
        photo = {"file_id": media["media"], "file_unique_id": "u", "width": 1, "height": 1}
        message.update(caption=media["caption"], photo=[photo], reply_markup=data.get("reply_markup"))
        return {k: v for k, v in message.items() if v is not None}

    async def on_deletemessage(self, data):
        self.chats[int(data["chat_id"])].pop(int(data["message_id"]), None)
        return True

    async def on_answercallbackquery(self, data):
        self.alerts.append(data.get("text") or "")
        return True

    async def on_getfile(self, data):
        return {"file_id": data["file_id"], "file_unique_id": "u", "file_path": data["file_id"]}

    async def download(self, request):
        return web.Response(body=self.files[request.match_info["path"]])


class OroPay:
    def __init__(self):
        self.invoices = {}
        self.risk = "low"
        self.refunds = []
        self.fail_create = None
        self.fail_refund = None
        self.down = False

    @web.middleware
    async def guard(self, request, handler):
        if request.path.startswith("/oropay/"):
            if self.down:
                return web.json_response({"ok": False, "error": "down"}, status=503)
            if request.headers.get("Authorization") != "Bearer " + KEY:
                return web.json_response({"ok": False, "error": "unknown key"}, status=401)
        return await handler(request)

    async def list(self, request):
        return web.json_response({"ok": True, "invoices": [], "nextCursor": None})

    async def create(self, request):
        body = await request.json()
        if self.fail_create:
            return web.json_response({"ok": False, "error": self.fail_create}, status=400)
        assert re.fullmatch(r"\d+\.\d\d", body["amount"])
        assert re.fullmatch(r"https://t\.me/test_shop_bot\?start=o\d+", body["returnUrl"])
        code = "PR%d" % (len(self.invoices) + 1)
        self.invoices[code] = {
            "code": code, "status": "PENDING", "orderId": body["orderId"], "description": body["description"],
            "amount": body["amount"], "charged": body["amount"], "currency": body["currency"],
            "expiresAt": self.at(3600), "paidWith": None, "test": body.get("test", False),
            "paymentMethods": body.get("paymentMethods") or ["address", "telegram"],
            "payUrl": "https://t.me/OroPayBot?start=pay_" + code, "checkoutUrl": "https://oropay.app/pay/" + code,
        }
        return web.json_response({"ok": True, "invoice": self.invoices[code]})

    @staticmethod
    def at(seconds):
        return datetime.fromtimestamp(time.time() + seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    async def get(self, request):
        return web.json_response({"ok": True, "invoice": self.invoices[request.match_info["code"]]})

    async def cancel(self, request):
        invoice = self.invoices[request.match_info["code"]]
        if invoice["status"] == "PAID":
            return web.json_response({"ok": False, "error": "already paid"}, status=400)
        invoice["status"] = "CANCELLED"
        return web.json_response({"ok": True, "invoice": invoice})

    async def stars(self, request):
        invoice = self.invoices[request.match_info["code"]]
        assert invoice["paymentMethods"] == ["stars"] and not invoice["test"]
        if request.method == "GET":
            return web.json_response({"ok": True, "payment": {"status": "held", "buyer": {"risk": self.risk}}})
        amount = int(-(-float(invoice["amount"]) * 100 // 1.3))
        return web.json_response({"ok": True, "stars": {"amount": amount, "url": "https://t.me/$" + invoice["code"]}})

    async def refund(self, request):
        if self.fail_refund:
            return web.json_response({"ok": False, "code": self.fail_refund, "error": "No refund"}, status=403)
        self.refunds.append((request.path.split("/")[-1], request.match_info["code"], await request.json()))
        return web.json_response({"ok": True, "refund": {}})

    def pay(self, code, paid_with="crypto"):
        self.invoices[code].update(status="PAID", paidWith=None if self.invoices[code]["test"] else paid_with)


async def serve(telegram, oropay):
    app = web.Application(middlewares=[oropay.guard])
    app.router.add_post("/bot{token}/{method}", telegram.handle)
    app.router.add_get("/file/bot{token}/{path}", telegram.download)
    app.router.add_get("/oropay/invoices", oropay.list)
    app.router.add_post("/oropay/invoice", oropay.create)
    app.router.add_get("/oropay/invoice/{code}", oropay.get)
    app.router.add_post("/oropay/invoice/{code}/cancel", oropay.cancel)
    app.router.add_route("*", "/oropay/invoice/{code}/stars", oropay.stars)
    app.router.add_post("/oropay/invoice/{code}/stars/refund", oropay.refund)
    app.router.add_post("/oropay/v1/invoices/{code}/refund", oropay.refund)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, "http://127.0.0.1:%d" % site._server.sockets[0].getsockname()[1]
