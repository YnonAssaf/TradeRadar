# TradeRadar

A Telegram bot that tracks stock and crypto prices and messages you when a price reaches your target.

Written in Python with [python-telegram-bot](https://python-telegram-bot.org/), [yfinance](https://github.com/ranaroussi/yfinance) for Yahoo Finance prices, and SQLite for storage.

## Commands

| Command | What it does | Example |
|---|---|---|
| `/start` | Shows a welcome message and the list of commands | `/start` |
| `/price <symbol>` | Shows the latest price | `/price AAPL` |
| `/analyst <symbol>` | Shows what analysts say: overall rating, number of buy, hold and sell opinions, and average price target | `/analyst AAPL` |
| `/alert <symbol> <target>` | Sets a price alert | `/alert BTC-USD 100000` |
| `/list` | Shows your alerts, with the current price and the distance to the target | `/list` |
| `/cancel <number>` | Cancels an alert by its number in `/list` | `/cancel 1` |

Symbols are the ones Yahoo Finance uses, such as `AAPL` or `BTC-USD`.

You don't choose a direction for an alert. If the target is above the current price, the bot waits for the price to rise to it. If it is below, the bot waits for it to drop. For example (prices are illustrative):

```
You:  /alert AAPL 250
Bot:  Alert set! I will notify you when AAPL rises above $250.00 (current: $240.00).

Later:
Bot:  ALERT: AAPL hit your target!
      Target: $250.00 (above)
      Current price: $250.40
```

An alert is sent once and then deleted.

## How it works

- **Background check:** a scheduled job checks every alert once every 60 seconds. Each symbol is fetched once per round, even if several alerts use it.
- **Storage:** alerts are kept in `alerts.db`, a SQLite file created on the first run, so they survive a restart. The file is next to `bot.py`, or on the attached volume when the bot runs on Railway. All SQL values are passed as parameters.
- **Non-blocking price fetch:** `yfinance` is synchronous, so each fetch runs in a separate thread with `asyncio.to_thread`. Commands are handled concurrently, so a slow one doesn't hold up the others.
- **Missing prices:** after 10 failed checks in a row, the bot tells the user once and keeps trying. A successful check resets the count.
- **Blocked bot:** if sending fails because the user blocked the bot, all alerts for that chat are deleted.

## Setup

You need Python 3.10 or newer (developed on 3.14 and 3.15, on Windows) and a bot token from [@BotFather](https://t.me/BotFather).

1. Clone the repository and install the libraries:

   ```
   git clone https://github.com/YnonAssaf/TradeRadar.git
   cd TradeRadar
   python -m pip install -r requirements.txt
   ```

2. Create a file named `.env` in the project folder, with your own token:

   ```
   TELEGRAM_TOKEN=your-token-here
   ```

   `.env` and `alerts.db` are listed in `.gitignore`, so neither is committed.

3. Run the bot:

   ```
   python bot.py
   ```

   Press `Ctrl+C` to stop it.

## Running the tests

```
python -m pip install -r requirements-dev.txt
python -m pytest
```

The tests use a temporary database and need no internet or bot token. GitHub Actions runs them on every push.

## Known limitations

- The bot only works while `bot.py` is running. Run one copy at a time, because Telegram doesn't allow two to poll with the same token.
- Prices are checked once a minute, so a target that is reached only briefly between two checks can be missed.
- Yahoo Finance prices can be delayed, and when a market is closed the bot uses the last available price.
- Prices are always shown with a `$` sign, even for symbols that trade in another currency.
- Analyst data comes from Yahoo Finance and is usually missing for crypto and ETFs. It shows analysts' opinions, not advice from the bot.
