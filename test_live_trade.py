"""Quick live test trade on Blofin 1B account - with ctVal fix."""
import sys
import logging
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

from blofin_client import BlofinClient

client = BlofinClient()

print("=" * 50)
print("STEP 1: Check balance")
acc = client.update_account()
details = acc.get("details", [{}])
avail = float(details[0].get("availableEquity", 0)) if details else 0
print(f"Available equity: {avail:.4f} USDT")

symbol = "DOGE-USDT"
print(f"\nSTEP 2: {symbol}")
detail = client.get_instrument(symbol)
print("DETAIL:", detail)
ct_val = float(detail.get("ctVal", detail.get("contractValue", 1)))
lot_sz = float(detail.get("lotSz", 0.01))
min_sz = float(detail.get("minSz", 0.01))
print(f"ctVal={ct_val}, lotSz={lot_sz}, minSz={min_sz}")

tickers = client.get_tickers([symbol])
last = float(tickers[0].get("last", 0)) if tickers else 0
print(f"Price: {last:.6f}")

print("\nSTEP 3: Set leverage 5x")
try:
    lv = client.set_leverage(symbol, 5, position_side="net")
    print("Leverage:", lv)
except Exception as e:
    print("Leverage:", e)

# Size: use 80% of available as margin, 5x leverage
margin_to_use = avail * 0.8
notional = margin_to_use * 5
raw_contracts = notional / max(ct_val * last, 0.0001)
size = max(min_sz, (int(raw_contracts / lot_sz)) * lot_sz)
size = float(size)
notional_check = size * ct_val * last
margin_check = notional_check / 5
print(f"\nSTEP 4: Size = {size} contracts")
print(f"Notional ~ {notional_check:.4f} USDT, margin ~ {margin_check:.4f} USDT")

if margin_check > avail * 0.95:
    size = float(min_sz * 10)
    notional_check = size * ct_val * last
    margin_check = notional_check / 5
    print(f"Adjusted size={size}, margin={margin_check:.4f} USDT")

print("\nSTEP 5: Place market BUY")
try:
    order = client.place_order(
        inst_id=symbol,
        side="buy",
        order_type="market",
        size=str(int(size) if size == int(size) else size),
        margin_mode="isolated",
        position_side="net",
        leverage=5,
    )
    print("ORDER:", order)
except Exception as e:
    print("ORDER FAILED:", e)
    # Try minimum
    size = float(min_sz)
    print(f"Retrying with size={size}...")
    try:
        order = client.place_order(
            inst_id=symbol,
            side="buy",
            order_type="market",
            size=str(int(size) if size == int(size) else size),
            margin_mode="isolated",
            position_side="net",
            leverage=5,
        )
        print("ORDER RETRY:", order)
    except Exception as e2:
        print("RETRY FAILED:", e2)
        sys.exit(1)

print("\nSTEP 6: Wait and verify position")
import time
time.sleep(4)
positions = client.get_positions()
print(f"Total positions: {len(positions)}")
for p in positions:
    print(" ", p.get("instId"), p.get("posSide", p.get("positionSide")), p.get("totalSize", p.get("size")))

pos = next((p for p in positions if p.get("instId") == symbol), None)
if pos:
    print("POSITION:", pos)
    # Close it
    print("\nSTEP 7: CLOSE position")
    try:
        close = client.close_position(symbol, position_side="net")
        print("CLOSE:", close)
    except Exception as e:
        print("Close warning:", e)
else:
    print("No position found")

print("\n" + "=" * 50)
print("TEST COMPLETE")
