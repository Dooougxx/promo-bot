from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parent.parent


def carregar_config(caminho: Path | None = None) -> dict:
    caminho = caminho or RAIZ / "config.yaml"
    with open(caminho, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


@dataclass
class Segredos:
    telegram_token: str | None = None
    telegram_canal: str | None = None
    shopee_app_id: str | None = None
    shopee_secret: str | None = None

    @classmethod
    def do_ambiente(cls) -> "Segredos":
        def ler(nome: str) -> str | None:
            valor = os.environ.get(nome, "").strip()
            return valor or None

        return cls(
            telegram_token=ler("TELEGRAM_TOKEN"),
            telegram_canal=ler("TELEGRAM_CANAL"),
            shopee_app_id=ler("SHOPEE_APP_ID"),
            shopee_secret=ler("SHOPEE_SECRET"),
        )

    @property
    def tem_telegram(self) -> bool:
        return bool(self.telegram_token and self.telegram_canal)

    @property
    def tem_shopee(self) -> bool:
        return bool(self.shopee_app_id and self.shopee_secret)
