import ccxt
import pandas as pd
import time
import requests
import os
import threading
from flask import Flask

# ==========================================
# ⚙️ НАСТРОЙКИ (Взимат се от Render)
# ==========================================
# Вече няма PAPER_TRADING. Това е 100% реален код!
API_KEY = os.getenv('BYBIT_API_KEY')
API_SECRET = os.getenv('BYBIT_SECRET')
DISCORD_WEBHOOK = os.getenv('DISCORD_WEBHOOK')

SYMBOLS = ['SOL/USDT', 'DOGE/USDT', 'WIF/USDT']
LEVERAGE = 5
MARGIN_PER_TRADE = 15.0 # $15 марж на сделка
TP_PERCENT = 0.008      # +0.8% цена -> ~4% печалба от маржа
SL_PERCENT = 0.004      # -0.4% цена -> ~2% загуба от маржа

# Свързване с Bybit
exchange = ccxt.bybit({
    'apiKey': API_KEY,
    'secret': API_SECRET,
    'enableRateLimit': True,
    'options': {
        'defaultType': 'swap',
        'adjustForTimeDifference': True
    }
})

active_positions = {symbol: None for symbol in SYMBOLS}

# ==========================================
# 🤖 ДИСКОРД ИНТЕГРАЦИЯ
# ==========================================
def send_discord(agent, msg, color):
    print(f"[{agent}] {msg}")
    if not DISCORD_WEBHOOK: return
    data = {"embeds": [{"author": {"name": f"🤖 {agent}"}, "description": msg, "color": color}]}
    try: 
        requests.post(DISCORD_WEBHOOK, json=data)
    except Exception as e:
        print(f"Грешка с Дискорд: {e}")

# ==========================================
# 📊 ЛОГИКА НА АГЕНТИТЕ
# ==========================================
def get_ema_signal(symbol):
    try:
        ohlcv = exchange.fetch_ohlcv(symbol, timeframe='1m', limit=50)
        df = pd.DataFrame(ohlcv, columns=['time', 'open', 'high', 'low', 'close', 'volume'])
        
        df['ema9'] = df['close'].ewm(span=9, adjust=False).mean()
        df['ema21'] = df['close'].ewm(span=21, adjust=False).mean()
        
        last_row = df.iloc[-1]
        prev_row = df.iloc[-2]
        
        if prev_row['ema9'] <= prev_row['ema21'] and last_row['ema9'] > last_row['ema21']:
            return "LONG"
        elif prev_row['ema9'] >= prev_row['ema21'] and last_row['ema9'] < last_row['ema21']:
            return "SHORT"
        return "NEUTRAL"
    except Exception as e:
        print(f"Грешка при данни за {symbol}: {e}")
        return "NEUTRAL"

def execute_trade(symbol, direction, price):
    try:
        ticker = exchange.fetch_ticker(symbol)
        current_price = ticker['last']
    except:
        return

    if direction == "LONG":
        tp_price = current_price * (1 + TP_PERCENT)
        sl_price = current_price * (1 - SL_PERCENT)
        
        send_discord("Sniper", f"🟢 LONG {symbol} @ {current_price:.4f} | TP: {tp_price:.4f} | SL: {sl_price:.4f}", 3066993)
        
        try:
            exchange.set_leverage(LEVERAGE, symbol)
            amount = (MARGIN_PER_TRADE * LEVERAGE) / current_price
            
            # Форматиране на количеството спрямо изискванията на Bybit
            amount = float(exchange.amount_to_precision(symbol, amount))
            
            # Параметри за Take Profit и Stop Loss на Bybit V5
            params = {
                'takeProfit': str(tp_price),
                'stopLoss': str(sl_price),
                'tpslMode': 'Full'
            }
            
            order = exchange.create_market_buy_order(symbol, amount, params=params)
            send_discord("Chief", f"✅ Успешно отворен LONG на {symbol}. Ордер: {order['id']}", 65280)
            active_positions[symbol] = "LONG" 
            
        except Exception as e:
            send_discord("⚠️ ERROR", f"Грешка при LONG {symbol}: {e}", 15158332)

    elif direction == "SHORT":
        tp_price = current_price * (1 - TP_PERCENT)
        sl_price = current_price * (1 + SL_PERCENT)
        
        send_discord("Sniper", f"🔴 SHORT {symbol} @ {current_price:.4f} | TP: {tp_price:.4f} | SL: {sl_price:.4f}", 15158332)
        
        try:
            exchange.set_leverage(LEVERAGE, symbol)
            amount = (MARGIN_PER_TRADE * LEVERAGE) / current_price
            amount = float(exchange.amount_to_precision(symbol, amount))
            
            params = {
                'takeProfit': str(tp_price),
                'stopLoss': str(sl_price),
                'tpslMode': 'Full'
            }
            
            order = exchange.create_market_sell_order(symbol, amount, params=params)
            send_discord("Chief", f"✅ Успешно отворен SHORT на {symbol}. Ордер: {order['id']}", 65280)
            active_positions[symbol] = "SHORT"
            
        except Exception as e:
            send_discord("⚠️ ERROR", f"Грешка при SHORT {symbol}: {e}", 15158332)

def check_and_sweep():
    global active_positions
    try:
        positions = exchange.fetch_positions(SYMBOLS)
        for pos in positions:
            if float(pos['contracts']) == 0:
                symbol_clean = pos['symbol'].replace(':USDT', '')
                if symbol_clean in active_positions and active_positions[symbol_clean] is not None:
                    send_discord("Sweeper", f"🎯 Позицията на {symbol_clean} се затвори (TP или SL ударен). Търся следваща.", 3447003)
                    active_positions[symbol_clean] = None
    except Exception as e:
        print(f"Грешка при проверка на позиции: {e}")

# ==========================================
# 🚀 ГЛАВЕН ЦИКЪЛ
# ==========================================
def run_bot():
    send_discord("Chief", "🚀 БОТЪТ Е ПУСНАТ В ОБЛАКА! РЕЖИМ: РЕАЛНА ТЪРГОВИЯ.", 3447003)
    
    while True:
        for symbol in SYMBOLS:
            if active_positions[symbol] is None:
                signal = get_ema_signal(symbol)
                
                if signal != "NEUTRAL":
                    execute_trade(symbol, signal, 0) # Цената се взима вътре във функцията
            
        check_and_sweep()
        time.sleep(2) # Проверява на всеки 2 секунди

# ==========================================
# 🌐 УЕБ СЪРВЪР ЗА RENDER
# ==========================================
app = Flask(__name__)

@app.route('/')
def home():
    return "Trading Bot is LIVE and running 24/7!"

def start_bot_thread():
    thread = threading.Thread(target=run_bot)
    thread.daemon = True
    thread.start()

start_bot_thread()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host='0.0.0.0', port=port)