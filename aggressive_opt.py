from __future__ import annotations
import json, os, pickle, random, time
from typing import Any

ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(ROOT, "data", "candle_cache.pkl")
OUT = os.path.join(ROOT, "data", "realistic_optimization_results.json")

EQUITY_START = 40.0
TARGET_EQUITY = 120.0
FEE = 0.0012
SLIP = 0.0005

def load() -> tuple[dict[str, list[dict[str,float]]], dict[str,dict[str,Any]]]:
    with open(CACHE, "rb") as f:
        cache = pickle.load(f)
    artifacts = {str(i.get("instId","")): dict(i) for i in cache.get("artifacts", {}).values()}
    return cache.get("candles", {}), artifacts

def sma(candles, i, p):
    if i < p:
        return None
    return sum(candles[j]['close'] for j in range(i-p,i))/p

def rsi(candles, i, p=14):
    if i < p+1:
        return 55.0
    ch = [candles[j]['close'] - candles[j-1]['close'] for j in range(i-p,i)]
    g = sum(max(0.0,x) for x in ch)/p
    l = sum(max(0.0,-x) for x in ch)/p
    if l == 0:
        return 78.0
    return 100 - 100/(1+g/l)

def one_run(candles, artifacts, p):
    cands = {k:v for k,v in candles.items() if len(v) >= max(int(p['sma_period']),int(p['atr_period']))+15 and float(v[0].get('volume',0))>0}
    items = list(cands.items())
    rng = random.Random(int(p.get('seed',1)))
    sample = dict(rng.sample(items, min(len(items), 180)))
    ts_all = sorted({c['ts'] for cs in sample.values() for c in cs})
    maps = {k:{c['ts']:i for i,c in enumerate(v)} for k,v in sample.items()}
    eq = EQUITY_START
    trades=w=0; fee=0.0; hi=eq; lo=eq
    op={}; last={}
    def notional():
        margin = eq * float(p['base_size_pct'])/100.0
        lev = max(min(int(eq/float(p['leverage_scale'])), int(p['max_leverage'])),3)
        return min(margin*lev, float(p['max_notional_per_trade']))
    for ts in ts_all:
        for inst,t in list(op.items()):
            if inst not in maps:
                continue
            idx = maps[inst].get(ts)
            if idx is None: continue
            c = sample[inst][idx]; side=t['side']; e=t['entry']; tp=t['tp']; sl=t['sl']
            ex=None; reason=''
            if side=='long':
                if c['low']<=sl: ex=sl; reason='sl'
                elif c['high']>=tp: ex=tp; reason='tp'
            else:
                if c['high']>=sl: ex=sl; reason='sl'
                elif c['low']<=tp: ex=tp; reason='tp'
            if ex is not None:
                mv = (ex-e) if side=='long' else (e-ex)
                pnl = t['notional']*(mv/max(e,1e-9)) - abs(t['notional'])*FEE
                eq += pnl; fee += abs(t['notional'])*FEE; trades+=1
                if pnl>=0: w+=1
                op.pop(inst, None); last[inst]=ts
        eq = max(0.05, eq); hi=max(hi,eq); lo=min(lo,eq)
        if len(op)>=int(p['max_positions']):
            continue
        for inst,cs in sample.items():
            if inst in op: continue
            idx = maps[inst].get(ts)
            if idx is None or idx < max(int(p['sma_period']),int(p['atr_period']))+10:
                continue
            last_exit = last.get(inst)
            if last_exit is not None and (ts-last_exit) < int(p['cooldown_bars'])*3600*1000:
                continue
            c = cs[idx]; sm = sma(cs, idx, int(p['sma_period']))
            if sm is None or sm<=0:
                continue
            dev = (c['close']-sm)/sm*100.0
            side = None
            if dev < -float(p['mean_reversion_threshold']): side='long'
            elif dev > float(p['mean_reversion_threshold']): side='short'
            if side is None:
                continue
            r = rsi(cs, idx, int(p['rsi_period']))
            if side=='long' and (r>float(p['rsi_long_max']) or r<float(p['rsi_long_min'])): continue
            if side=='short' and (r>float(p['rsi_short_max']) or r<float(p['rsi_short_min'])): continue
            ep = c['close']*(1+SLIP if side=='long' else 1-SLIP)
            tp = min(max(abs(dev)*0.95, float(p['min_tp_pct'])/100.0), float(p['max_tp_pct'])/100.0)
            sl = min(tp*0.7, 2.0/100.0)
            tp_price = ep*(1+tp) if side=='long' else ep*(1-tp)
            sl_price = ep*(1-sl) if side=='long' else ep*(1+sl)
            nt = notional()
            op[inst] = {'side':side,'entry':ep,'tp':tp_price,'sl':sl_price,'notional':nt}
    return {
        'params':p, 'final_equity':round(eq,2), 'target_met':eq>=TARGET_EQUITY,
        'return_pct':round((eq-EQUITY_START)/EQUITY_START*100,2),
        'total_trades':trades, 'wins':w, 'losses':trades-w,
        'win_rate':round((w/trades) if trades else 0.0,4), 'expectancy_r':round(((w/trades)-(1-w/trades)) if trades else 0.0,4),
        'fees_paid':round(fee,2), 'max_equity':round(hi,2), 'min_equity':round(lo,2), 'assets_tested':len(sample)
    }

