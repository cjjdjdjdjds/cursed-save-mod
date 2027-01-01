"""Офлайн-проверка VK-мода: фейковый транспорт VK API, без сети."""
import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["VK_DATA_FILE"] = tempfile.mktemp(suffix=".json")
os.environ.setdefault("VK_TOKEN", "test-token")

import handlers  # noqa: E402
from config import OWNER_ID  # noqa: E402
from handlers import VKMod, attachment_url, parse_message_event  # noqa: E402
from storage import Storage, storage  # noqa: E402
from vk_api import VK, VKError, is_transient, should_switch_token  # noqa: E402
from utils import (  # noqa: E402
    parse_autoresponse_args,
    parse_spam_args,
    split_long,
    to_bold,
)

handlers.BOLD_DELAY = 0

PASS = 0
FAIL = 0


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL += 1
        print(f"  ❌ {name} {extra}")


class FakeVK:
    def __init__(self):
        self.sent = []
        self.deleted = []
        self.edits = []
        self.history_items = []
        self.download_data = b"hello world"
        self.users = {}
        self.deny_for_all = False
        self.by_id = None
        self.forwarded = []

    async def send(self, peer_id, text, **kw):
        self.sent.append((peer_id, text))
        return len(self.sent)

    async def delete(self, ids, for_all=False, peer_id=None):
        self.deleted.append((list(ids), for_all))
        if for_all and self.deny_for_all:
            raise RuntimeError("[15] Access denied: только свои сообщения")
        return 1

    async def edit(self, peer_id, message_id, text, **kw):
        self.edits.append((peer_id, message_id, text))
        return 1

    async def history(self, peer_id, count=50, start_message_id=None):
        return self.history_items

    async def users_get(self, user_ids, fields=""):
        if isinstance(user_ids, int) or str(user_ids).isdigit():
            uid = int(user_ids)
            return [self.users.get(uid, {"id": uid, "first_name": "Иван", "last_name": "Петров"})]
        return [self.users.get(1, {"id": 1, "first_name": "Screen", "last_name": "Name"})]

    async def download(self, url, limit):
        return self.download_data

    async def get_by_id(self, message_ids, peer_id=None):
        return self.by_id

    async def forward(self, target_peer, from_peer, message_ids, message=""):
        self.forwarded.append((target_peer, from_peer, list(message_ids), message))
        return 900 + len(self.forwarded)


def fresh_storage():
    storage.path = tempfile.mktemp(suffix=".json")
    storage.data = {
        "bold": False,
        "autoresponse": {"enabled": False, "text": "", "cooldown_minutes": 5},
        "muted": {},
        "last_autoresponse": {},
    }
    return storage


def msg(text="", out=True, peer=555, mid=10, flags=None, attachments=None):
    if flags is None:
        flags = 2 if out else 0
    return {
        "id": mid,
        "flags": flags,
        "peer_id": peer,
        "ts": 1_700_000_000,
        "text": text,
        "attachments": attachments or [],
        "out": out,
    }


def run(coro):
    return asyncio.run(coro)


