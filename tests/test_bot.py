import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from bot.config import Segredos
from bot.formatador import LIMITE_LEGENDA, legenda_manual, legenda_shopee, moeda
from bot.historico import Historico
from bot.main import executar
from bot.regras import dentro_da_janela, escolher_oferta, proximo_da_fila, rodizio
from bot.shopee import Oferta, ShopeeClient, ShopeeErro, assinar
from bot.telegram import Telegram, TelegramErro

SP = ZoneInfo("America/Sao_Paulo")
AGORA = datetime(2026, 12, 20, 10, 0, tzinfo=SP)


class Resposta:
    def __init__(self, corpo, status=200):
        self._corpo, self.status_code = corpo, status
        self.text = json.dumps(corpo)

    def json(self):
        return self._corpo


class SessaoFalsa:
    def __init__(self, respostas):
        self.respostas = list(respostas)
        self.chamadas = []

    def post(self, url, data=None, headers=None, timeout=None, files=None):
        self.chamadas.append({"url": url, "data": data, "headers": headers,
                              "files": {k: v[0] for k, v in (files or {}).items()}})
        r = self.respostas.pop(0)
        return r(url, data) if callable(r) else r


def no_shopee(item_id=1, **extra):
    base = {
        "itemId": item_id, "productName": f"Fone Bluetooth {item_id}", "price": "99.90",
        "priceMin": "99.90", "priceMax": "99.90", "priceDiscountRate": 30,
        "imageUrl": f"https://cf.shopee.com.br/file/{item_id}", "offerLink": f"https://s.shopee.com.br/o{item_id}",
        "productLink": f"https://shopee.com.br/product/1/{item_id}", "commissionRate": "0.08",
        "sales": 500, "ratingStar": "4.8", "shopName": "Loja X",
    }
    base.update(extra)
    return base


CFG = {
    "fuso": "America/Sao_Paulo",
    "janela": {"inicio": "08:00", "fim": "23:00"},
    "posts_por_execucao": 1,
    "fila": {"ativo": True},
    "shopee": {
        "ativo": True, "sub_id": "telegram", "ordenar_por": "vendas",
        "palavras_chave": ["fone"],
        "filtros": {"desconto_minimo": 20, "nota_minima": 4.5, "vendas_minimas": 100, "preco_maximo": 500},
        "bloquear_palavras": ["réplica"], "nao_repetir_por_dias": 15,
    },
    "textos": {"hashtags": "#publi", "botao": "🛒 Ver oferta"},
}


# ---------------- Shopee ----------------
def test_assinatura_segue_formula_documentada():
    esperado = hashlib.sha256(b"123" b"1700000000" b'{"query":"x"}' b"seg").hexdigest()
    assert assinar("123", 1700000000, '{"query":"x"}', "seg") == esperado


def test_cabecalho_assina_exatamente_o_corpo_enviado():
    sessao = SessaoFalsa([Resposta({"data": {"productOfferV2": {"nodes": [no_shopee()]}}})])
    cliente = ShopeeClient("123", "seg", session=sessao, relogio=lambda: 1700000000)
    ofertas = cliente.buscar_ofertas("fone")
    chamada = sessao.chamadas[0]
    corpo = chamada["data"].decode("utf-8")
    assert chamada["headers"]["Authorization"] == (
        f"SHA256 Credential=123, Timestamp=1700000000, Signature={assinar('123', 1700000000, corpo, 'seg')}"
    )
    assert json.loads(corpo)["variables"] == {"keyword": "fone", "sortType": 2, "page": 1, "limit": 50}
    o = ofertas[0]
    assert (o.id, o.preco_min, o.desconto, o.comissao, o.vendas, o.nota) == ("shopee:1", 99.9, 30, 0.08, 500, 4.8)


def test_palavra_com_acento_vai_em_ascii_e_assinatura_bate():
    sessao = SessaoFalsa([Resposta({"data": {"productOfferV2": {"nodes": []}}})])
    ShopeeClient("1", "s", session=sessao, relogio=lambda: 1).buscar_ofertas("teclado mecânico")
    corpo = sessao.chamadas[0]["data"]
    corpo.decode("ascii")  # não levanta erro
    assert "mecânico" in json.loads(corpo)["variables"]["keyword"]


