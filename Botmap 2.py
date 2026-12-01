import ccxt
import pandas as pd
import time
import requests
import os
import threading
from flask import Flask

# ==========================================
# ⚙️ НАСТРОЙКИ (100% РЕАЛНА ТЪРГОВИЯ)
# ==========================================
API_KEY = os.getenv('BYBIT_API_KEY')
API_SECRET = os.getenv('BYBIT_SECRET')
DISCORD_WEBHOOK = os.getenv('DISCORD_WEBHOOK')

TOP_SYMBOLS = [] 
LEVERAGE = 5
MARGIN_PER_TRADE = 15.0 

ATR_MULTIPLIER_TP = 1.5  
ATR_MULTIPLIER_SL = 0.8  

CONSECUTIVE_LOSSES = 0
COOLDOWN_UNTIL = 0

exchange = ccxt.bybit({
    'apiKey': API_KEY,
    'secret': API_SECRET,
    'enableRateLimit': True,
    'options': {'defaultType': 'swap', 'adjustForTimeDifference': True}
})

active_positions = {}

# ==========================================
# 🤖 ДИСКОРД
# ==========================================
def send_discord(agent, msg, color):
    print(f"[{agent}] {msg}")
    if not DISCORD_WEBHOOK: return
    data = {"embeds": [{"author": {"name": f"🤖 {agent}"}, "description": msg, "color": color}]}
    try: requests.post(DISCORD_WEBHOOK, json=data)
    except: pass

# ==========================================
# 🦅 SCOUT (ТОЧНО КАКТО ИСКАШ: ТОП 50 -> ТОП 3)
# ==========================================
def scout_scan_market():
    global TOP_SYMBOLS, active_positions
    send_discord("Scout", "🔎 Сканирам пазара. Търся Топ 50 по обем...", 3447003)
    
    try:
        tickers = exchange.fetch_tickers()
        
        # 1. Взимаме всички USDT фючърсни двойки
        all_usdt_pairs = [sym for sym in tickers if sym.endswith('/USDT:USDT')]
        
        # 2. Подреждаме ги по ОБЕМ (най-търгуваните) и взимаме ТОП 50
        all_usdt_pairs.sort(key=lambda sym: tickers[sym].get('quoteVolume', 0), reverse=True)
        top_50_by_volume = all_usdt_pairs[:50]
        
        send_discord("Scout", f"✅ Намерих Топ 50 по обем. Сега търся 3-те най-волатилни от тях...", 3447003)

        # 3. От тези Топ 50, търсим кои са мръднали най-много (волатилност)
        volatile_coins = []
        for sym in top_50_by_volume:
            change = abs(tickers[sym].get('percentage', 0)) if tickers[sym].get('percentage') else 0
            # Взимаме само тези, които са мръднали над 2% за денонощието
            if change > 2.0: 
                volatile_coins.append((sym, change))
                
        # 4. Сортираме тези от Топ 50 по волатилност и взимаме ТОП 3
        volatile_coins.sort(key=lambda x: x[1], reverse=True)
        top_3 = volatile_coins[:3]
        
        new_symbols = [coin[0] for coin in top_3]
        
        if len(new_symbols) == 0:
            send_discord("Scout", "⚠️ В Топ 50 няма монети с движение над 2%. Изчаквам...", 15158332)
            return
            
        TOP_SYMBOLS = new_symbols
        active_positions = {sym: None for sym in TOP_SYMBOLS}
        
        send_discord("Scout", f"🎯 Избрах Топ 3 от Топ 50: {', '.join(TOP_SYMBOLS)}. Предавам на Chief!", 65280)
        
    except Exception as e:
        send_discord("Scout ERROR", f"Грешка: {e}", 15158332)

# ==========================================
# 📊 CHARTS (Trend Filter + ATR)
# ==========================================
def get_signal_and_prices(symbol):
    try:
        ohlcv = exchange.fetch_ohlcv(symbol, timeframe='1m', limit=200)
        df = pd.DataFrame(ohlcv, columns=['time', 'open', 'high', 'low', 'close', 'volume'])
        
        df['ema9'] = df['close'].ewm(span=9, adjust=False).mean()
        df['ema21'] = df['close'].ewm(span=21, adjust=False).mean()
        df['ema200'] = df['close'].ewm(span=200, adjust=False).mean()
        
        df['tr'] = df[['high', 'low', 'close']].max(axis=1) - df[['high', 'low', 'close']].min(axis=1)
        df['atr'] = df['tr'].rolling(window=14).mean()
        
        last_row = df.iloc[-1]
        prev_row = df.iloc[-2]
        current_price = last_row['close']
        atr = last_row['atr']
        
        signal = "NEUTRAL"
        # Trend Filter: Купуваме само над EMA 200, Шортваме само под EMA 200
        if prev_row['ema9'] <= prev_row['ema21'] and last_row['ema9'] > last_row['ema21'] and current_price > last_row['ema200']:
            signal = "LONG"
        elif prev_row['ema9'] >= prev_row['ema21'] and last_row['ema9'] < last_row['ema21'] and current_price < last_row['ema200']:
            signal = "SHORT"
            
        tp_distance = atr * ATR_MULTIPLIER_TP
        sl_distance = atr * ATR_MULTIPLIER_SL
        
        return signal, current_price, tp_distance, sl_distance
    except:
        return "NEUTRAL", 0, 0, 0