def main():
    print("— парсинг событий —")
    ev = parse_message_event([4, 123, 2, 777, 1700000000, "привет", {"from": 777}])
    check("список → id", ev["id"] == 123)
    check("список → out", ev["out"] is True)
    check("список → текст", ev["text"] == "привет")
    ev2 = parse_message_event({"id": 5, "flags": 0, "peer_id": 9, "text": "x", "out": 0})
    check("словарь → peer", ev2["peer_id"] == 9 and ev2["out"] is False)
    ev3 = parse_message_event([4, 1, 0, 2, 3, "t", [{"type": "doc"}]])
    check("вложения из списка", ev3["attachments"] == [{"type": "doc"}])

    print("— жирный шрифт —")
    check("строчные", to_bold("abc") == "𝐚𝐛𝐜")
    check("заглавные", to_bold("ABC") == "𝐀𝐁𝐂")
    check("цифры", to_bold("123") == "𝟏𝟐𝟑")
    check("прочее не трогаем", to_bold("привет, мир! 2") == "привет, мир! 𝟐")

    print("— временные ошибки VK —")
    check("квота 2222 — повторяем", is_transient(VKError(2222, "API quota exceeded")) is True)
    check("лимит 6 — повторяем", is_transient(VKError(6, "too many requests")) is True)
    check("флуд 9 — повторяем", is_transient(VKError(9, "flood control")) is True)
    check("внутренняя 10 — повторяем", is_transient(VKError(10, "internal")) is True)
    check("токен 5 — фатально", is_transient(VKError(5, "auth failed")) is False)
    check("права 7 — фатально", is_transient(VKError(7, "no rights")) is False)

    # 2222 не должна ронять процесс: main.verify_token повторяет запрос
    import main as main_mod

    class QuotaVK:
        def __init__(self):
            self.calls = 0

        async def users_get(self, user_ids, fields=""):
            self.calls += 1
            if self.calls == 1:
                raise VKError(2222, "API quota exceeded")
            return [{"id": OWNER_ID, "first_name": "Владелец"}]

    class BadTokenVK:
        async def users_get(self, user_ids, fields=""):
            raise VKError(5, "User authorization failed")

    real_sleep = asyncio.sleep
    asyncio.sleep = lambda *a, **k: real_sleep(0)
    try:
        quota_vk = QuotaVK()
        profile = run(main_mod.verify_token(quota_vk, attempts=3))
        check("2222 → повтор и профиль", profile and profile["id"] == OWNER_ID)
        check("2222 → было 2 запроса", quota_vk.calls == 2)
        fatal = False
        try:
            run(main_mod.verify_token(BadTokenVK(), attempts=3))
        except VKError as e:
            fatal = e.code == 5
        check("ошибка 5 (плохой токен) — сразу наверх", fatal is True)
    finally:
        asyncio.sleep = real_sleep

    print("— пул токенов —")
    check("2222 → берём другой токен", should_switch_token(2222) is True)
    check("5 → берём другой токен", should_switch_token(5) is True)
    check("7 (нет прав) → не переключаемся", should_switch_token(7) is False)
    check("100 (плохой параметр) → не переключаемся", should_switch_token(100) is False)
    pool = VK(["token-a", "token-b", "token-c"])
    check("стартуем с первого", pool.token == "token-a" and pool.info() == "#1/3")
    check("ротация → второй", pool.rotate() is True and pool.token == "token-b")
    pool.rotate()
    check("ротация по кругу", pool.token == "token-c")
    pool.rotate()
    check("вернулись к первому", pool.token == "token-a")
    check("счётчик переключений", pool.switches == 3)
    pool.rotate()  # ушли на резервный
    pool._since_switch -= 10_000  # как будто сидим на нём давно
    check("возврат на основной по таймеру", pool.maybe_return_to_primary() is True and pool.token == "token-a")
    pool._since_switch -= 10_000
    check("на основном возвращаться некуда", pool.maybe_return_to_primary() is False)

    single = VK("only-one")
    check("один токен — ротации нет", single.rotate() is False and single.token == "only-one")
    check("info для одного", single.info() == "#1/1")

    from check_token import decode_perms  # noqa: E402

    class PermVK(VK):
        def __init__(self, mask):
            super().__init__("t")
            self.mask = mask

        async def permissions(self):
            return self.mask

    check("messages в правах → True", run(PermVK(4096).has_messages_scope()) is True)
    check("нет messages → False", run(PermVK(2).has_messages_scope()) is False)
    check("VK не ответил → None", run(PermVK(-1).has_messages_scope()) is None)

    # колбэк для диагностики (/status)
    got = []
    diag_vk = FakeVK()
    diag_mod = VKMod(diag_vk, on_command=lambda name, m: got.append((name, m["peer_id"])))
    run(diag_mod.handle(msg("/help", peer=555, mid=99)))
    check("колбэк команды вызван", got == [("help", 555)])

    # снимок /status
    main_mod = sys.modules["main"]
    main_mod.STATE["started"] = 0
    main_mod.STATE["last_event"] = 0
    main_mod.STATE["active_token"] = "#2/3 (резервный)"
    snap = main_mod.diag_snapshot()
    check("diag: есть hint при тишине", "не приходили" in snap["hint"])
    check("diag: токен без самого токена", snap["token"] == "#2/3 (резервный)")
    main_mod.STATE["last_event"] = 1
    check("diag: события доходят", main_mod.diag_snapshot()["hint"] == "события доходят")
    main_mod.STATE["last_event"] = 0

    check("права: messages+offline", decode_perms(4096 + 65536) == ["messages", "offline"])
    check("права: пустая маска", decode_perms(0) == [])
    check("права: friends+photos", decode_perms(2 + 4) == ["friends", "photos"])

    print("— мелочи из отчётов —")
    from handlers import plain_text  # noqa: E402

    check("&quot; → кавычки", plain_text("&quot;привет&quot;") == '"привет"')
    check("&amp; → амперсанд", plain_text("a &amp; b") == "a & b")
    check("обычный текст не меняем", plain_text('«текст» 5') == '«текст» 5')

    # автоответ не жирним: нашёл свой же отправленный id и не редактирует
    st = fresh_storage()
    st.set_bold(True)
    st.set_autoresponse("&quot;Я занят&quot;", 5)
    vk = FakeVK()
    mod = VKMod(vk)
    run(mod.handle(msg("привет", out=False, peer=321, mid=60)))
    check("автоответ: сущности раскрыты", any("Я занят" in t and "quot" not in t for _, t in vk.sent))
    sent_id = 1
    run(mod.handle(msg("Я занят", out=True, peer=321, mid=sent_id)))
    check("автоответ не жирнится", vk.edits == [])

    # /spam: причина ошибки в отчёте
    class DenyVK(FakeVK):
        async def send(self, peer_id, text, **kw):
            if peer_id != OWNER_ID:
                raise VKError(900, "Нельзя отправить сообщение этому пользователю")
            return await super().send(peer_id, text, **kw)

    st = fresh_storage()
    deny = DenyVK()
    mod = VKMod(deny)
    run(mod.handle(msg("/spam 3 текст", peer=900, mid=70)))
    report = "\n".join(t for _, t in deny.sent)
    check("спам: причина в отчёте", "Причина" in report and "900" in report)
    check("спам: статистика ошибок", mod.stats["send_failed"] >= 1)

    # цель в беседе — из ответа на сообщение
    st = fresh_storage()
    reply_vk = FakeVK()
    reply_vk.by_id = {"reply_message": {"from_id": 555, "text": "его сообщение"}}
    mod = VKMod(reply_vk)
    run(mod.handle(msg("/mute", peer=2_000_000_001, mid=71)))
    check("мут в беседе по ответу", st.is_muted(555))

    # как мод достаёт сообщение, на которое ответили (глобальные id vs cmids)
    class StrategyVK(VK):
        def __init__(self, results):
            super().__init__("t")
            self.results = list(results)
            self.calls = []

        async def call(self, method, **params):
            self.calls.append((method, params))
            if method == "messages.getById":
                res = self.results.pop(0)
                if isinstance(res, Exception):
                    raise res
                return res
            if method == "messages.getHistory":
                return self.results.pop(0)
            return None

    sv = StrategyVK([{"items": [{"id": 5, "reply_message": {"id": 9}}]}])
    item = run(sv.get_by_id(5, 777))
    check("getById: сначала без peer_id", sv.calls[0][1].get("peer_id") is None)
    check("getById: нашёл reply_message", (item or {}).get("reply_message", {}).get("id") == 9)

    sv2 = StrategyVK([VKError(100, "bad id"), {"items": [{"id": 5, "reply_message": {"id": 9}}]}])
    item2 = run(sv2.get_by_id(5, 777))
    check("getById: фолбэк с peer_id", sv2.calls[1][1].get("peer_id") == 777 and item2 is not None)

    sv3 = StrategyVK([{"items": []}, {"items": []}, {"items": [{"id": 5, "reply_message": {"id": 9}}]}])
    item3 = run(sv3.get_by_id(5, 777))
    check("getById: фолбэк в историю", sv3.calls[-1][0] == "messages.getHistory" and item3 is not None)

    sv4 = StrategyVK([{"items": []}, {"items": []}, {"items": []}])
    check("getById: ничего не нашлось → None", run(sv4.get_by_id(5, 777)) is None)

    print("— /save, /get, /list —")
    st = fresh_storage()
    vk = FakeVK()
    vk.by_id = {
        "reply_message": {
            "id": 5001,
            "peer_id": 777,
            "from_id": 777,
            "text": "важное сообщение",
            "date": 1_700_000_500,
            "attachments": [{"type": "photo"}, {"type": "photo"}],
        }
    }
    mod = VKMod(vk)
    run(mod.handle(msg("/save", peer=777, mid=80)))
    check("/save: переслано в «Избранное»",
          vk.forwarded and vk.forwarded[-1][0] == OWNER_ID and vk.forwarded[-1][2] == [5001])
    check("/save: в метке номер записи", "#1" in vk.forwarded[-1][3])
    check("/save: все вложения учтены",
          len(st.saved_list()) == 1 and st.saved_list()[0]["media"] == 2)
    check("/save: отчёт", any("Сохранено #1" in t for _, t in vk.sent))

    run(mod.handle(msg("/list", mid=81)))
    check("/list: превью и автор", any("важное сообщение" in t and "Иван" in t for _, t in vk.sent))

    vk2 = FakeVK()
    mod2 = VKMod(vk2)
    run(mod2.handle(msg("/get", peer=777, mid=82)))
    check("/get: пересылает из «Избранного» в чат",
          vk2.forwarded and vk2.forwarded[-1][1] == OWNER_ID and vk2.forwarded[-1][0] == 777)
    check("/get: именно сохранённая копия",
          vk2.forwarded[-1][2] == [st.saved_list()[0]["saved_message_id"]])

    run(mod2.handle(msg("/get 5", peer=777, mid=83)))
    check("/get 5: понятная ошибка", any("Записи №5" in t for _, t in vk2.sent))

    vk3 = FakeVK()
    mod3 = VKMod(vk3)
    run(mod3.handle(msg("/save", peer=777, mid=84)))
    check("/save без ответа: не смог прочитать", any("Не смог прочитать" in t for _, t in vk3.sent))
    check("/save без ответа: ничего не сохранено", len(st.saved_list()) == 1)

    vk3b = FakeVK()
    vk3b.by_id = {"id": 84, "text": "/save", "peer_id": 777}  # сообщение есть, но это не ответ
    mod3b = VKMod(vk3b)
    run(mod3b.handle(msg("/save", peer=777, mid=86)))
    check("/save: сообщение не является ответом",
          any("не является ответом" in t for _, t in vk3b.sent))

    vk4 = FakeVK()
    mod4 = VKMod(vk4)
    run(mod4.handle(msg("/get 1", peer=777, mid=85)))
    check("/get 1: по номеру", vk4.forwarded and vk4.forwarded[-1][2] == [900 + 1])

    run(mod4.handle(msg("/status", mid=86)))
    check("/status: счётчик сохранённого", any("Сохранено: 1" in t for _, t in vk4.sent))

    print("— разбор аргументов —")
    c, t, err = parse_spam_args("5 привет мир")
    check("spam ок", (c, t, err) == (5, "привет мир", None))
    check("spam без текста", parse_spam_args("5")[2] is not None)
    check("spam не число", parse_spam_args("много текст")[2] is not None)
    check("spam лимит", parse_spam_args("5000 x")[2] is not None)
    a, text, mins, err = parse_autoresponse_args('"Я занят" 15')
    check("autoresponse ок", (a, text, mins, err) == ("set", "Я занят", 15, None))
    check("autoresponse off", parse_autoresponse_args("off")[0] == "off")
    check("autoresponse status", parse_autoresponse_args("")[0] == "status")
    check("autoresponse без минут", parse_autoresponse_args('"текст"')[3] is not None)
    check("split_long режет", len(split_long("a\n" * 5000)) > 1)

    print("— вложения —")
    url, name = attachment_url({"type": "doc", "doc": {"url": "https://x/y.pdf", "title": "y.pdf"}})
    check("doc url", url == "https://x/y.pdf" and name == "y.pdf")
    url, _ = attachment_url(
        {"type": "photo", "photo": {"sizes": [{"url": "s", "width": 10, "height": 10},
                                             {"url": "l", "width": 800, "height": 600}]}}
    )
    check("photo — берём большую", url == "l")
    check("неизвестное вложение", attachment_url({"type": "audio"}) == (None, ""))

    print("— хранилище —")
    st = fresh_storage()
    st.set_bold(True)
    check("bold сохраняется", Storage(st.path).is_bold() is True)
    st.mute_user(4242, "Тест")
    check("мьют есть", st.is_muted(4242) and st.has_said(4242) is False)
    st.mark_said(4242)
    check("сказали «Помолчи.»", st.has_said(4242) is True)
    check("список мьютов", st.get_muted_list() == [(4242, "Тест")])
    check("размьют", st.unmute_user(4242) is True and st.is_muted(4242) is False)
    check("размьют повторно", st.unmute_user(4242) is False)
    st.set_autoresponse("занят", 5)
    check("автоответ включён", st.get_autoresponse()["enabled"] is True)
    check("кулдаун ещё не истёк", st.should_autorespond(555) is True)
    st.mark_autoresponded(555)
    check("после отправки кулдаун", st.should_autorespond(555) is False)
    st.disable_autoresponse()
    check("автоответ выключен", st.should_autorespond(555) is False)

    print("— команды —")
    st = fresh_storage()
    vk = FakeVK()
    mod = VKMod(vk)

    run(mod.handle(msg("/help")))
    check("/help удалён для всех", vk.deleted and vk.deleted[-1][1] is True)
    check("/help → в «Избранное»", vk.sent[-1][0] == OWNER_ID and "Команды" in vk.sent[-1][1])

    st = fresh_storage()
    vk = FakeVK()
    mod = VKMod(vk)
    run(mod.handle(msg("/mute", peer=900)))
    check("/mute: удалён", vk.deleted and vk.deleted[-1][0] == [10])
    check("/mute: «Помолчи.» в диалог", (900, "Помолчи.") in vk.sent)
    check("/mute: цель записана", st.is_muted(900))
    check("/mute: отчёт владельцу", any(p == OWNER_ID and "Замучен" in t for p, t in vk.sent))

    vk = FakeVK()
    mod = VKMod(vk)
    run(mod.handle(msg("ааа", out=False, peer=900, mid=11)))
    check("мут: сообщение удалено", vk.deleted[-1][0] == [11])
    check("мут: «Помолчи.» второй раз не шлём", vk.sent == [])
    # VK не даёт удалять чужие сообщения «у всех» — мод должен скрыть их хотя бы у себя
    st.mute_user(901, "Тест")
    vk = FakeVK()
    vk.deny_for_all = True
    mod = VKMod(vk)
    run(mod.handle(msg("мусор", out=False, peer=901, mid=13)))
    check("мут: сначала пробуем удалить у всех",
          vk.deleted and vk.deleted[0][0] == [13] and vk.deleted[0][1] is True)
    check("мут: откат на удаление у себя",
          len(vk.deleted) == 2 and vk.deleted[1][1] is False)
    check("мут: «Помолчи.» всё равно уходит", (901, "Помолчи.") in vk.sent)

    vk = FakeVK()
    mod = VKMod(vk)
    run(mod.handle(msg("/unmute", peer=900, mid=12)))
    check("/unmute: снят", st.is_muted(900) is False)
    check("/unmute: отчёт", any("Размучен" in t for _, t in vk.sent))

    # цель по id и по экрану
    vk = FakeVK()
    mod = VKMod(vk)
    run(mod.handle(msg("/mute id4242", peer=OWNER_ID, mid=13)))
    check("/mute id… ", st.is_muted(4242))

    st = fresh_storage()
    vk = FakeVK()
    mod = VKMod(vk)
    run(mod.handle(msg("/bold on")))
    check("/bold on", st.is_bold() is True)
    vk = FakeVK()
    mod = VKMod(vk)
    run(mod.handle(msg("Привет, 2024!", out=True, peer=900, mid=20)))
    check("жирный: правка своего сообщения", vk.edits and vk.edits[-1][1] == 20)
    check("жирный: текст стал жирным", vk.edits and vk.edits[-1][2] == to_bold("Привет, 2024!"))
    run(mod.handle(msg("/bold off")))
    check("/bold off", st.is_bold() is False)
    vk = FakeVK()
    mod = VKMod(vk)
    run(mod.handle(msg("обычное", out=True, mid=21)))
    check("жирный выключен — без правок", vk.edits == [])

    st = fresh_storage()
    vk = FakeVK()
    mod = VKMod(vk)
    run(mod.handle(msg("/spam 3 спам", peer=900, mid=30)))
    check("спам: 3 отправки", len([s for s in vk.sent if s[1] == "спам"]) == 3)
    check("спам: отчёт", any("Спам: отправлено 3" in t for _, t in vk.sent))
    vk = FakeVK()
    mod = VKMod(vk)
    run(mod.handle(msg("/spam 9999 x", mid=31)))
    check("спам: ошибка лимита", any("до 1000" in t for _, t in vk.sent))

    st = fresh_storage()
    st.set_autoresponse("Я занят", 10)
    vk = FakeVK()
    mod = VKMod(vk)
    run(mod.handle(msg("привет", out=False, peer=321, mid=40)))
    check("автоответ сработал", (321, "Я занят") in vk.sent)
    vk = FakeVK()
    mod = VKMod(vk)
    run(mod.handle(msg("ещё раз", out=False, peer=321, mid=41)))
    check("автоответ по кулдауну молчит", vk.sent == [])
    vk = FakeVK()
    mod = VKMod(vk)
    run(mod.handle(msg("в беседе", out=False, peer=2_000_000_001, mid=42)))
    check("в беседе автоответа нет", vk.sent == [])

    vk = FakeVK()
    mod = VKMod(vk)
    vk.users[777] = {
        "id": 777, "first_name": "Вася", "last_name": "Пупкин", "domain": "pupkin",
        "city": {"title": "Москва"}, "country": {"title": "Россия"}, "bdate": "1.1.1990",
        "sex": 2, "relation": 3, "online": 1, "followers_count": 12,
        "counters": {"friends": 100, "photos": 5, "videos": 1, "audios": 0},
        "contacts": {"mobile_phone": "+7 999"}, "status": "на связи",
        "is_friend": 1, "verified": 1, "can_write_private_message": 1,
        "education": {"university_name": "МГУ"},
    }
    run(mod.handle(msg("/dox", peer=777, mid=43)))
    report = "\n".join(t for _, t in vk.sent)
    check("/dox: имя", "Вася Пупкин" in report)
    check("/dox: телефон", "+7 999" in report)
    check("/dox: город", "Москва" in report)
    check("/dox: страница", "vk.com/pupkin" in report)

    vk = FakeVK()
    mod = VKMod(vk)
    run(mod.handle(msg("/status", mid=44)))
    check("/status", any("Статус мода" in t for _, t in vk.sent))
    check("/status: строка про токен", any("🔑 Токен" in t for _, t in vk.sent))
    check("/status: статистика", any("Отправлено" in t for _, t in vk.sent))

    vk = FakeVK()
    mod = VKMod(vk)
    vk.download_data = b"MZ\x90\x00 hello http://evil.example/x 1.2.3.4 password"
    run(mod.handle(msg("/check https://files.example/tool.exe", mid=45)))
    report = "\n".join(t for _, t in vk.sent)
    check("/check по ссылке: анализ", "Анализ файла" in report)
    check("/check: опасно", "ОПАСНО" in report)
    check("/check: ссылка внутри", "http://evil.example/x" in report)

    vk = FakeVK()
    mod = VKMod(vk)
    vk.history_items = [
        {"id": 50, "attachments": [{"type": "photo", "photo": {"sizes": [{"url": "https://p/1.jpg", "width": 9, "height": 9}]}}]},
        {"id": 51, "attachments": [{"type": "doc", "doc": {"url": "https://d/a.zip", "title": "a.zip"}}]},
    ]
    vk.download_data = b"PK\x03\x04" + b"\x00" * 20
    run(mod.handle(msg("/check", peer=800, mid=52)))
    check("/check из истории", any("Анализ файла" in t for _, t in vk.sent))

    vk = FakeVK()
    mod = VKMod(vk)
    vk.history_items = []
    run(mod.handle(msg("/check", peer=801, mid=53)))
    check("/check без файла", any("Не нашёл файл" in t for _, t in vk.sent))

    print("— безопасность —")
    vk = FakeVK()
    mod = VKMod(vk)
    run(mod.handle(msg("/mute", out=False, peer=999, mid=60)))
    check("входящее «/mute» не команда", vk.deleted == [] and not st.is_muted(999))

    vk = FakeVK()
    mod = VKMod(vk)
    handled = run(mod.command(msg("/неизвестно", mid=61), "/неизвестно"))
    check("неизвестная команда не удаляется", handled is False and vk.deleted == [])

    st = fresh_storage()
    vk = FakeVK()
    mod = VKMod(vk)
    run(mod.handle(msg("/mute 1076312001", peer=1, mid=62)))
    check("себя мутить нельзя", st.is_muted(OWNER_ID) is False)

    print("— самовосстановление и диагностика (main.py) —")
    import time as _time

    import main as M

    now = _time.time()

    def state(**kw):
        M.STATE.update(
            {
                "started": now - 3600,
                "events": 0,
                "messages": 0,
                "commands": 0,
                "last_event": 0.0,
                "last_command": "",
                "last_error": "",
                "lp_restarts": 0,
                "lp_polls": 40,
                "lp_crashes": 0,
                "last_poll_ok": now - 10,
                "token_ok": True,
                "token_checked": now,
                "messages_scope": True,
                "active_token": "#1/1",
                "mod_stats": {},
                "owner": "",
            }
        )
        M.STATE.update(kw)

    state()
    check("verdict: поллит, событий нет → подсказка про OWNER_ID",
          "VK_OWNER_ID" in M.verdict(now))
    state(last_poll_ok=now - 900)
    check("verdict: оглох → «long poll не отвечает»", "long poll не отвечает" in M.verdict(now))
    check("is_deaf: молчание 15 мин = глухой", M.is_deaf(now) is True)
    state(token_ok=False)
    check("verdict: мёртвый токен", "не принимает токен" in M.verdict(now))
    state(messages_scope=False)
    check("verdict: нет права messages", "права messages" in M.verdict(now))
    state(last_event=now - 30)
    check("verdict: события идут → «работает»", M.verdict(now).startswith("работает"))
    state(lp_polls=0, last_poll_ok=0.0)
    check("verdict: ещё не поллил → ждём ключи", "ни разу не ответил" in M.verdict(now))

    state()
    snap = M.diag_snapshot()
    check("snapshot: lp/вердикт/токен на месте",
          {"lp", "verdict", "token_ok", "token_checked_age_sec"} <= set(snap))
    check("snapshot: lp.deaf считается", snap["lp"]["deaf"] is False)

    # супервизор обязан перезапустить упавший long poll
    state()
    calls = []

    async def flaky_loop(vk_, mod_, stop_):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("long poll умер")
        stop_.set()

    real_loop = M.longpoll_loop
    M.longpoll_loop = flaky_loop
    try:
        run(M.supervise(object(), object(), asyncio.Event()))
    finally:
        M.longpoll_loop = real_loop
    check("супервизор: цикл перезапущен после падения", len(calls) == 2)
    check("супервизор: падение учтено в статистике", M.STATE["lp_crashes"] >= 1)
    check("супервизор: причина в last_error", "long poll упал" in M.STATE["last_error"])
    state()

    print()
    print(f"Пройдено: {PASS}, провалено: {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
