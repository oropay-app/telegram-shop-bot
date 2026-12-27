# Bot de tienda para Telegram con pagos en cripto y Stars

Una tienda lista para tu propio bot de Telegram. Añades productos en el chat, cobras con Telegram Stars o cripto y el bot entrega solo los artículos digitales. Python, un único archivo SQLite, sin web ni dominio.

[English](README.md) · [Português](README.pt-BR.md)

![Compra de una taza y un curso en el bot, y el mismo chat visto por el vendedor](docs/shop.es.webp)

*Las imágenes están dibujadas a partir de los mensajes reales del bot.*

## Qué hace

**Para los compradores**
- catálogo con categorías, fotos y existencias
- pago con Telegram Stars, o con USDT, USDC, BTC, ETH, TON, TRX, BNB, SOL y LTC desde cualquier monedero o exchange
- las claves, los enlaces y los archivos llegan justo después del pago y quedan en «Mis pedidos»
- 10 idiomas, según el Telegram del comprador

**Para ti**
- todo se gestiona dentro de Telegram: productos, precios, existencias, pedidos, ventas y textos
- claves únicas: pega una lista o envía un `.txt`, cada una se vende una sola vez
- productos físicos: el bot pide la dirección y tú respondes con el número de seguimiento
- reembolsos con un botón
- un enlace directo a cada producto para tu canal o perfil
- modo de prueba: haz una compra completa sin dinero real antes de abrir

## Empieza en 5 minutos

Necesitas Python 3.10+ (o Docker) y dos claves.

1. **Token del bot.** Abre [@BotFather](https://t.me/BotFather), envía `/newbot` y copia el token.
2. **Clave de pago.** Abre [OroPay en Telegram](https://t.me/OroPayBot?start=src_g_shopbot) o [regístrate con tu correo](https://oropay.app/signup?mode=business&src=g_shopbot). Entra en la tienda, crea una con la opción de API y copia la clave que empieza por `cxc_`.
3. **Ejecútalo:**

```bash
git clone https://github.com/oropay-app/telegram-shop-bot.git
cd telegram-shop-bot
python -m venv .venv && . .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m shopbot
```

El bot pide las dos claves, las guarda en `.env` y muestra un enlace. Ábrelo en Telegram y la tienda es tuya. Añade un producto, cómpralo en modo de prueba y pulsa **🚀 Abrir la tienda**.

Con Docker: copia `.env.example` a `.env`, escribe las dos claves, ejecuta `docker compose up -d` y busca el enlace en `docker compose logs`.

## ¿Stars o cripto?

Telegram permite vender artículos digitales dentro de un bot (archivos, claves, cursos, suscripciones) [solo a cambio de Telegram Stars](https://telegram.org/tos/bot-developers#6-2-digital-goods-and-services). Los productos físicos y los servicios se pueden pagar con cripto. El bot respeta esta regla: tú eliges qué vendes y él ofrece la forma de pago correcta.

| | Artículos digitales | Productos y servicios |
|---|---|---|
| El comprador paga | Telegram Stars | cripto desde cualquier monedero o desde su saldo de OroPay |
| Tú recibes | USDT, 21 días después del pago (Telegram retiene las Stars ese tiempo) | la moneda con la que pagó el comprador |
| Límite | hasta 10 000 Stars por pedido, unos 130 $ | Bitcoin desde 70 $, las demás monedas tienen mínimos pequeños |

Más detalles: [¿Telegram Stars o cripto para un bot?](https://oropay.app/guides/es/telegram-stars-vs-crypto?src=g_shopbot)

## Preguntas

**¿Cuánto cuesta?** El bot es gratis, con licencia MIT. OroPay cobra 0 % los primeros 30 días y después el 0,75 % de cada factura pagada. Sin cuota mensual.

**¿Quién guarda el dinero?** OroPay custodia los fondos: los pagos quedan en tu saldo de OroPay hasta que los retiras o los cambias.

**¿Los compradores necesitan una cuenta de OroPay?** No.

**¿Y si Telegram retira las Stars?** Si ocurre dentro de los 21 días, no cobras ese pedido. Por eso las compras digitales desde cuentas de Telegram recién creadas esperan tu aprobación. Se desactiva con `HOLD_RISKY_STARS=0`.

**¿Cómo funcionan los reembolsos?** Primero actívalos en OroPay: Tienda → tu tienda → Pagos (te pedirá el PIN). Después pulsa **↩️ Devolver el dinero** en el pedido. Las Stars vuelven como Stars y la cripto, al saldo de OroPay del comprador. Si pagó desde un monedero externo, envía el dinero tú y marca el pedido como reembolsado.

**¿Dónde están mis datos?** En `shop.db`, junto al bot. Contiene nombres y direcciones de compradores: no lo compartas y haz copias de seguridad.

Todos los ajustes y las notas para desarrolladores están en el [README en inglés](README.md#settings).

## Licencia

MIT. Hecho por [OroPay](https://oropay.app/business/es?src=g_shopbot). Preguntas: support@oropay.app o [abre un issue](https://github.com/oropay-app/telegram-shop-bot/issues).