def test_desconto_em_fracao_e_comissao_em_porcentagem_sao_normalizados():
    o = Oferta.do_no(no_shopee(priceDiscountRate="0.35", commissionRate="12"))
    assert o.desconto == pytest.approx(35) and o.comissao == pytest.approx(0.12)


def test_erro_graphql_vira_shopee_erro_com_codigo():
    sessao = SessaoFalsa([Resposta({"errors": [{"message": "Invalid Signature", "extensions": {"code": 10020}}]})])
    with pytest.raises(ShopeeErro, match="10020"):
        ShopeeClient("1", "s", session=sessao).buscar_ofertas("x")


def test_link_curto():
    sessao = SessaoFalsa([Resposta({"data": {"generateShortLink": {"shortLink": "https://s.shopee.com.br/abc"}}})])
    assert ShopeeClient("1", "s", session=sessao).link_curto("https://shopee.com.br/p", ["telegram"]) \
        == "https://s.shopee.com.br/abc"
    assert json.loads(sessao.chamadas[0]["data"])["variables"]["subIds"] == ["telegram"]


# ---------------- regras ----------------
def test_janela_de_horario():
    assert dentro_da_janela(AGORA.replace(hour=8), "08:00", "23:00")
    assert dentro_da_janela(AGORA.replace(hour=22, minute=40), "08:00", "23:00")
    assert not dentro_da_janela(AGORA.replace(hour=23, minute=5), "08:00", "23:00")
    assert not dentro_da_janela(AGORA.replace(hour=7, minute=59), "08:00", "23:00")
    assert dentro_da_janela(AGORA.replace(hour=1), "22:00", "02:00")


def test_rodizio_muda_a_cada_30_min():
    palavras = ["a", "b", "c"]
    r1, r2 = rodizio(palavras, AGORA), rodizio(palavras, AGORA + timedelta(minutes=30))
    assert sorted(r1) == palavras and r1[0] != r2[0]


def test_escolhe_maior_desconto_entre_as_que_passam(tmp_path):
    hist = Historico(tmp_path / "h.json")
    ofertas = [Oferta.do_no(n) for n in [
        no_shopee(1, priceDiscountRate=25),
        no_shopee(2, priceDiscountRate=60, ratingStar="4.0"),         # nota baixa
        no_shopee(3, priceDiscountRate=50, sales=10),                 # poucas vendas
        no_shopee(4, priceDiscountRate=55, productName="Réplica X"),  # bloqueada
        no_shopee(5, priceDiscountRate=45, price="900", priceMin="900"),  # cara
        no_shopee(6, priceDiscountRate=40),
    ]]
    assert escolher_oferta(ofertas, CFG["shopee"], hist, AGORA).item_id == "6"
    hist.registrar("shopee:6", AGORA - timedelta(days=3))
    assert escolher_oferta(ofertas, CFG["shopee"], hist, AGORA).item_id == "1"
    hist.registrar("shopee:6", AGORA - timedelta(days=20))  # já passou do prazo de não repetir
    assert escolher_oferta(ofertas, CFG["shopee"], hist, AGORA).item_id == "6"


def test_fila_respeita_historico_datas_e_validade(tmp_path):
    hist = Historico(tmp_path / "h.json")
    itens = [
        {"id": "a", "titulo": "A", "link": "https://x/a"},
        {"id": "b", "titulo": "B", "link": "https://x/b", "publicar_a_partir": "2026-12-24T09:00"},
        {"id": "c", "titulo": "C", "link": "https://x/c", "valido_ate": "2026-12-19T23:59"},
        {"id": "d", "titulo": "D", "link": "https://x/d"},
    ]
    assert proximo_da_fila(itens, hist, AGORA)["id"] == "a"
    hist.registrar("fila:a", AGORA)
    assert proximo_da_fila(itens, hist, AGORA)["id"] == "d"
    hist.registrar("fila:d", AGORA)
    assert proximo_da_fila(itens, hist, AGORA) is None
    assert proximo_da_fila(itens, hist, datetime(2026, 12, 24, 9, 0, tzinfo=SP))["id"] == "b"


