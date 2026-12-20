"""Envio de posts para o canal pela Bot API do Telegram."""
from __future__ import annotations

import json
from pathlib import Path

import requests


class TelegramErro(RuntimeError):
    pass


def normalizar_canal(valor: str) -> str:
    """Aceita '@canal', 'canal', 't.me/canal', 'https://t.me/canal' ou um ID numérico (-100...)."""
    valor = (valor or "").strip()
    for prefixo in ("https://", "http://"):
        if valor.lower().startswith(prefixo):
            valor = valor[len(prefixo):]
    if valor.lower().startswith("t.me/"):
        valor = valor[5:]
    valor = valor.strip("/").split("?")[0]
    if valor.lstrip("-").isdigit() or valor.startswith("@"):
        return valor
    return "@" + valor


class Telegram:
    BASE = "https://api.telegram.org"

    def __init__(self, token: str, canal: str, session: requests.Session | None = None, timeout: float = 20):
        self._token = token
        self.canal = normalizar_canal(canal)
        self.session = session or requests.Session()
        self.timeout = timeout

    def _api(self, metodo: str, dados: dict, arquivos: dict | None = None) -> dict:
        url = f"{self.BASE}/bot{self._token}/{metodo}"
        try:
            if arquivos:
                resposta = self.session.post(url, data=dados, files=arquivos, timeout=self.timeout)
            else:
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

    def chats_vistos(self) -> list[dict]:
        """Canais/grupos que aparecem nas atualizações recentes do bot (ex.: quando foi feito admin)."""
        vistos: dict[int, dict] = {}
        for upd in self._api("getUpdates", {"allowed_updates": json.dumps(
                ["message", "channel_post", "my_chat_member"])}) or []:
            for chave in ("channel_post", "message", "my_chat_member", "edited_channel_post"):
                chat = (upd.get(chave) or {}).get("chat")
                if chat and chat.get("type") in ("channel", "supergroup", "group"):
                    vistos[chat["id"]] = chat
        return list(vistos.values())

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
                if imagem.startswith(("http://", "https://")):
                    return self._api("sendPhoto", {**base, "photo": imagem, "caption": texto})
                with open(imagem, "rb") as foto:  # arquivo do repositório (ex.: recorte de print)
                    return self._api("sendPhoto", {**base, "caption": texto},
                                     {"photo": (Path(imagem).name, foto, "image/jpeg")})
            except (TelegramErro, OSError) as e:
                print(f"aviso: não consegui enviar com foto ({e}); enviando só o texto")
        # sem foto: prévia do link grande e acima do texto
        base["link_preview_options"] = json.dumps({"prefer_large_media": True, "show_above_text": True})
        return self._api("sendMessage", {**base, "text": texto})
