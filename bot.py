from telegram import Update
from telegram.error import Forbidden
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes
import yfinance as yf
import asyncio
import os
import sqlite3
from dotenv import load_dotenv

load_dotenv()
TOKEN = os.getenv("TELEGRAM_TOKEN")

# The database is one file, so alerts survive a restart.
# Railway sets this variable when a volume (permanent storage) is attached.
# On a regular computer it doesn't exist, so the file is next to bot.py
BOT_FOLDER = os.path.dirname(os.path.abspath(__file__))
DATA_FOLDER = os.getenv("RAILWAY_VOLUME_MOUNT_PATH", BOT_FOLDER)
DB_FILE = os.path.join(DATA_FOLDER, "alerts.db")

# Failed price checks in a row before the user is notified (one check per minute)
MAX_FAILURES = 10


# Runs one SQL command and returns the rows it found (if any).
# Values are passed in params and never written into the SQL text itself
def run_sql(sql: str, params: tuple = ()):
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row  # Lets us write row["symbol"]
    try:
        with conn:  # Saves the change, or undoes it if there was an error
            return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


# Creates the table on the first run. Later runs keep the existing alerts
def create_table():
    run_sql("""
        CREATE TABLE IF NOT EXISTS alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            symbol TEXT NOT NULL,
            target REAL NOT NULL,
            condition TEXT NOT NULL,
            failures INTEGER NOT NULL DEFAULT 0,  -- Failed price checks in a row
            notified INTEGER NOT NULL DEFAULT 0   -- 1 if the user was told about them
        )
    """)


def add_alert(chat_id: int, symbol: str, target: float, condition: str):
    run_sql(
        "INSERT INTO alerts (chat_id, symbol, target, condition) VALUES (?, ?, ?, ?)",
        (chat_id, symbol, target, condition),
    )


def get_all_alerts():
    return run_sql("SELECT * FROM alerts ORDER BY id")


def get_chat_alerts(chat_id: int):
    return run_sql("SELECT * FROM alerts WHERE chat_id = ? ORDER BY id", (chat_id,))


def alert_exists(alert_id: int):
    return len(run_sql("SELECT id FROM alerts WHERE id = ?", (alert_id,))) > 0


def save_failures(alert_id: int, failures: int, notified: bool):
    run_sql(
        "UPDATE alerts SET failures = ?, notified = ? WHERE id = ?",
        (failures, notified, alert_id),
    )


def remove_alert(alert_id: int):
    run_sql("DELETE FROM alerts WHERE id = ?", (alert_id,))


# Removes all alerts of a chat (used when the user blocked the bot)
def remove_chat_alerts(chat_id: int):
    run_sql("DELETE FROM alerts WHERE chat_id = ?", (chat_id,))


# Fetches the latest price from Yahoo. This call blocks: it waits for the network
def fetch_price(symbol: str):
    ticker = yf.Ticker(symbol)
    data = ticker.history(period="1d")
    if data.empty:
        return None
    return float(data["Close"].iloc[-1])


# Runs fetch_price in a separate thread, so the bot can do other work meanwhile
async def get_stock_price(symbol: str):
    return await asyncio.to_thread(fetch_price, symbol)


# Fetches what analysts say about a stock. Also blocks, like fetch_price.
# Any part that Yahoo doesn't have is returned as None
def fetch_analyst_data(symbol: str):
    ticker = yf.Ticker(symbol)
    info = ticker.info

    rating = info.get("recommendationKey")  # For example "strong_buy"
    if rating == "none":
        rating = None

    # Each row holds the number of analysts per opinion in one month, newest first.
    # Use the newest month that has any opinions
    votes = None
    try:
        for row in ticker.recommendations.to_dict("records"):
            buy = row["strongBuy"] + row["buy"]
            hold = row["hold"]
            sell = row["sell"] + row["strongSell"]
            if buy + hold + sell > 0:
                votes = {"buy": buy, "hold": hold, "sell": sell}
                break
    except Exception as e:
        print(f"No analyst counts for {symbol}: {e}")

    return {
        "rating": rating,
        "votes": votes,
        "target": info.get("targetMeanPrice"),
        "price": info.get("currentPrice"),
    }