def test_historico_salva_e_poda(tmp_path):
    caminho = tmp_path / "d" / "postados.json"
    h = Historico(caminho)
    h.registrar("shopee:velho", AGORA - timedelta(days=200))
    h.registrar("fila:velho", AGORA - timedelta(days=200))
    h.registrar("shopee:novo", AGORA)
    h.podar(AGORA)
    h.salvar()
    assert set(Historico(caminho).itens) == {"fila:velho", "shopee:novo"}


# ---------------- textos ----------------
def test_moeda_brasileira():
    assert moeda(1299.9) == "R$ 1.299,90" and moeda(9.5) == "R$ 9,50"


def test_legenda_shopee_escapa_html_e_mostra_dados():
    o = Oferta.do_no(no_shopee(productName="Fone <Pro> & Cia", sales=2500, priceMax="129.90"))
    texto = legenda_shopee(o, "https://s.shopee.com.br/x?a=1&b=2", "#publi")
    assert "Fone &lt;Pro&gt; &amp; Cia" in texto
    assert "a partir de <b>R$ 99,90</b>" in texto and "30% OFF" in texto
    assert "⭐ 4,8" in texto and "+2 mil vendidos" in texto
    assert "x?a=1&amp;b=2" in texto and texto.endswith("#publi #shopee")


def test_legenda_respeita_limite_do_telegram():
    o = Oferta.do_no(no_shopee(productName="Produto " * 300, shopName="Loja " * 150))
    assert len(legenda_shopee(o, "https://s.shopee.com.br/x", "#publi")) <= LIMITE_LEGENDA


def test_legenda_manual_mercado_livre():
    item = {"id": "1", "loja": "mercadolivre", "titulo": "Air Fryer 4L", "preco": 249.9,
            "preco_antigo": 399.9, "cupom": "NATAL10", "obs": "Frete grátis", "link": "https://mercadolivre.com/sec/x"}
    texto = legenda_manual(item, "#publi")
    assert "<s>R$ 399,90</s> ➜ <b>R$ 249,90</b>" in texto and "37% OFF" in texto
    assert "<code>NATAL10</code>" in texto and "✅ Frete grátis" in texto
    assert texto.endswith("#publi #mercadolivre")


# ---------------- Telegram ----------------
def test_telegram_envia_foto_com_botao():
    sessao = SessaoFalsa([Resposta({"ok": True, "result": {"message_id": 1}})])
    Telegram("TOKEN", "@canal", session=sessao).publicar("oi", "https://img", "https://link", "🛒 Ver oferta")
    chamada = sessao.chamadas[0]
    assert chamada["url"].endswith("/sendPhoto")
    assert chamada["data"]["caption"] == "oi" and chamada["data"]["parse_mode"] == "HTML"
    assert json.loads(chamada["data"]["reply_markup"])["inline_keyboard"][0][0]["url"] == "https://link"


def test_telegram_cai_para_texto_se_foto_falhar():
    sessao = SessaoFalsa([
        Resposta({"ok": False, "description": "Bad Request: wrong file identifier/HTTP URL specified"}),
        Resposta({"ok": True, "result": {"message_id": 2}}),
    ])
    Telegram("TOKEN", "@canal", session=sessao).publicar("oi", "https://img-quebrada")
    assert sessao.chamadas[1]["url"].endswith("/sendMessage")


@pytest.mark.parametrize("valor, esperado", [
    ("@meucanal", "@meucanal"), ("meucanal", "@meucanal"), (" https://t.me/meucanal/ ", "@meucanal"),
    ("t.me/meucanal", "@meucanal"), ("-1001234567890", "-1001234567890"),
])
def test_normaliza_canal(valor, esperado):
    from bot.telegram import normalizar_canal
    assert normalizar_canal(valor) == esperado


def test_chats_vistos_lista_canais_das_atualizacoes():
    sessao = SessaoFalsa([Resposta({"ok": True, "result": [
        {"my_chat_member": {"chat": {"id": -1001, "type": "channel", "title": "Ofertas"}}},
        {"message": {"chat": {"id": 5, "type": "private"}}},
    ]})])
    assert [c["id"] for c in Telegram("T", "@x", session=sessao).chats_vistos()] == [-1001]


def test_erro_do_telegram_nao_vaza_token():
    sessao = SessaoFalsa([Resposta({"ok": False, "description": "Unauthorized"}, status=401)])
    with pytest.raises(TelegramErro) as e:
        Telegram("SEGREDO123", "@canal", session=sessao).eu()
    assert "SEGREDO123" not in str(e.value)


