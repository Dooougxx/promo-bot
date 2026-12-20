"""Envio de posts para o canal pela Bot API do Telegram."""
from __future__ import annotations

import json

import requests


class TelegramErro(RuntimeError):
    pass


class Telegram:
    BASE = "https://api.telegram.org"

    def __init__(self, token: str, canal: str, session: requests.Session | None = None, timeout: float = 20):
        self._token = token
        self.canal = canal
        self.session = session or requests.Session()
        self.timeout = timeout

    def _api(self, metodo: str, dados: dict) -> dict:
        url = f"{self.BASE}/bot{self._token}/{metodo}"
        try:
            resposta = self.session.post(url, data=dados, timeout=self.timeout)
        except requests.RequestException as e:
            # não repassa a mensagem original: ela contém a URL com o token
            raise TelegramErro(f"falha de rede ao chamar o Telegram ({e.__class__.__name__})") from None
        try:
            corpo = resposta.json()
        except ValueError:
            raise TelegramErro(f"resposta inválida do Telegram (HTTP {resposta.status_code})") from None
        if not corpo.get("ok"):
            raise TelegramErro(f"o Telegram recusou {metodo}: {corpo.get('description')}")
        return corpo.get("result") or {}

    def eu(self) -> dict:
        return self._api("getMe", {})

    def canal_info(self) -> dict:
        return self._api("getChat", {"chat_id": self.canal})

    def fixar(self, message_id: int) -> dict:
        return self._api("pinChatMessage", {"chat_id": self.canal, "message_id": message_id,
                                            "disable_notification": "true"})

    def publicar(self, texto: str, imagem: str | None = None, link: str | None = None,
                 texto_botao: str | None = None) -> dict:
        base = {"chat_id": self.canal, "parse_mode": "HTML"}
        if link and texto_botao:
            base["reply_markup"] = json.dumps(
                {"inline_keyboard": [[{"text": texto_botao, "url": link}]]}, ensure_ascii=False
            )
        if imagem:
            try:
                return self._api("sendPhoto", {**base, "photo": imagem, "caption": texto})
            except TelegramErro as e:
                print(f"aviso: não consegui enviar com foto ({e}); enviando só o texto")
        return self._api("sendMessage", {**base, "text": texto})
