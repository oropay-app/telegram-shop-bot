"""python -m shopbot: settings, first run, wrong keys."""

import asyncio
import os
import signal
import sys

import pytest
from fakes import KEY, OroPay, Telegram, serve

from shopbot import config

TOKEN = "1:" + "a" * 35
NAMES = ("BOT_TOKEN", "OROPAY_API_KEY", "CURRENCY", "ADMIN_IDS", "PUBLIC_URL", "OROPAY_WEBHOOK_SECRET", "PORT", "DB_PATH")


@pytest.fixture(autouse=True)
def clean(tmp_path, monkeypatch):
    for name in NAMES:
        monkeypatch.setenv(name, "")  # so that monkeypatch puts the old value back afterwards
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)


def test_first_run_asks_and_remembers(tmp_path, monkeypatch, capsys):
    answers = iter([" %s " % TOKEN, KEY])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    cfg = config.load()
    assert (cfg.bot_token, cfg.api_key) == (TOKEN, KEY)
    assert TOKEN not in repr(cfg) and KEY not in repr(cfg)
    assert (tmp_path / ".env").stat().st_mode & 0o077 == 0
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
    assert config.load() == cfg  # does not ask again


@pytest.mark.parametrize("lines, words", [
    ("", "BOT_TOKEN"),
    ("BOT_TOKEN=" + TOKEN, "OROPAY_API_KEY"),
    ("BOT_TOKEN=%s\nOROPAY_API_KEY=%s\nCURRENCY=GBP" % (TOKEN, KEY), "CURRENCY"),
    ("BOT_TOKEN=%s\nOROPAY_API_KEY=%s\nADMIN_IDS=@me" % (TOKEN, KEY), "ADMIN_IDS"),
    ("BOT_TOKEN=%s\nOROPAY_API_KEY=%s\nPUBLIC_URL=https://a.example" % (TOKEN, KEY), "OROPAY_WEBHOOK_SECRET"),
])
def test_wrong_settings_are_explained(tmp_path, monkeypatch, lines, words):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    (tmp_path / ".env").write_text(lines)
    with pytest.raises(SystemExit, match=words):
        config.load()


@pytest.mark.parametrize("key, code", [(KEY, 0), ("cxc_wrong", 1)])
def test_the_real_process(tmp_path, key, code):
    async def story():
        runner, url = await serve(Telegram(), OroPay())
        env = {**os.environ, "BOT_TOKEN": TOKEN, "OROPAY_API_KEY": key, "OROPAY_BASE_URL": url + "/oropay", "BOT_API_URL": url,
               "DB_PATH": str(tmp_path / "shop.db"), "PYTHONPATH": os.path.dirname(os.path.dirname(__file__))}
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "shopbot", env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        output = b""
        while line := await asyncio.wait_for(process.stdout.readline(), 20):
            output += line
            if b"Run polling" in line:
                process.send_signal(signal.SIGTERM)
        await process.wait()
        await runner.cleanup()
        return process.returncode, output.decode()

    returncode, output = asyncio.run(story())
    assert returncode == code, output
    assert "Traceback" not in output and "Unclosed" not in output and key not in output, output
    assert ("https://t.me/test_shop_bot?start=admin_" in output) == (code == 0)
    assert ("does not accept OROPAY_API_KEY: unknown key" in output) == (code == 1)
