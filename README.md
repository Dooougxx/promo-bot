# promo-bot

Publica ofertas com link de afiliado num canal do Telegram, a cada 30 minutos, das 8h às 22h30 (horário de Brasília). Roda grátis no GitHub Actions, sem servidor.

## Como ele decide o que postar

1. **Fila manual** (`data/fila.json`): links do Mercado Livre ou da Shopee escolhidos a dedo. Têm prioridade.
2. **Shopee automática**: pela Open API oficial de afiliados, busca ofertas das palavras-chave do `config.yaml` (começa por uma diferente a cada 30 min e, se a página 1 já foi toda postada, olha as páginas 2 e 3), descarta as que não passam nos filtros (desconto, nota, vendas, preço, palavras bloqueadas), escolhe a de maior desconto, gera o link curto de afiliado e posta com foto.
3. Tudo que foi postado vai para `data/postados.json`, para não repetir.

## Segredos (Settings > Secrets and variables > Actions)

| Nome | O que é |
|---|---|
| `TELEGRAM_TOKEN` | token do bot, dado pelo @BotFather |
| `TELEGRAM_CANAL` | @ do canal (ex.: `@meucanal`). O bot precisa ser admin com permissão de publicar |
| `SHOPEE_APP_ID` | App ID da Open API (painel de afiliados > Open API) |
| `SHOPEE_SECRET` | Secret da Open API |

## Rodar na mão

Aba **Actions** > **Postar ofertas** > **Run workflow** e escolha:

- `teste`: confere o token, o acesso ao canal e as chaves da Shopee. Não publica nada.
- `simular`: mostra no log o post que seria publicado.
- `postar`: publica agora, mesmo fora do horário.

## Post manual (ex.: Mercado Livre)

Adicione um item em `data/fila.json`:

```json
{
  "id": "ml-airfryer-01",
  "loja": "mercadolivre",
  "titulo": "Air Fryer 4L",
  "preco": 249.90,
  "preco_antigo": 399.90,
  "link": "https://mercadolivre.com/sec/SEU-LINK",
  "imagem": "https://http2.mlstatic.com/....jpg",
  "cupom": "NATAL10",
  "obs": "Frete grátis",
  "publicar_a_partir": "2026-12-24T09:00",
  "valido_ate": "2026-12-26T23:59"
}
```

Só `id`, `titulo` e `link` são obrigatórios. Sem `imagem`, o Telegram mostra a prévia do link.

## Ajustes

Nicho, filtros, horário e textos ficam em `config.yaml`. A frequência fica no `cron` de `.github/workflows/postar.yml`.

## Desenvolvimento

```bash
pip install -r requirements.txt pytest
pytest
```
