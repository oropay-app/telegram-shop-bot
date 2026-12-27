# Bot de loja para Telegram com pagamentos em cripto e Stars

Uma loja pronta para o seu próprio bot do Telegram. Você adiciona produtos no chat, recebe em Telegram Stars ou cripto e o bot entrega os itens digitais sozinho. Python, um único arquivo SQLite, sem site nem domínio.

[English](README.md) · [Español](README.es.md)

![Compra de uma caneca e de um curso no bot, e o mesmo chat visto pelo vendedor](docs/shop.pt.webp)

*As imagens foram desenhadas a partir das mensagens reais do bot.*

## O que ele faz

**Para os compradores**
- catálogo com categorias, fotos e estoque
- pagamento em Telegram Stars, ou em USDT, USDC, BTC, ETH, TON, TRX, BNB, SOL e LTC de qualquer carteira ou corretora
- chaves, links e arquivos chegam logo após o pagamento e ficam em “Meus pedidos”
- 10 idiomas, conforme o Telegram do comprador

**Para você**
- tudo é gerenciado dentro do Telegram: produtos, preços, estoque, pedidos, vendas e textos
- chaves únicas: cole uma lista ou envie um `.txt`, cada uma é vendida só uma vez
- produtos físicos: o bot pede o endereço e você responde com o código de rastreio
- reembolso com um botão
- um link direto para cada produto, para o seu canal ou perfil
- modo de teste: faça uma compra completa sem dinheiro real antes de abrir

## Comece em 5 minutos

Você precisa de Python 3.10+ (ou Docker) e de duas chaves.

1. **Token do bot.** Abra o [@BotFather](https://t.me/BotFather), envie `/newbot` e copie o token.
2. **Chave de pagamento.** Abra a [OroPay no Telegram](https://t.me/OroPayBot?start=src_g_shopbot) ou [cadastre-se por e-mail](https://oropay.app/signup?mode=business&src=g_shopbot). Entre em Loja, crie uma com a opção de API e copie a chave que começa com `cxc_`.
3. **Execute:**

```bash
git clone https://github.com/oropay-app/telegram-shop-bot.git
cd telegram-shop-bot
python -m venv .venv && . .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m shopbot
```

O bot pede as duas chaves, salva em `.env` e mostra um link. Abra o link no Telegram e a loja é sua. Adicione um produto, compre no modo de teste e toque em **🚀 Abrir a loja**.

Com Docker: copie `.env.example` para `.env`, preencha as duas chaves, rode `docker compose up -d` e procure o link em `docker compose logs`.

## Stars ou cripto?

O Telegram permite vender itens digitais dentro de um bot (arquivos, chaves, cursos, assinaturas) [somente em troca de Telegram Stars](https://telegram.org/tos/bot-developers#6-2-digital-goods-and-services). Produtos físicos e serviços podem ser pagos com cripto. O bot segue essa regra: você escolhe o que vende e ele oferece a forma de pagamento certa.

| | Itens digitais | Produtos e serviços |
|---|---|---|
| O comprador paga | Telegram Stars | cripto de qualquer carteira ou do saldo na OroPay |
| Você recebe | USDT, 21 dias após o pagamento (o Telegram retém as Stars por esse tempo) | a moeda que o comprador usou |
| Limite | até 10.000 Stars por pedido, cerca de US$ 130 | Bitcoin a partir de US$ 70, as outras moedas têm mínimos pequenos |

Saiba mais: [Telegram Stars ou cripto para um bot?](https://oropay.app/guides/pt/telegram-stars-vs-crypto?src=g_shopbot)

## Perguntas

**Quanto custa?** O bot é gratuito, com licença MIT. A OroPay cobra 0% nos primeiros 30 dias e depois 0,75% de cada fatura paga. Sem mensalidade.

**Quem guarda o dinheiro?** A OroPay custodia os fundos: os pagamentos ficam no seu saldo da OroPay até você sacar ou trocar.

**Os compradores precisam de uma conta na OroPay?** Não.

**E se o Telegram retirar as Stars?** Se isso acontecer dentro dos 21 dias, você não recebe por esse pedido. Por isso, compras digitais de contas do Telegram recém-criadas esperam a sua aprovação. Desative com `HOLD_RISKY_STARS=0`.

**Como funcionam os reembolsos?** Primeiro ative-os na OroPay: Loja → sua loja → Saques (o PIN será pedido). Depois toque em **↩️ Devolver o dinheiro** no pedido. As Stars voltam como Stars e a cripto vai para o saldo do comprador na OroPay. Se ele pagou de uma carteira externa, envie o dinheiro você mesmo e marque o pedido como reembolsado.

**Onde ficam meus dados?** Em `shop.db`, ao lado do bot. O arquivo tem nomes e endereços de compradores: não o compartilhe e faça backup.

Todas as configurações e as notas para desenvolvedores estão no [README em inglês](README.md#settings).

## Licença

MIT. Feito pela [OroPay](https://oropay.app/business/pt?src=g_shopbot). Dúvidas: support@oropay.app ou [abra uma issue](https://github.com/oropay-app/telegram-shop-bot/issues).