# ---------------- ponta a ponta ----------------
def _raiz(tmp_path, fila=None):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "fila.json").write_text(json.dumps({"itens": fila or []}), encoding="utf-8")
    return tmp_path


class TelegramFalso:
    def __init__(self):
        self.posts = []
        self.fixadas = []

    def publicar(self, texto, imagem=None, link=None, texto_botao=None):
        self.posts.append({"texto": texto, "imagem": imagem, "link": link})
        return {"message_id": len(self.posts)}

    def fixar(self, message_id):
        self.fixadas.append(message_id)


def test_boas_vindas_sai_primeiro_e_e_fixada(tmp_path):
    raiz = _raiz(tmp_path, [
        {"id": "boas-vindas", "texto": "👋 <b>Bem-vindo!</b>", "fixar": True},
        {"id": "ml1", "titulo": "Tablet", "preco": 999, "link": "https://meli.la/x"},
    ])
    tg = TelegramFalso()
    cfg = {**CFG, "shopee": {"ativo": False}}
    for _ in range(2):
        executar("postar", cfg, Segredos("t", "@c"), AGORA, raiz, telegram=tg)
    assert tg.posts[0] == {"texto": "👋 <b>Bem-vindo!</b>", "imagem": None, "link": None}
    assert tg.fixadas == [1] and "Tablet" in tg.posts[1]["texto"]


def _shopee_falso(nos):
    def responder(url, data):
        corpo = json.loads(data)
        if "generateShortLink" in corpo["query"]:
            return Resposta({"data": {"generateShortLink": {"shortLink": "https://s.shopee.com.br/curto"}}})
        return Resposta({"data": {"productOfferV2": {"nodes": nos}}})
    return ShopeeClient("1", "s", session=SessaoFalsa([responder] * 20))


def test_postar_prioriza_fila_e_depois_shopee_sem_repetir(tmp_path):
    raiz = _raiz(tmp_path, [{"id": "ml1", "loja": "mercadolivre", "titulo": "Air Fryer", "preco": 249.9,
                             "link": "https://mercadolivre.com/sec/x"}])
    tg = TelegramFalso()
    sh = _shopee_falso([no_shopee(1), no_shopee(2, priceDiscountRate=50)])
    seg = Segredos("t", "@c", "1", "s")
    for _ in range(4):
        assert executar("postar", CFG, seg, AGORA, raiz, telegram=tg, shopee=sh) == 0
    assert [p["link"] for p in tg.posts] == ["https://mercadolivre.com/sec/x"] + ["https://s.shopee.com.br/curto"] * 2
    assert "Fone Bluetooth 2" in tg.posts[1]["texto"]  # maior desconto primeiro
    salvos = Historico(raiz / "data" / "postados.json").itens
    assert set(salvos) == {"fila:ml1", "shopee:2", "shopee:1"}


def _shopee_paginado(paginas: dict):
    """paginas: {(palavra, pagina): [nós]}; registra as buscas feitas."""
    buscas = []

    def responder(url, data):
        corpo = json.loads(data)
        if "generateShortLink" in corpo["query"]:
            return Resposta({"data": {"generateShortLink": {"shortLink": "https://s.shopee.com.br/curto"}}})
        v = corpo["variables"]
        buscas.append((v["keyword"], v["page"]))
        return Resposta({"data": {"productOfferV2": {"nodes": paginas.get((v["keyword"], v["page"]), [])}}})
    return ShopeeClient("1", "s", session=SessaoFalsa([responder] * 50)), buscas


def test_quando_pagina_1_ja_foi_postada_busca_pagina_2(tmp_path):
    raiz = _raiz(tmp_path)
    cfg = {**CFG, "shopee": {**CFG["shopee"], "palavras_chave": ["fone", "panela"]}}
    sh, buscas = _shopee_paginado({
        ("fone", 1): [no_shopee(1)], ("panela", 1): [no_shopee(2)], ("fone", 2): [no_shopee(3)],
    })
    hist = Historico(raiz / "data" / "postados.json")
    hist.registrar("shopee:1", AGORA)
    hist.registrar("shopee:2", AGORA)
    hist.salvar()
    tg = TelegramFalso()
    assert executar("postar", cfg, Segredos("t", "@c", "1", "s"), AGORA, raiz, telegram=tg, shopee=sh) == 0
    assert "Fone Bluetooth 3" in tg.posts[0]["texto"]
    assert set(buscas) == {("fone", 1), ("panela", 1), ("fone", 2)}