# ==========================================
# 🎯 SNIPER
# ==========================================
def execute_trade(symbol, direction, price, tp_dist, sl_dist):
    if direction == "LONG":
        tp_price = price + tp_dist
        sl_price = price - sl_dist
        try:
            exchange.set_leverage(LEVERAGE, symbol)
            amount = (MARGIN_PER_TRADE * LEVERAGE) / price
            amount = float(exchange.amount_to_precision(symbol, amount))
            
            params = {'takeProfit': str(tp_price), 'stopLoss': str(sl_price), 'tpslMode': 'Full'}
            exchange.create_market_buy_order(symbol, amount, params=params)
            send_discord("Sniper", f"🟢 LONG {symbol} @ {price:.4f} | TP: {tp_price:.4f} | SL: {sl_price:.4f}", 3066993)
            active_positions[symbol] = "LONG" 
        except Exception as e:
            send_discord("⚠️ ERROR", f"LONG {symbol}: {e}", 15158332)

    elif direction == "SHORT":
        tp_price = price - tp_dist
        sl_price = price + sl_dist
        try:
            exchange.set_leverage(LEVERAGE, symbol)
            amount = (MARGIN_PER_TRADE * LEVERAGE) / price
            amount = float(exchange.amount_to_precision(symbol, amount))
            
            params = {'takeProfit': str(tp_price), 'stopLoss': str(sl_price), 'tpslMode': 'Full'}
            exchange.create_market_sell_order(symbol, amount, params=params)
            send_discord("Sniper", f"🔴 SHORT {symbol} @ {price:.4f} | TP: {tp_price:.4f} | SL: {sl_price:.4f}", 15158332)
            active_positions[symbol] = "SHORT"
        except Exception as e:
            send_discord("⚠️ ERROR", f"SHORT {symbol}: {e}", 15158332)

# ==========================================
# 🧹 SWEEPER & COOLDOWN
# ==========================================
def check_and_sweep():
    global active_positions, CONSECUTIVE_LOSSES, COOLDOWN_UNTIL
    try:
        positions = exchange.fetch_positions(TOP_SYMBOLS)
        for pos in positions:
            if float(pos['contracts']) == 0:
                symbol_clean = pos['symbol']
                if symbol_clean in active_positions and active_positions[symbol_clean] is not None:
                    pnl = float(pos.get('unrealizedPnl', 0))
                    send_discord("Sweeper", f"🎯 Позиция на {symbol_clean} затворена.", 3447003)
                    active_positions[symbol_clean] = None
                    
                    if pnl < 0:
                        CONSECUTIVE_LOSSES += 1
                    else:
                        CONSECUTIVE_LOSSES = 0
                        
                    if CONSECUTIVE_LOSSES >= 2:
                        send_discord("Skeptic", "🛑 2 поредни загуби! Пауза за 15 минути.", 15158332)
                        COOLDOWN_UNTIL = time.time() + 900
                        CONSECUTIVE_LOSSES = 0
    except: pass

# ==========================================
# 🚀 MAIN LOOP
# ==========================================
def run_bot():
    global COOLDOWN_UNTIL
    send_discord("Chief", "🚀 PRO БОТ (Топ 50 -> Топ 3). Стартирам...", 3447003)
    
    scout_scan_market()
    last_scan_time = time.time()
    
    while True:
        if time.time() - last_scan_time > 1800: # Сканира на всеки 30 мин
            scout_scan_market()
            last_scan_time = time.time()

        if not TOP_SYMBOLS: 
            time.sleep(10)
            continue
            
        if time.time() < COOLDOWN_UNTIL:
            time.sleep(10)
            continue

        for symbol in TOP_SYMBOLS:
            if active_positions.get(symbol) is None:
                signal, price, tp_dist, sl_dist = get_signal_and_prices(symbol)
                if signal != "NEUTRAL":
                    execute_trade(symbol, signal, price, tp_dist, sl_dist)
            
        check_and_sweep()
        time.sleep(2) 

# ==========================================
# 🌐 RENDER
# ==========================================
app = Flask(__name__)
@app.route('/')
def home(): return "Trading Bot is LIVE!"
def start_bot_thread():
    thread = threading.Thread(target=run_bot)
    thread.daemon = True
    thread.start()
start_bot_thread()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host='0.0.0.0', port=port)
