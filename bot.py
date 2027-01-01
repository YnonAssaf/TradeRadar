from telegram import Update
from telegram.error import Forbidden
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes
import yfinance as yf
import os
from dotenv import load_dotenv

load_dotenv()
TOKEN = os.getenv("TELEGRAM_TOKEN")

# In-memory list to store active alerts
alerts = []

# Failed price checks in a row before the user is notified (one check per minute)
MAX_FAILURES = 10


# Helper function to fetch the latest price of a stock
def get_stock_price(symbol: str):
    ticker = yf.Ticker(symbol)
    data = ticker.history(period="1d")
    if data.empty:
        return None
    return float(data["Close"].iloc[-1])


# Handler for /start
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_name = update.effective_user.first_name
    await update.message.reply_text(
        f"Hey {user_name}!\n"
        "Commands:\n"
        "/price <symbol> - Check current price\n"
        "/alert <symbol> <target> - Set a price alert\n"
        "/list - Show active alerts with live prices\n"
        "/cancel <number> - Cancel an alert"
    )


# Handler for /price <symbol>
async def price(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /price <symbol> (e.g., /price AAPL)")
        return

    symbol = context.args[0].upper()

    try:
        current_price = get_stock_price(symbol)
        if current_price is None:
            await update.message.reply_text(f"Could not find data for symbol: {symbol}")
            return

        await update.message.reply_text(f"{symbol} current price: ${current_price:.2f}")
    except Exception as e:
        await update.message.reply_text("Error fetching stock data.")
        print(f"Error in /price: {e}")


# Handler for /alert <symbol> <target_price>
async def alert(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args) < 2:
        await update.message.reply_text("Usage: /alert <symbol> <target> (e.g., /alert AAPL 250)")
        return

    symbol = context.args[0].upper()

    try:
        target_price = float(context.args[1])
    except ValueError:
        await update.message.reply_text("Target price must be a number.")
        return

    try:
        current_price = get_stock_price(symbol)
        if current_price is None:
            await update.message.reply_text(f"Could not find data for symbol: {symbol}")
            return

        if target_price > current_price:
            condition = "above"
        elif target_price < current_price:
            condition = "below"
        else:
            await update.message.reply_text(f"{symbol} is already at ${current_price:.2f}.")
            return

        alerts.append({
            "chat_id": update.effective_chat.id,
            "symbol": symbol,
            "target": target_price,
            "condition": condition,
            "failures": 0,  # Failed price checks in a row
            "notified": False,  # Was the user told about the failures?
        })

        direction_text = "rises above" if condition == "above" else "drops below"
        await update.message.reply_text(
            f"Alert set! I will notify you when {symbol} {direction_text} ${target_price:.2f} "
            f"(current: ${current_price:.2f})."
        )

    except Exception as e:
        await update.message.reply_text("Error setting alert.")
        print(f"Error in /alert: {e}")


# Handler for /list - shows all active alerts for the user with live prices
async def list_alerts(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user_alerts = [item for item in alerts if item["chat_id"] == chat_id]

    if not user_alerts:
        await update.message.reply_text("You have no active alerts.")
        return

    price_cache = {}
    lines = ["Your Active Alerts (Live vs Target):"]

    for idx, item in enumerate(user_alerts, start=1):
        symbol = item["symbol"]
        target = item["target"]
        condition = item["condition"]

        if symbol not in price_cache:
            try:
                price_cache[symbol] = get_stock_price(symbol)
            except Exception as e:
                print(f"Error fetching price for {symbol} in /list: {e}")
                price_cache[symbol] = None

        current_price = price_cache[symbol]

        if current_price is None:
            lines.append(
                f"{idx}. {symbol} | Target: ${target:.2f} ({condition}) | Live: N/A"
            )
            continue

        diff_dollars = target - current_price
        diff_percent = (diff_dollars / current_price) * 100

        lines.append(
            f"{idx}. {symbol} | Now: ${current_price:.2f} | "
            f"Target: ${target:.2f} ({condition}) | "
            f"Diff: {diff_dollars:+.2f}$ ({diff_percent:+.2f}%)"
        )

    await update.message.reply_text("\n".join(lines))


# Handler for /cancel <number> - removes one of the user's alerts
async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /cancel <number> (see numbers in /list)")
        return

    try:
        number = int(context.args[0])
    except ValueError:
        await update.message.reply_text("Alert number must be a whole number.")
        return

    chat_id = update.effective_chat.id
    user_alerts = [item for item in alerts if item["chat_id"] == chat_id]

    if number < 1 or number > len(user_alerts):
        await update.message.reply_text("No alert with that number. Use /list to see your alerts.")
        return

    item = user_alerts[number - 1]
    alerts.remove(item)
    await update.message.reply_text(
        f"Alert canceled: {item['symbol']} at ${item['target']:.2f}."
    )


# Removes all alerts of a chat (used when the user blocked the bot)
def remove_chat_alerts(chat_id: int):
    alerts[:] = [item for item in alerts if item["chat_id"] != chat_id]


# Background job that checks all active alerts
async def check_alerts(context: ContextTypes.DEFAULT_TYPE):
    if not alerts:
        return

    print(f"Checking {len(alerts)} active alert(s)...")

    for item in alerts[:]:
        # The alert may have been removed since this run started
        if item not in alerts:
            continue

        symbol = item["symbol"]
        target = item["target"]
        condition = item["condition"]
        chat_id = item["chat_id"]

        # Step 1: get the price. An error counts as "no price"
        try:
            current_price = get_stock_price(symbol)
        except Exception as e:
            print(f"Error fetching price for {symbol}: {e}")
            current_price = None

        # Step 2: send a message if needed
        try:
            if current_price is None:
                item["failures"] += 1
                if item["failures"] >= MAX_FAILURES and not item["notified"]:
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=(
                            f"No price data for {symbol} right now "
                            f"(alert target: ${target:.2f}).\n"
                            "I will keep trying. To remove the alert, "
                            "use /list and then /cancel <number>."
                        ),
                    )
                    item["notified"] = True
                continue

            # The price was fetched, so start counting from zero again
            item["failures"] = 0
            item["notified"] = False

            triggered = (
                (condition == "above" and current_price >= target) or
                (condition == "below" and current_price <= target)
            )

            if triggered:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=(
                        f"ALERT: {symbol} hit your target!\n"
                        f"Target: ${target:.2f} ({condition})\n"
                        f"Current price: ${current_price:.2f}"
                    ),
                )
                alerts.remove(item)

        except Forbidden:
            print(f"Chat {chat_id} blocked the bot. Removing its alerts.")
            remove_chat_alerts(chat_id)
        except Exception as e:
            print(f"Error checking alert for {symbol}: {e}")


if __name__ == "__main__":
    app = ApplicationBuilder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("price", price))
    app.add_handler(CommandHandler("alert", alert))
    app.add_handler(CommandHandler("list", list_alerts))
    app.add_handler(CommandHandler("cancel", cancel))

    # Schedule check_alerts to run every 60 seconds
    app.job_queue.run_repeating(check_alerts, interval=60, first=10)

    print("Bot is polling for updates...")
    app.run_polling()