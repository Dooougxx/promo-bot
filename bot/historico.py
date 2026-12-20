"""Guarda o que já foi postado (data/postados.json) para não repetir."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path


class Historico:
    def __init__(self, caminho: Path):
        self.caminho = caminho
        self.itens: dict[str, str] = {}
        if caminho.exists():
            dados = json.loads(caminho.read_text(encoding="utf-8") or "{}")
            self.itens = dict(dados.get("postados", {}))

    def ja_postado(self, item_id: str, dias: float | None = None, agora: datetime | None = None) -> bool:
        quando = self.itens.get(item_id)
        if quando is None:
            return False
        if dias is None or agora is None:
            return True
        return agora - datetime.fromisoformat(quando) < timedelta(days=dias)

    def registrar(self, item_id: str, agora: datetime) -> None:
        self.itens[item_id] = agora.isoformat(timespec="seconds")

    def podar(self, agora: datetime, dias: int = 90) -> None:
        limite = agora - timedelta(days=dias)
        self.itens = {
            k: v for k, v in self.itens.items()
            if k.startswith("fila:") or datetime.fromisoformat(v) >= limite
        }

    def salvar(self) -> None:
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        dados = {"postados": dict(sorted(self.itens.items(), key=lambda kv: kv[1]))}
        self.caminho.write_text(json.dumps(dados, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
