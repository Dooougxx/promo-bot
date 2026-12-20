"""Monta o texto (HTML do Telegram) de cada post."""
from __future__ import annotations

import html

from .shopee import Oferta

LIMITE_LEGENDA = 1024  # limite do Telegram para legenda de foto


def moeda(valor: float) -> str:
    texto = f"{valor:,.2f}"
    return "R$ " + texto.replace(",", "§").replace(".", ",").replace("§", ".")


def _decimal(valor: float) -> str:
    return f"{valor:.1f}".replace(".", ",")


def _vendas(n: int) -> str:
    if n >= 1000:
        return f"+{n // 1000} mil"
    return str(n)


def _titulo(texto: str, limite: int) -> str:
    texto = " ".join((texto or "").split())
    if len(texto) > limite:
        texto = texto[: limite - 1].rstrip() + "…"
    return html.escape(texto, quote=False)


def _num(valor) -> float:
    try:
        return float(valor)
    except (TypeError, ValueError):
        return 0.0


def _caber(montar) -> str:
    for limite in (120, 80, 50):
        texto = montar(limite)
        if len(texto) <= LIMITE_LEGENDA:
            return texto
    return texto[:LIMITE_LEGENDA]


def legenda_shopee(oferta: Oferta, link: str, hashtags: str = "") -> str:
    def montar(limite: int) -> str:
        linhas = [f"🔥 <b>{_titulo(oferta.titulo, limite)}</b>", ""]
        if oferta.preco_max > oferta.preco_min > 0:
            preco = f"a partir de <b>{moeda(oferta.preco_min)}</b>"
        else:
            preco = f"<b>{moeda(oferta.preco_min or oferta.preco)}</b>"
        linha_preco = f"💰 {preco}"
        if oferta.desconto >= 1:
            linha_preco += f"  ·  📉 {int(oferta.desconto)}% OFF"  # arredonda para baixo: nunca exagera
        linhas.append(linha_preco)
        extras = []
        if oferta.nota > 0:
            extras.append(f"⭐ {_decimal(oferta.nota)}")
        if oferta.vendas > 0:
            extras.append(f"🛍️ {_vendas(oferta.vendas)} vendidos")
        if extras:
            linhas.append("  ·  ".join(extras))
        if oferta.loja:
            linhas.append(f"🏪 {html.escape(oferta.loja, quote=False)}")
        linhas += ["", f"👉 {html.escape(link)}", "", f"{hashtags} #shopee".strip()]
        return "\n".join(linhas)

    return _caber(montar)


def legenda_manual(item: dict, hashtags: str = "") -> str:
    loja = (item.get("loja") or "").strip().lower().replace(" ", "")
    preco = _num(item.get("preco"))
    antigo = _num(item.get("preco_antigo"))

    def montar(limite: int) -> str:
        linhas = [f"🔥 <b>{_titulo(item.get('titulo', ''), limite)}</b>", ""]
        if preco > 0 and antigo > preco:
            off = int((1 - preco / antigo) * 100)  # arredonda para baixo: nunca exagera o desconto
            linhas.append(f"<s>{moeda(antigo)}</s> ➜ <b>{moeda(preco)}</b>  ·  📉 {off}% OFF")
        elif preco > 0:
            linhas.append(f"💰 <b>{moeda(preco)}</b>")
        extras = []
        if _num(item.get("nota")) > 0:
            extras.append(f"⭐ {_decimal(_num(item['nota']))}")
        if item.get("vendidos"):
            extras.append(f"🛍️ {html.escape(str(item['vendidos']), quote=False)} vendidos")
        if extras:
            linhas.append("  ·  ".join(extras))
        if item.get("loja_nome"):
            linhas.append(f"🏪 {html.escape(str(item['loja_nome']), quote=False)}")
        if item.get("cupom"):
            linhas.append(f"🎟️ Cupom: <code>{html.escape(str(item['cupom']), quote=False)}</code>")
        if item.get("obs"):
            linhas.append(f"✅ {html.escape(str(item['obs']), quote=False)}")
        linhas += ["", f"👉 {html.escape(item['link'])}", ""]
        rodape = f"{hashtags} #{loja}" if loja else hashtags
        linhas.append(rodape.strip())
        return "\n".join(linhas).rstrip()

    return _caber(montar)
