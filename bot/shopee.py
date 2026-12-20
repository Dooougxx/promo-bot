"""Cliente da Open API oficial de afiliados da Shopee Brasil (GraphQL assinado)."""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from typing import Callable

import requests

ENDPOINT = "https://open-api.affiliate.shopee.com.br/graphql"
ORDENACAO = {"relevancia": 1, "vendas": 2, "comissao": 5}

QUERY_OFERTAS = """query Ofertas($keyword: String, $sortType: Int, $page: Int, $limit: Int) {
  productOfferV2(keyword: $keyword, sortType: $sortType, page: $page, limit: $limit) {
    nodes {
      itemId productName price priceMin priceMax priceDiscountRate
      imageUrl offerLink productLink commissionRate sales ratingStar shopName
    }
    pageInfo { page limit hasNextPage }
  }
}"""

MUTATION_LINK = """mutation Link($originUrl: String!, $subIds: [String]) {
  generateShortLink(input: {originUrl: $originUrl, subIds: $subIds}) { shortLink }
}"""


class ShopeeErro(RuntimeError):
    pass


def assinar(app_id: str, timestamp: int, payload: str, secret: str) -> str:
    """Assinatura documentada: SHA256(AppId + Timestamp + Payload + Secret), em hexadecimal."""
    return hashlib.sha256(f"{app_id}{timestamp}{payload}{secret}".encode("utf-8")).hexdigest()


def _num(valor, padrao: float = 0.0) -> float:
    try:
        return float(valor)
    except (TypeError, ValueError):
        return padrao


@dataclass
class Oferta:
    item_id: str
    titulo: str
    preco: float
    preco_min: float
    preco_max: float
    desconto: float  # em %
    imagem: str | None
    link_oferta: str | None
    link_produto: str | None
    comissao: float  # fração (0.08 = 8%)
    vendas: int
    nota: float
    loja: str | None

    @property
    def id(self) -> str:
        return f"shopee:{self.item_id}"

    @classmethod
    def do_no(cls, no: dict) -> "Oferta":
        preco = _num(no.get("price"))
        preco_min = _num(no.get("priceMin")) or preco
        preco_max = _num(no.get("priceMax")) or preco
        desconto = _num(no.get("priceDiscountRate"))
        if 0 < desconto < 1:  # veio como fração
            desconto *= 100
        comissao = _num(no.get("commissionRate"))
        if comissao > 1:  # veio em %
            comissao /= 100
        return cls(
            item_id=str(no.get("itemId")),
            titulo=" ".join((no.get("productName") or "").split()),
            preco=preco or preco_min,
            preco_min=preco_min,
            preco_max=preco_max,
            desconto=desconto,
            imagem=no.get("imageUrl") or None,
            link_oferta=no.get("offerLink") or None,
            link_produto=no.get("productLink") or None,
            comissao=comissao,
            vendas=int(_num(no.get("sales"))),
            nota=_num(no.get("ratingStar")),
            loja=no.get("shopName") or None,
        )


class ShopeeClient:
    def __init__(
        self,
        app_id: str,
        secret: str,
        session: requests.Session | None = None,
        endpoint: str = ENDPOINT,
        timeout: float = 20,
        relogio: Callable[[], float] = time.time,
    ):
        self.app_id = str(app_id)
        self._secret = secret
        self.session = session or requests.Session()
        self.endpoint = endpoint
        self.timeout = timeout
        self.relogio = relogio

    def chamar(self, query: str, variaveis: dict | None = None) -> dict:
        payload = json.dumps({"query": query, "variables": variaveis or {}}, separators=(",", ":"))
        timestamp = int(self.relogio())
        assinatura = assinar(self.app_id, timestamp, payload, self._secret)
        cabecalhos = {
            "Content-Type": "application/json",
            "Authorization": f"SHA256 Credential={self.app_id}, Timestamp={timestamp}, Signature={assinatura}",
        }
        try:
            resposta = self.session.post(
                self.endpoint, data=payload.encode("utf-8"), headers=cabecalhos, timeout=self.timeout
            )
        except requests.RequestException as e:
            raise ShopeeErro(f"falha de rede ao chamar a Shopee ({e.__class__.__name__})") from None
        if resposta.status_code != 200:
            raise ShopeeErro(f"a Shopee respondeu HTTP {resposta.status_code}: {resposta.text[:300]}")
        try:
            dados = resposta.json()
        except ValueError:
            raise ShopeeErro("a Shopee devolveu uma resposta que não é JSON") from None
        if dados.get("errors"):
            erro = dados["errors"][0] or {}
            codigo = (erro.get("extensions") or {}).get("code")
            sufixo = f" (código {codigo})" if codigo else ""
            raise ShopeeErro(f"a Shopee recusou a chamada{sufixo}: {erro.get('message')}")
        return dados.get("data") or {}

    def buscar_ofertas(
        self, palavra: str, ordenar: str = "vendas", pagina: int = 1, limite: int = 50
    ) -> list[Oferta]:
        dados = self.chamar(
            QUERY_OFERTAS,
            {"keyword": palavra, "sortType": ORDENACAO.get(ordenar, 2), "page": pagina, "limit": limite},
        )
        nos = (dados.get("productOfferV2") or {}).get("nodes") or []
        return [Oferta.do_no(no) for no in nos if no and no.get("itemId")]

    def link_curto(self, url: str, sub_ids: list[str] | None = None) -> str:
        dados = self.chamar(MUTATION_LINK, {"originUrl": url, "subIds": list(sub_ids or [])})
        link = (dados.get("generateShortLink") or {}).get("shortLink")
        if not link:
            raise ShopeeErro("a Shopee não devolveu o link curto")
        return link