# Handler for /start
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_name = update.effective_user.first_name
    await update.message.reply_text(
        f"Hey {user_name}!\n"
        "Commands:\n"
        "/price <symbol> - Check current price\n"
        "/analyst <symbol> - Show what analysts recommend\n"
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
        current_price = await get_stock_price(symbol)
        if current_price is None:
            await update.message.reply_text(f"Could not find data for symbol: {symbol}")
            return

        await update.message.reply_text(f"{symbol} current price: ${current_price:.2f}")
    except Exception as e:
        await update.message.reply_text("Error fetching stock data.")
        print(f"Error in /price: {e}")


# Handler for /analyst <symbol> - shows what analysts say about a stock
async def analyst(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /analyst <symbol> (e.g., /analyst AAPL)")
        return

    symbol = context.args[0].upper()

    try:
        data = await asyncio.to_thread(fetch_analyst_data, symbol)
        rating = data["rating"]
        votes = data["votes"]
        target = data["target"]
        current_price = data["price"]

        if not rating and not votes and not target:
            await update.message.reply_text(
                f"No analyst data found for {symbol}. "
                "Analysts usually cover company stocks, not crypto or ETFs."
            )
            return

        # Show only the parts that Yahoo has
        lines = [f"What analysts say about {symbol}:"]

        if rating:
            lines.append(f"Overall rating: {rating.replace('_', ' ').title()}")

        if votes:
            lines.append(f"Buy: {votes['buy']} | Hold: {votes['hold']} | Sell: {votes['sell']}")

        if target and current_price:
            diff_percent = (target - current_price) / current_price * 100
            lines.append(
                f"Average price target: ${target:.2f} "
                f"({diff_percent:+.1f}% from the current ${current_price:.2f})"
            )
        elif target:
            lines.append(f"Average price target: ${target:.2f}")

        lines.append("Source: Yahoo Finance. These are analysts' opinions, not this bot's advice.")
        await update.message.reply_text("\n".join(lines))

    except Exception as e:
        await update.message.reply_text("Error fetching analyst data.")
        print(f"Error in /analyst: {e}")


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
        current_price = await get_stock_price(symbol)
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

        add_alert(update.effective_chat.id, symbol, target_price, condition)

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
    user_alerts = get_chat_alerts(chat_id)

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
                price_cache[symbol] = await get_stock_price(symbol)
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
    user_alerts = get_chat_alerts(chat_id)

    if number < 1 or number > len(user_alerts):
        await update.message.reply_text("No alert with that number. Use /list to see your alerts.")
        return

    item = user_alerts[number - 1]
    remove_alert(item["id"])
    await update.message.reply_text(
        f"Alert canceled: {item['symbol']} at ${item['target']:.2f}."
    )


# Checks if the price reached the target, in the direction of the alert
def is_triggered(condition: str, current_price: float, target: float):
    return (
        (condition == "above" and current_price >= target) or
        (condition == "below" and current_price <= target)
    )


# Background job that checks all active alerts
async def check_alerts(context: ContextTypes.DEFAULT_TYPE):
    alerts = get_all_alerts()
    if not alerts:
        return

    print(f"Checking {len(alerts)} active alert(s)...")

    price_cache = {}  # Each symbol is fetched once per run

    for item in alerts:
        alert_id = item["id"]
        symbol = item["symbol"]
        target = item["target"]
        condition = item["condition"]
        chat_id = item["chat_id"]

        # Step 1: get the price. An error counts as "no price"
        if symbol not in price_cache:
            try:
                price_cache[symbol] = await get_stock_price(symbol)
            except Exception as e:
                print(f"Error fetching price for {symbol}: {e}")
                price_cache[symbol] = None

        current_price = price_cache[symbol]

        # The alert may have been canceled while we waited for the price
        if not alert_exists(alert_id):
            continue

        # Step 2: send a message if needed
        try:
            if current_price is None:
                failures = item["failures"] + 1
                save_failures(alert_id, failures, item["notified"])
                if failures >= MAX_FAILURES and not item["notified"]:
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=(
                            f"No price data for {symbol} right now "
                            f"(alert target: ${target:.2f}).\n"
                            "I will keep trying. To remove the alert, "
                            "use /list and then /cancel <number>."
                        ),
                    )
                    save_failures(alert_id, failures, True)
                continue

            # The price was fetched, so start counting from zero again
            if item["failures"] > 0:
                save_failures(alert_id, 0, False)

            if is_triggered(condition, current_price, target):
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=(
                        f"ALERT: {symbol} hit your target!\n"
                        f"Target: ${target:.2f} ({condition})\n"
                        f"Current price: ${current_price:.2f}"
                    ),
                )
                remove_alert(alert_id)

        except Forbidden:
            print(f"Chat {chat_id} blocked the bot. Removing its alerts.")
            remove_chat_alerts(chat_id)
        except Exception as e:
            print(f"Error checking alert for {symbol}: {e}")


if __name__ == "__main__":
    create_table()

    # concurrent_updates: a slow command does not hold up the other commands
    app = ApplicationBuilder().token(TOKEN).concurrent_updates(True).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("price", price))
    app.add_handler(CommandHandler("analyst", analyst))
    app.add_handler(CommandHandler("alert", alert))
    app.add_handler(CommandHandler("list", list_alerts))
    app.add_handler(CommandHandler("cancel", cancel))

    # Schedule check_alerts to run every 60 seconds
    app.job_queue.run_repeating(check_alerts, interval=60, first=10)

    print("Bot is polling for updates...")
    app.run_polling()