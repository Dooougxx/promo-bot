"""Regras de decisão: horário, fila manual, rodízio de palavras e escolha da oferta."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, time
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


def _produto(item: dict) -> str:
    """Chave do produto sem o sufixo da lista (ml-mlb123-20261227g -> ml-mlb123)."""
    partes = str(item.get("id", "")).split("-")
    return "-".join(partes[:2]) if len(partes) >= 3 and partes[0] == "ml" else str(item.get("id"))


def proximo_repeticao(itens: list[dict], historico: Historico, agora: datetime,
                      intervalo_horas: float = 6, dias_vencidos: float = 3) -> dict | None:
    """Fila vazia: repete um produto já publicado, o de maior comissão, que não tenha saído
    nas últimas `intervalo_horas`. Usa primeiro os itens ainda válidos; se não houver nenhum,
    aceita itens que venceram há até `dias_vencidos` dias, para o canal nunca ficar parado."""
    ultimo_por_produto: dict[str, datetime] = {}
    for item in itens:
        ultimo = historico.itens.get(id_da_fila(item))
        if ultimo:
            quando = datetime.fromisoformat(ultimo)
            chave = _produto(item)
            if chave not in ultimo_por_produto or quando > ultimo_por_produto[chave]:
                ultimo_por_produto[chave] = quando

    def escolher(limite_validade: datetime) -> dict | None:
        candidatos = {}
        for item in itens:
            if item.get("texto") or not (item.get("id") and item.get("link") and item.get("titulo")):
                continue
            chave = _produto(item)
            ultimo = ultimo_por_produto.get(chave)
            if ultimo is None:
                continue  # nunca publicado: não é repetição
            if item.get("valido_ate") and _data(item["valido_ate"], agora.tzinfo) < limite_validade:
                continue
            if (agora - ultimo).total_seconds() < intervalo_horas * 3600:
                continue
            nota = (float(item.get("comissao") or 0), -ultimo.timestamp())
            if chave not in candidatos or nota > candidatos[chave][0]:
                candidatos[chave] = (nota, item)
        if not candidatos:
            return None
        return max(candidatos.values(), key=lambda c: c[0])[1]

    return escolher(agora) or escolher(agora - timedelta(days=dias_vencidos))