def test_limite_de_buscas_por_execucao(tmp_path):
    raiz = _raiz(tmp_path)
    palavras = [f"p{i}" for i in range(10)]
    cfg = {**CFG, "shopee": {**CFG["shopee"], "palavras_chave": palavras, "max_buscas_por_execucao": 4}}
    sh, buscas = _shopee_paginado({(p, 1): [no_shopee(1, sales=1)] for p in palavras})  # nada passa no filtro
    tg = TelegramFalso()
    assert executar("postar", cfg, Segredos("t", "@c", "1", "s"), AGORA, raiz, telegram=tg, shopee=sh) == 0
    assert len(buscas) == 4 and tg.posts == []


def test_fora_do_horario_nao_posta_mas_forcar_posta(tmp_path):
    raiz = _raiz(tmp_path, [{"id": "a", "titulo": "A", "link": "https://x"}])
    tg = TelegramFalso()
    noite = AGORA.replace(hour=3)
    seg = Segredos("t", "@c")
    cfg = {**CFG, "shopee": {"ativo": False}}
    assert executar("postar", cfg, seg, noite, raiz, telegram=tg) == 0 and tg.posts == []
    assert executar("postar", cfg, seg, noite, raiz, forcar=True, telegram=tg) == 0 and len(tg.posts) == 1


def test_simular_nao_publica_nem_salva(tmp_path, capsys):
    raiz = _raiz(tmp_path, [{"id": "a", "titulo": "Produto A", "link": "https://x"}])
    cfg = {**CFG, "shopee": {"ativo": False}}
    assert executar("simular", cfg, Segredos(), AGORA, raiz) == 0
    assert "Produto A" in capsys.readouterr().out
    assert not (raiz / "data" / "postados.json").exists()


class TelegramOk:
    def __init__(self, chat=None):
        self.chat = chat or {"id": -100, "type": "channel", "title": "Ofertas"}

    def eu(self):
        return {"id": 42, "username": "meubot"}

    def canal_info(self):
        return self.chat


def test_modo_teste_com_shopee_desligada_nao_falha(tmp_path, capsys):
    raiz = _raiz(tmp_path, [{"id": "a", "titulo": "A", "link": "https://x"}])
    cfg = {**CFG, "shopee": {"ativo": False}}
    assert executar("teste", cfg, Segredos("t", "@c"), AGORA, raiz, telegram=TelegramOk()) == 0
    saida = capsys.readouterr().out
    assert 'channel "Ofertas"' in saida and "1 post(s)" in saida and "desligada" in saida


def test_modo_teste_acusa_quando_canal_e_o_proprio_bot(tmp_path, capsys):
    raiz = _raiz(tmp_path)
    cfg = {**CFG, "shopee": {"ativo": False}}
    tg = TelegramOk({"id": 42, "type": "private", "first_name": "Bot"})
    assert executar("teste", cfg, Segredos("t", "@meubot"), AGORA, raiz, telegram=tg) == 1
    assert "próprio bot" in capsys.readouterr().out


def test_erro_da_shopee_falha_a_execucao(tmp_path, capsys):
    raiz = _raiz(tmp_path)
    sh = ShopeeClient("1", "s", session=SessaoFalsa([Resposta({"errors": [{"message": "Invalid Signature"}]})]))
    assert executar("postar", CFG, Segredos("t", "@c", "1", "s"), AGORA, raiz,
                    telegram=TelegramFalso(), shopee=sh) == 1
    assert "Invalid Signature" in capsys.readouterr().out


def test_foto_local_vai_como_upload(tmp_path):
    foto = tmp_path / "x.jpg"
    foto.write_bytes(b"\xff\xd8fake")
    sessao = SessaoFalsa([Resposta({"ok": True, "result": {"message_id": 1}})])
    Telegram("T", "@c", session=sessao).publicar("oi", str(foto), "https://l", "Ver")
    chamada = sessao.chamadas[0]
    assert chamada["url"].endswith("/sendPhoto") and chamada["files"] == {"photo": "x.jpg"}
    assert "photo" not in chamada["data"] and chamada["data"]["caption"] == "oi"


