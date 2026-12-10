import json
from datetime import datetime, timedelta, timezone

import bot

NOW = datetime(2026, 11, 18, 10, 0, tzinfo=timezone.utc)
END = datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc)


def lot(i, fit="direct"):
    return (f"Лот {i} <b>", 1500000, END, f"https://x/{i}?a=1&b=2", "ГУ «Аппарат акима»", fit, "Окна ПВХ")


def test_link_token_round_trip_and_rejections():
    token = bot.make_token("s3cret", 42, now=1000)
    assert len(token) <= 64 and all(c.isalnum() or c in "-_" for c in token)  # Telegram's start limit
    assert bot.read_token("s3cret", token, now=1000) == 42
    assert bot.read_token("s3cret", token, now=1000 + bot.LINK_TTL + 1) is None   # expired
    assert bot.read_token("other", token, now=1000) is None                       # wrong secret
    forged = "2b" + token[2:]                                                     # another user id
    assert bot.read_token("s3cret", forged, now=1000) is None
    assert bot.read_token("s3cret", "garbage", now=1000) is None


def test_lot_block_escapes_and_shows_the_facts():
    text = bot.lot_block(1, lot(0), NOW)
    assert "🎯 <b>1. Лот 0 &lt;b&gt;</b>" in text                      # a lot name cannot break the markup
    assert "💰 1 500 000 ₸ · ⏳ до 20.11 15:00 (осталось 2 дн.)" in text   # Almaty time
    assert "🧩 Ваш товар: <i>Окна ПВХ</i>" in text
    assert '<a href="https://x/0?a=1&amp;b=2">' in text
    assert bot.time_left(NOW + timedelta(hours=5), NOW) == "5 ч"
    assert bot.time_left(NOW + timedelta(minutes=20), NOW) == "меньше часа"


def test_list_pages_and_pager():
    rows = [lot(i) for i in range(12)]
    text, pages = bot.list_page("Лента", rows, 2, "пусто", NOW)
    assert pages == 3 and "всего 12" in text and "11. Лот 10" in text and "Лот 9 " not in text
    assert bot.list_page("Лента", rows, 99, "пусто", NOW)[0] == text          # a page past the end is the last one
    assert bot.list_page("Лента", [], 0, "пусто", NOW) == ("<b>Лента</b>\n\nпусто", 1)
    first = json.loads(bot.pager_kb("feed", 0, 3))["inline_keyboard"][0]
    assert [b["callback_data"] for b in first] == ["noop", "noop", "feed:1"]
    assert len(json.loads(bot.pager_kb("feed", 0, 1))["inline_keyboard"]) == 1  # one page: no arrows
    for row in json.loads(bot.menu_kb())["inline_keyboard"]:
        for button in row:
            assert len(button.get("callback_data", "")) <= 64                   # Telegram's limit


def test_digest_text():
    assert bot.digest_text("ТОО Ромашка", [], []) is None
    text = bot.digest_text("ТОО Ромашка", [lot(i) for i in range(7)], [lot(9, None)], NOW)
    assert "🆕 Новые подходящие лоты: 7" in text and "…и ещё 2" in text and "Лот 5" not in text
    assert "⏰ Скоро срок у лотов в работе: 1" in text


def test_banner_falls_back_to_text_and_edit_under_a_picture_sends_anew(monkeypatch):
    tg, calls = bot.Telegram("x"), []
    monkeypatch.setattr(bot.Telegram, "banner_id", None)
    monkeypatch.setattr(tg, "upload", lambda *a, **k: {"ok": False, "description": "boom"})
    monkeypatch.setattr(tg, "call", lambda method, **k: calls.append((method, k.get("message_id"))) or (
        {"ok": False, "description": "Bad Request: there is no text in the message to edit"}
        if method == "editMessageText" else {"ok": True}))
    assert tg.send_banner(1, "привет") and calls == [("sendMessage", None)]
    calls.clear()
    assert tg.send(1, "лента", message_id=9) and calls == [("editMessageText", 9), ("sendMessage", None)]


