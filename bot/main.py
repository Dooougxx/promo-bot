"""Ponto de entrada. Modos (variável MODO):
  postar  -> publica no canal (padrão; é o que o agendamento usa)
  simular -> mostra no log o que seria postado, sem publicar nem salvar
  teste   -> confere token do Telegram, acesso ao canal e credenciais da Shopee
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import RAIZ, Segredos, carregar_config
from .formatador import legenda_manual, legenda_shopee
from .historico import Historico
from .regras import (carregar_fila, dentro_da_janela, escolher_oferta, id_da_fila, proximo_da_fila,
                     proximo_repeticao, rodizio)
from .shopee import ShopeeClient, ShopeeErro
from .telegram import Telegram, TelegramErro


@dataclass
class Post:
    id: str
    texto: str
    imagem: str | None
    link: str | None
    origem: str
    fixar: bool = False


class Execucao:
    def __init__(self, cfg: dict, segredos: Segredos, agora: datetime, raiz: Path = RAIZ,
                 telegram: Telegram | None = None, shopee: ShopeeClient | None = None):
        self.cfg = cfg
        self.seg = segredos
        self.agora = agora
        self.raiz = raiz
        self.historico = Historico(raiz / "data" / "postados.json")
        # o @ do canal é público: o config.yaml tem prioridade sobre o segredo TELEGRAM_CANAL
        canal = (cfg.get("telegram") or {}).get("canal") or segredos.telegram_canal
        self.telegram = telegram or (
            Telegram(segredos.telegram_token, canal) if segredos.telegram_token and canal else None
        )
        self.shopee = shopee or (
            ShopeeClient(segredos.shopee_app_id, segredos.shopee_secret) if segredos.tem_shopee else None
        )
        self.erros: list[str] = []
        self.ja_buscadas: dict[tuple[str, int], list] = {}
        self.esgotadas: set[str] = set()
        self.buscas = 0

    # ---------- escolha do próximo post ----------
    def _hashtags(self) -> str:
        return (self.cfg.get("textos") or {}).get("hashtags", "")

    def _da_fila(self) -> Post | None:
        if not (self.cfg.get("fila") or {}).get("ativo", True):
            return None
        itens = carregar_fila(self.raiz / "data" / "fila.json")
        item = proximo_da_fila(itens, self.historico, self.agora)
        repeticao = False
        if not item:
            cfg_rep = self.cfg.get("repetir") or {}
            if not cfg_rep.get("ativo"):
                return None
            item = proximo_repeticao(itens, self.historico, self.agora, float(cfg_rep.get("intervalo_horas", 6)))
            if not item:
                return None
            repeticao = True
        imagem = item.get("imagem")
        if imagem and not imagem.startswith(("http://", "https://")):
            imagem = str(self.raiz / imagem)  # caminho dentro do repositório, ex.: data/imagens/x.jpg
        if item.get("texto"):
            return Post(id_da_fila(item), item["texto"], imagem, item.get("link"),
                        "fila (texto)", bool(item.get("fixar")))
        origem = f"{'repetição' if repeticao else 'fila'} ({item.get('loja', 'manual')})"
        return Post(id_da_fila(item), legenda_manual(item, self._hashtags()), imagem,
                    item["link"], origem, bool(item.get("fixar")) and not repeticao)

    def _da_shopee(self) -> Post | None:
        cfg = self.cfg.get("shopee") or {}
        if not cfg.get("ativo", True):
            return None
        if not self.shopee:
            self.erros.append("Shopee ativa no config, mas SHOPEE_APP_ID/SHOPEE_SECRET não estão configurados")
            return None
        palavras = rodizio(cfg.get("palavras_chave") or [], self.agora)
        paginas = int(cfg.get("paginas_por_palavra", 3))
        max_buscas = int(cfg.get("max_buscas_por_execucao", 8))
        # primeiro a página 1 de cada palavra (começando pela palavra da vez), depois a 2, e assim por diante
        for pagina in range(1, paginas + 1):
            for palavra in palavras:
                chave = (palavra, pagina)
                if palavra in self.esgotadas:
                    continue
                if chave not in self.ja_buscadas:
                    if self.buscas >= max_buscas:
                        return None
                    self.buscas += 1
                    try:
                        self.ja_buscadas[chave] = self.shopee.buscar_ofertas(
                            palavra, cfg.get("ordenar_por", "vendas"), pagina=pagina)
                    except ShopeeErro as e:
                        self.erros.append(f"Shopee ({palavra}): {e}")
                        return None  # erro de credencial/rede tende a se repetir; não insiste
                    if not self.ja_buscadas[chave]:
                        self.esgotadas.add(palavra)
                        continue
                oferta = escolher_oferta(self.ja_buscadas[chave], cfg, self.historico, self.agora)
                if not oferta:
                    continue
                link = oferta.link_oferta or oferta.link_produto
                sub_id = cfg.get("sub_id")
                try:
                    link = self.shopee.link_curto(oferta.link_produto or link, [sub_id] if sub_id else [])
                except ShopeeErro as e:
                    print(f"aviso: link curto falhou ({e}); usando o link de oferta")
                if not link:
                    continue
                return Post(oferta.id, legenda_shopee(oferta, link, self._hashtags()), oferta.imagem, link,
                            f"shopee ({palavra}, pág. {pagina})")
        return None

    def proximo(self) -> Post | None:
        return self._da_fila() or self._da_shopee()

    # ---------- modos ----------
    def postar(self, simular: bool = False) -> int:
        if not simular and not self.telegram:
            print("ERRO: TELEGRAM_TOKEN e TELEGRAM_CANAL precisam estar configurados nos segredos.")
            return 1
        quantidade = int(self.cfg.get("posts_por_execucao", 1))
        publicados = 0
        for _ in range(quantidade):
            post = self.proximo()
            if not post:
                break
            if simular:
                print(f"\n===== [SIMULAÇÃO] {post.origem} | {post.id}\nimagem: {post.imagem}\n{post.texto}\n")
            else:
                try:
                    mensagem = self.telegram.publicar(post.texto, post.imagem, post.link,
                                                      (self.cfg.get("textos") or {}).get("botao"))
                except TelegramErro as e:
                    self.erros.append(str(e))
                    break
                print(f"Publicado: {post.origem} | {post.id}")
                if post.fixar and mensagem and mensagem.get("message_id"):
                    try:
                        self.telegram.fixar(mensagem["message_id"])
                        print("Mensagem fixada no topo do canal")
                    except TelegramErro as e:
                        print(f"aviso: não consegui fixar a mensagem ({e}). "
                              "Dê ao bot a permissão de editar mensagens no canal.")
            self.historico.registrar(post.id, self.agora)
            publicados += 1
        if publicados == 0 and not self.erros:
            print("Nada novo para postar agora (fila vazia e nenhuma oferta passou nos filtros).")
        if not simular and publicados:
            self.historico.podar(self.agora)
            self.historico.salvar()
        for erro in self.erros:
            print(f"ERRO: {erro}")
        return 1 if self.erros and publicados == 0 else 0

    def testar(self) -> int:
        ok = True
        if self.telegram:
            try:
                bot = self.telegram.eu()
                canal = self.telegram.canal_info()
                tipo = canal.get("type")
                if tipo in ("channel", "supergroup", "group"):
                    print(f"✅ Telegram: o bot acessa o {tipo} \"{canal.get('title')}\"")
                else:
                    ok = False
                    print(f"❌ Telegram: TELEGRAM_CANAL aponta para um chat do tipo '{tipo}', não para um canal. "
                          f"Use o @ do canal (não o do bot)."
                          + (" Esse @ é o do próprio bot." if canal.get("id") == bot.get("id") else ""))
            except TelegramErro as e:
                ok = False
                print(f"❌ Telegram: {e}")
                try:
                    vistos = self.telegram.chats_vistos()
                except TelegramErro:
                    vistos = []
                if vistos:
                    print("ℹ️ Canais/grupos que o bot já viu (use o @ ou o ID no segredo TELEGRAM_CANAL):")
                    for c in vistos:
                        nome = f"@{c['username']}" if c.get("username") else "(sem @, canal privado)"
                        print(f"   - \"{c.get('title')}\" | {nome} | ID {c['id']}")
                else:
                    print("ℹ️ O bot ainda não viu nenhum canal. Adicione-o como admin do canal e publique "
                          "qualquer mensagem lá; depois rode o teste de novo.")
        else:
            ok = False
            print("❌ Telegram: faltam os segredos TELEGRAM_TOKEN e/ou TELEGRAM_CANAL")
        fila = carregar_fila(self.raiz / "data" / "fila.json")
        pendentes = [i for i in fila if not self.historico.ja_postado(id_da_fila(i))]
        print(f"ℹ️ Fila manual: {len(pendentes)} post(s) aguardando publicação")
        if not (self.cfg.get("shopee") or {}).get("ativo", True):
            print("⏸️ Shopee: desligada no config.yaml (não é erro)")
        elif self.shopee:
            palavras = (self.cfg.get("shopee") or {}).get("palavras_chave") or ["fone"]
            try:
                ofertas = self.shopee.buscar_ofertas(palavras[0], limite=5)
                print(f"✅ Shopee: {len(ofertas)} ofertas para \"{palavras[0]}\"")
                for o in ofertas[:3]:
                    print(f"   - {o.titulo[:60]} | R$ {o.preco_min:.2f} | {o.desconto:.0f}% OFF | "
                          f"nota {o.nota} | {o.vendas} vendas | comissão {o.comissao:.0%}")
                if ofertas and ofertas[0].link_produto:
                    print(f"✅ Shopee link curto: {self.shopee.link_curto(ofertas[0].link_produto, ['teste'])}")
            except ShopeeErro as e:
                ok = False
                print(f"❌ Shopee: {e}")
        else:
            ok = False
            print("❌ Shopee: faltam os segredos SHOPEE_APP_ID e/ou SHOPEE_SECRET")
        return 0 if ok else 1


def executar(modo: str, cfg: dict, segredos: Segredos, agora: datetime | None = None, raiz: Path = RAIZ,
             forcar: bool = False, telegram: Telegram | None = None, shopee: ShopeeClient | None = None) -> int:
    fuso = ZoneInfo(cfg.get("fuso", "America/Sao_Paulo"))
    agora = agora or datetime.now(fuso)
    execucao = Execucao(cfg, segredos, agora, raiz, telegram, shopee)
    if modo == "teste":
        return execucao.testar()
    if modo not in ("postar", "simular"):
        print(f"ERRO: modo desconhecido '{modo}' (use postar, simular ou teste)")
        return 1
    janela = cfg.get("janela") or {}
    if modo == "postar" and not forcar and not dentro_da_janela(
        agora, janela.get("inicio", "08:00"), janela.get("fim", "23:00")
    ):
        print(f"Fora do horário de postagem ({agora:%H:%M}). Nada a fazer.")
        return 0
    return execucao.postar(simular=(modo == "simular"))


def main() -> int:
    modo = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("MODO") or "postar").strip().lower()
    forcar = os.environ.get("FORCAR", "").strip() in ("1", "true", "sim")
    return executar(modo, carregar_config(), Segredos.do_ambiente(), forcar=forcar)


if __name__ == "__main__":
    sys.exit(main())