def sample_params(rng, prev=None):
    base = {
        'strategy':'mean_reversion',
        'min_momentum': rng.uniform(0.2,0.75), 'min_volume_ratio': rng.uniform(1.4,2.9),
        'sma_period': rng.choice([20,30]), 'ema_trend_period': rng.choice([40,50]),
        'rsi_period': rng.choice([10,14]), 'rsi_long_min': rng.uniform(46,55), 'rsi_long_max': rng.uniform(67,78),
        'rsi_short_min': rng.uniform(24,34), 'rsi_short_max': rng.uniform(57,68),
        'atr_period': rng.choice([10,14]), 'min_atr_pct': rng.uniform(0.0014,0.0028),
        'tp_atr_mult': rng.uniform(2.1,2.8), 'sl_atr_mult': rng.uniform(0.92,1.08),
        'cooldown_bars': rng.choice([2,3,4]), 'max_positions': rng.choice([2,3,4]),
        'max_leverage': rng.choice([5,6,8]), 'leverage_scale': rng.uniform(10.0,16.0),
        'base_size_pct': rng.uniform(6.0,11.0), 'max_notional_per_trade': rng.uniform(80.0,140.0),
        'min_tp_pct': rng.uniform(0.5,1.0), 'max_tp_pct': rng.uniform(2.5,4.0),
        'mean_reversion_threshold': rng.uniform(1.8,2.6), 'seed': rng.randint(1,999999)
    }
    if prev and rng.random()<0.6:
        p = {k: (v * rng.uniform(0.94,1.06) if isinstance(v,(int,float)) and k not in {'strategy','seed'} else v) for k,v in prev.items()}
        p['seed'] = rng.randint(1,999999)
        return p
    return base

if __name__ == '__main__':
    random.seed(11)
    candles, artifacts = load()
    best=None; bests=[]
    t0=time.time()
    for i in range(80):
        p = sample_params(random, best['result']['params'] if best else None)
        r = one_run(candles, artifacts, p)
        score = r['return_pct'] + 120.0*int(r['target_met']) + 15*max(r['expectancy_r'],0)
        bests.append(score)
        if best is None or score>best['score']:
            best={'score':score,'result':r}
            print(f"[{i+1}] NEW BEST {r['return_pct']}% target={r['target_met']} trades={r['total_trades']} wr={r['win_rate']} eq={r['final_equity']}")
        if (i+1)%20==0:
            print(f"[{i+1}/80] best={best['result']['return_pct']}% target={best['result']['target_met']}")
    print(f"Runtime {(time.time()-t0)/60:.2f} min")
    print("Final:", best['result'])
    with open(OUT, 'r', encoding='utf-8') as f:
        try: payload=json.load(f)
        except: payload={}
    payload.setdefault('aggressive',[]).append({'best':best['result'], 'top_scores': sorted(bests, reverse=True)[:10], 'runtime_min': round((time.time()-t0)/60,2)})
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(payload, f, indent=2, default=str)
    print("Wrote results to", OUT)