def test_alerts_go_by_day_only_and_start_from_the_later_of_cursor_and_digest(monkeypatch):
    lot = ("Окна ПВХ", 1_000_000, None, "https://x/1", "Школа №12", "direct", "окна")
    day = datetime(2026, 11, 18, 7, 0, tzinfo=timezone.utc)      # 12:00 Almaty
    digest = day - timedelta(hours=3)
    asked, sent = [], []
    monkeypatch.setattr(bot, "_rows", lambda conn, sql, **p: [(10, 1, digest), (11, 1, digest), (12, 2, digest)])
    monkeypatch.setattr(bot, "new_lots", lambda conn, company, since: asked.append((company, since)) or ([lot] if company == 1 else []))

    class Tg:
        def send(self, chat_id, text, keyboard=None):
            sent.append((chat_id, text))
            return True

    since = day - timedelta(minutes=30)
    assert bot.send_alerts(None, Tg(), since, day) == 2
    assert [c for c, _ in sent] == [10, 11] and "Новый подходящий лот" in sent[0][1] and "Окна ПВХ" in sent[0][1]
    assert asked == [(1, since), (2, since)]                     # one query per company
    # The cursor is older than the digest (the bot restarted): the digest wins.
    asked.clear()
    bot.send_alerts(None, Tg(), digest - timedelta(hours=5), day)
    assert asked[0] == (1, digest)
    # 23:00 Almaty: silence.
    assert bot.send_alerts(None, Tg(), since, day + timedelta(hours=11)) == 0


def test_opening_goes_to_every_chat_with_a_button_and_the_poll_ends_at_the_next_opening(monkeypatch):
    now = datetime(2026, 12, 8, 4, 0, tzinfo=timezone.utc)
    row = ("Технадзор <b>", 8_746_332, now + timedelta(days=3), "https://x/1", "ГУ «Отдел строительства»", None, None)
    asked, sent = [], []
    monkeypatch.setattr(bot, "_rows", lambda conn, sql, **p: asked.append(p) or [(10, *row), (11, *row[:3], None, *row[4:])])

    class Tg:
        def send(self, chat_id, text, keyboard=None):
            sent.append((chat_id, text, keyboard))
            return True

    since = now - timedelta(seconds=40)
    assert bot.send_openings(None, Tg(), since, now) == 2 and asked == [{"since": since, "now": now}]
    assert "🟢 <b>Приём заявок открыт</b>" in sent[0][1] and "Технадзор &lt;b&gt;" in sent[0][1]
    assert json.loads(sent[0][2])["inline_keyboard"][0][0]["url"] == "https://x/1"
    assert sent[1][2] is None                                    # a lot without a link: no button

    for nearest, seconds in ((None, bot.LONG_POLL), (now + timedelta(hours=2), bot.LONG_POLL),
                             (now + timedelta(seconds=7, milliseconds=300), 8), (now + timedelta(milliseconds=200), 1)):
        monkeypatch.setattr(bot, "_rows", lambda conn, sql, n=nearest, **p: [(n,)])
        assert bot.poll_seconds(None, now) == seconds


def test_a_reset_connection_is_retried_and_then_reported_not_raised(monkeypatch):
    import io
    import urllib.error
    monkeypatch.setattr(bot, "NET_PAUSE", 0)
    tries = []

    def flaky(url, data, timeout):
        tries.append(url)
        if len(tries) < 3:
            raise urllib.error.URLError(ConnectionResetError(104, "Connection reset by peer"))
        return io.BytesIO(b'{"ok": true}')

    monkeypatch.setattr(bot.urllib.request, "urlopen", flaky)
    assert bot.Telegram("x").call("sendMessage", chat_id=1) == {"ok": True} and len(tries) == 3

    tries.clear()
    monkeypatch.setattr(bot.urllib.request, "urlopen", lambda *a, **k: tries.append(1) or (_ for _ in ()).throw(TimeoutError("read timed out")))
    answer = bot.Telegram("x").call("getUpdates")
    assert answer["ok"] is False and "timed out" in answer["description"] and len(tries) == bot.NET_ATTEMPTS
    assert bot.Telegram("x").send(1, "привет") is False          # a failed send is logged, not raised