def test_sem_foto_previa_grande_acima_do_texto():
    sessao = SessaoFalsa([Resposta({"ok": True, "result": {"message_id": 1}})])
    Telegram("T", "@c", session=sessao).publicar("oi https://l")
    opcoes = json.loads(sessao.chamadas[0]["data"]["link_preview_options"])
    assert opcoes == {"prefer_large_media": True, "show_above_text": True}


def test_caminho_da_imagem_da_fila_e_relativo_ao_repositorio(tmp_path):
    raiz = _raiz(tmp_path, [{"id": "a", "titulo": "A", "link": "https://x", "imagem": "data/imagens/a.jpg"}])
    tg = TelegramFalso()
    executar("postar", {**CFG, "shopee": {"ativo": False}}, Segredos("t", "@c"), AGORA, raiz, telegram=tg)
    assert tg.posts[0]["imagem"] == str(raiz / "data" / "imagens" / "a.jpg")


def test_fila_vazia_repete_maior_comissao_respeitando_intervalo_e_validade(tmp_path):
    raiz = _raiz(tmp_path, [
        {"id": "a", "titulo": "A", "link": "https://x/a", "comissao": 33},
        {"id": "b", "titulo": "B", "link": "https://x/b", "comissao": 21},
        {"id": "c", "titulo": "C", "link": "https://x/c", "comissao": 50, "valido_ate": "2026-12-20T09:00"},
        {"id": "d", "titulo": "D", "link": "https://x/d", "comissao": 12},
        {"id": "boas", "texto": "oi", "fixar": True},
    ])
    h = Historico(raiz / "data" / "postados.json")
    h.registrar("fila:a", AGORA - timedelta(hours=2))   # recente demais
    h.registrar("fila:b", AGORA - timedelta(hours=8))
    h.registrar("fila:c", AGORA - timedelta(hours=8))   # vencido
    h.registrar("fila:d", AGORA - timedelta(hours=9))
    h.registrar("fila:boas", AGORA - timedelta(days=1))
    h.salvar()
    cfg = {**CFG, "shopee": {"ativo": False}, "repetir": {"ativo": True, "intervalo_horas": 6}}
    tg = TelegramFalso()
    executar("postar", cfg, Segredos("t", "@c"), AGORA, raiz, telegram=tg)
    executar("postar", cfg, Segredos("t", "@c"), AGORA, raiz, telegram=tg)
    assert [p["link"] for p in tg.posts] == ["https://x/b", "https://x/d"] and tg.fixadas == []


def test_repeticao_desligada_nao_posta(tmp_path):
    raiz = _raiz(tmp_path, [{"id": "a", "titulo": "A", "link": "https://x/a", "comissao": 33}])
    h = Historico(raiz / "data" / "postados.json"); h.registrar("fila:a", AGORA - timedelta(days=1)); h.salvar()
    tg = TelegramFalso()
    executar("postar", {**CFG, "shopee": {"ativo": False}}, Segredos("t", "@c"), AGORA, raiz, telegram=tg)
    assert tg.posts == []


def test_repeticao_usa_vencidos_recentes_quando_nao_ha_validos():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from bot.historico import Historico
    from bot.regras import proximo_repeticao
    tz = ZoneInfo("America/Sao_Paulo")
    agora = datetime(2026, 12, 29, 8, 0, tzinfo=tz)
    h = Historico.__new__(Historico)
    h.itens = {"fila:ml-mlb1-20261228": "2026-12-28T10:00:00-03:00",
               "fila:ml-mlb2-20261220": "2026-12-20T10:00:00-03:00"}
    itens = [
        {"id": "ml-mlb1-20261228", "titulo": "A", "link": "x", "comissao": 10, "valido_ate": "2026-12-28T23:59"},
        {"id": "ml-mlb2-20261220", "titulo": "B", "link": "x", "comissao": 30, "valido_ate": "2026-12-20T23:59"},
    ]
    assert proximo_repeticao(itens, h, agora)["id"] == "ml-mlb1-20261228"
