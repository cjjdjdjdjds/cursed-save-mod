"""Проверка токенов VK перед добавлением в пул.

    python check_token.py                    # возьмёт VK_TOKEN / VK_TOKENS из env
    python check_token.py vk1.a.aaa vk1.a.bbb

Показывает: чей токен, какие права выданы (нужно messages), работает ли Long Poll
и не сидит ли приложение в квоте (2222).
"""
import asyncio
import sys

from dotenv import load_dotenv

from config import VK_TOKENS
from vk_api import QUOTA_CODES, VK, VKError

load_dotenv()

PERMS = [
    (1, "notify"),
    (2, "friends"),
    (4, "photos"),
    (8, "audio"),
    (16, "video"),
    (64, "stories"),
    (128, "pages"),
    (1024, "status"),
    (4096, "messages"),
    (8192, "wall"),
    (65536, "offline"),
    (131072, "docs"),
    (262144, "groups"),
    (524288, "notifications"),
    (1048576, "stats"),
    (134217728, "market"),
    (268435456, "phone"),
]


def decode_perms(mask: int) -> list:
    return [name for bit, name in PERMS if mask & bit]


async def check(token: str, index: int) -> tuple[bool, str]:
    vk = VK([token])
    head = f"#{index} {token[:14]}…"
    try:
        who = "?"
        try:
            profile = await vk.call("account.getProfileInfo")
            name = f"{profile.get('first_name', '')} {profile.get('last_name', '')}".strip()
            screen = profile.get("screen_name")
            who = f"{name} (vk.com/{screen})" if screen else (name or "?")
        except VKError as e:
            if e.code in QUOTA_CODES:
                return False, f"{head}: ⏳ квота приложения (2222) — попробуй позже"
            if e.code == 5:
                return False, f"{head}: ❌ токен недействителен (5)"
            who = f"профиль не отдан ({e.code})"

        perms_mask = 0
        try:
            perms_mask = int(await vk.call("account.getAppPermissions") or 0)
        except VKError:
            pass
        names = decode_perms(perms_mask)
        has_messages = bool(perms_mask & 4096)

        lp = "нет"
        try:
            await vk.lp_server()
            lp = "ок"
        except VKError as e:
            if e.code in QUOTA_CODES:
                lp = "квота"
            elif e.code == 7:
                lp = "нет права messages"
            else:
                lp = f"ошибка {e.code}"

        verdict = "✅ подходит" if (has_messages and lp == "ок") else "⚠️ не подходит"
        return has_messages, (
            f"{head}: {who}\n"
            f"   права: {', '.join(names) if names else '—'}\n"
            f"   messages: {'да' if has_messages else 'НЕТ'}, long poll: {lp} → {verdict}"
        )
    finally:
        await vk.close()


async def main():
    tokens = sys.argv[1:] or VK_TOKENS
    if not tokens:
        print("Нет токенов. Передай аргументами или задай VK_TOKEN / VK_TOKENS в .env")
        return 1

    ok = 0
    for i, token in enumerate(tokens, 1):
        try:
            good, text = await check(token.strip(), i)
        except Exception as e:  # noqa: BLE001
            print(f"#{i}: не смог проверить — {e}")
            continue
        print(text)
        ok += 1 if good else 0

    print(f"\nИтого: подходят {ok} из {len(tokens)}. В пул добавь только ✅.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
