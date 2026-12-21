"""Regras de decisão: horário, fila manual, rodízio de palavras e escolha da oferta."""
from __future__ import annotations

import json
from datetime import datetime, time
from pathlib import Path

from .historico import Historico
from .shopee import Oferta


def _hora(texto: str) -> time:
    h, m = str(texto).split(":")
    return time(int(h), int(m))


def dentro_da_janela(agora: datetime, inicio: str = "08:00", fim: str = "23:00") -> bool:
    atual = agora.time().replace(second=0, microsecond=0)
    ini, fi = _hora(inicio), _hora(fim)
    if ini <= fi:
        return ini <= atual < fi
    return atual >= ini or atual < fi  # janela que atravessa a meia-noite


def rodizio(palavras: list[str], agora: datetime) -> list[str]:
    """Começa por uma palavra diferente a cada 30 min e depois tenta as demais."""
    if not palavras:
        return []
    inicio = int(agora.timestamp() // 1800) % len(palavras)
    return palavras[inicio:] + palavras[:inicio]


def carregar_fila(caminho: Path) -> list[dict]:
    if not caminho.exists():
        return []
    dados = json.loads(caminho.read_text(encoding="utf-8") or "{}")
    itens = dados.get("itens", []) if isinstance(dados, dict) else dados
    return [i for i in itens if isinstance(i, dict)]


def id_da_fila(item: dict) -> str:
    return f"fila:{item['id']}"


def _data(texto: str, fuso) -> datetime:
    d = datetime.fromisoformat(texto)
    return d if d.tzinfo else d.replace(tzinfo=fuso)


def proximo_da_fila(itens: list[dict], historico: Historico, agora: datetime) -> dict | None:
    for item in itens:
        e_texto = bool(item.get("texto"))  # post livre (ex.: boas-vindas), sem produto
        if not item.get("id") or (not e_texto and not (item.get("link") and item.get("titulo"))):
            continue
        if historico.ja_postado(id_da_fila(item)):
            continue
        if item.get("publicar_a_partir") and _data(item["publicar_a_partir"], agora.tzinfo) > agora:
            continue
        if item.get("valido_ate") and _data(item["valido_ate"], agora.tzinfo) < agora:
            continue
        return item
    return None


def escolher_oferta(ofertas: list[Oferta], cfg_shopee: dict, historico: Historico,
                    agora: datetime) -> Oferta | None:
    filtros = cfg_shopee.get("filtros") or {}
    desconto_min = float(filtros.get("desconto_minimo") or 0)
    nota_min = float(filtros.get("nota_minima") or 0)
    vendas_min = int(filtros.get("vendas_minimas") or 0)
    preco_max = filtros.get("preco_maximo")
    bloqueadas = [p.lower() for p in (cfg_shopee.get("bloquear_palavras") or [])]
    dias = cfg_shopee.get("nao_repetir_por_dias", 15)

    def serve(o: Oferta) -> bool:
        titulo = o.titulo.lower()
        return (
            bool(o.titulo and o.imagem and (o.link_oferta or o.link_produto))
            and o.desconto >= desconto_min
            and o.nota >= nota_min
            and o.vendas >= vendas_min
            and (preco_max is None or 0 < o.preco_min <= float(preco_max))
            and not any(p in titulo for p in bloqueadas)
            and not historico.ja_postado(o.id, dias, agora)
        )

    candidatas = [o for o in ofertas if serve(o)]
    return max(candidatas, key=lambda o: (o.desconto, o.vendas, o.nota), default=None)


def proximo_repeticao(itens: list[dict], historico: Historico, agora: datetime,
                      intervalo_horas: float = 6) -> dict | None:
    """Fila vazia: repete um produto já publicado, o de maior comissão, que ainda esteja válido
    e não tenha saído nas últimas `intervalo_horas`."""
    candidatos = []
    for item in itens:
        if item.get("texto") or not (item.get("id") and item.get("link") and item.get("titulo")):
            continue
        ultimo = historico.itens.get(id_da_fila(item))
        if ultimo is None:
            continue  # nunca publicado: não é repetição
        if item.get("valido_ate") and _data(item["valido_ate"], agora.tzinfo) < agora:
            continue
        if historico.ja_postado(id_da_fila(item), intervalo_horas / 24, agora):
            continue
        candidatos.append((float(item.get("comissao") or 0), -datetime.fromisoformat(ultimo).timestamp(), item))
    if not candidatos:
        return None
    return max(candidatos, key=lambda c: (c[0], c[1]))[2]
