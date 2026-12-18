"""Read-only paired BBO sampling. Server events never substitute for receipt time."""
import json
import math
import os
import threading
import time
from datetime import datetime, UTC
from pathlib import Path

import pandas as pd
import requests
import websocket

from .state import atomic_path, worker_lock, write_json

PAIRS={"XAU":"@182","UNITREE":"xyz:UNITREE","KORU":"xyz:KORU"}
BIN={asset+"USDT":asset for asset in PAIRS}
HL={symbol:asset for asset,symbol in PAIRS.items()}
URLS={"a":"wss://fstream.binance.com/public/stream?streams="+"/".join(k.lower()+"@bookTicker" for k in BIN),
      "b":"wss://api.hyperliquid.xyz/ws"}


def verify():
    def info(**body):
        r=requests.post("https://api.hyperliquid.xyz/info",json=body,timeout=12)
        r.raise_for_status()
        return r.json()
    symbols=requests.get("https://fapi.binance.com/fapi/v1/exchangeInfo",timeout=12).json()["symbols"]
    active={s["symbol"] for s in symbols if s["status"]=="TRADING" and s["contractType"].endswith("PERPETUAL")
            and s["baseAsset"]+"USDT"==s["symbol"] and s["quoteAsset"]=="USDT"}
    xyz={r["name"] for r in info(type="meta",dex="xyz")["universe"] if not r.get("isDelisted")}
    spot=info(type="spotMeta")
    names={r["index"]:r["name"] for r in spot["tokens"]}
    books={r["name"]:[names[i] for i in r["tokens"]] for r in spot["universe"]}
    if not set(BIN)<=active or not (set(HL)-{"@182"})<=xyz or books.get("@182")!=["XAUT0","USDC"]:
        raise ValueError("交易标的身份或状态异常，请核查交易所元数据")


def decode(side,msg):
    if side=="a":
        r=msg.get("data",msg)
        if r.get("s") in BIN:
            return BIN[r["s"]],int(r["E"]),float(r["b"]),float(r["a"]),float(r["B"]),float(r["A"])
    elif msg.get("channel")=="bbo":
        r=msg["data"]
        if r["coin"] in HL:
            b,a=r["bbo"]
            if not b or not a:
                return HL[r["coin"]],int(r["time"]),0.,0.,0.,0.
            return HL[r["coin"]],int(r["time"]),float(b["px"]),float(a["px"]),float(b["sz"]),float(a["sz"])
    elif msg.get("channel")=="l2Book":
        r=msg["data"]
        if r["coin"] in HL:
            bids,asks=r["levels"]
            if not bids or not asks:
                return HL[r["coin"]],int(r["time"]),0.,0.,0.,0.
            b,a=bids[0],asks[0]
            return HL[r["coin"]],int(r["time"]),float(b["px"]),float(a["px"]),float(b["sz"]),float(a["sz"])
    if msg.get("channel")=="error" or "error" in msg or ("code" in msg and "msg" in msg):
        raise ValueError(str(msg)[:300])
    if msg.get("channel")=="subscriptionResponse" and msg["data"].get("method")=="unsubscribe":
        raise ConnectionError("subscription ended")


def stream(side,book,status,lock,stop):
    delay=1
    while not stop.is_set():
        ws=None
        try:
            ws=websocket.create_connection(URLS[side],timeout=10)
            if side=="b":
                for coin in HL:
                    for kind in ("bbo","l2Book"):
                        ws.send(json.dumps(dict(method="subscribe",subscription=dict(type=kind,coin=coin))))
            ws.settimeout(2)
            with lock:
                status[side]=dict(connected=True)
            next_ping=time.monotonic()
            pending=None
            while not stop.is_set():
                now=time.monotonic()
                if pending and now-next_ping>=0:
                    raise TimeoutError("WebSocket pong timeout")
                if now>=next_ping:
                    pending=str(time.monotonic_ns()).encode()
                    ws.ping(pending)
                    next_ping=now+10
                try:
                    opcode,payload=ws.recv_data(control_frame=True)
                except websocket.WebSocketTimeoutException:
                    continue
                if opcode==websocket.ABNF.OPCODE_PONG:
                    if payload==pending:
                        pending=None
                    continue
                if opcode==websocket.ABNF.OPCODE_PING:
                    continue
                if opcode==websocket.ABNF.OPCODE_CLOSE:
                    raise ConnectionError("WebSocket closed")
                msg=json.loads(payload)
                tick=decode(side,msg)
                if tick:
                    symbol,*quote=tick
                    with lock:
                        if (side,symbol) in book and book[side,symbol][1]>quote[0]:
                            continue
                        book[side,symbol]=(time.time_ns()//1000000,*quote)
                    delay=1
        except Exception as exc:
            with lock:
                status[side]=dict(connected=False,error=str(exc)[:240])
                for symbol in PAIRS:
                    book.pop((side,symbol),None)
            print(side,exc,flush=True)
        finally:
            if ws:
                ws.close(timeout=1)
        stop.wait(delay)
        delay=min(30,delay*2)


def snapshot(asset,ts,book,status):
    row=dict(ts_ms=ts,asset=asset,binance=asset+"USDT",hyper=PAIRS[asset],valid=True,policy="session")
    for side in "ab":
        recv,event,bid,ask,bq,aq=book.get((side,asset),(None,)*6)
        age=ts-recv if recv is not None else None
        online=status.get(side,{}).get("connected",False)
        row[side+"_online"]=online
        ok=(online and age is not None and age>=0 and event>0 and event<=ts+1000 and
            all(math.isfinite(v) and v>0 for v in (bid,ask,bq,aq)) and bid<=ask)
        row.update({side+"_"+key:v for key,v in dict(receive_ms=recv,event_ms=event,age_ms=age,
                   bid=bid,ask=ask,bid_qty=bq,ask_qty=aq,mid=(bid+ask)/2 if ok else None).items()})
        row["valid"] &= ok
    s=1000*(1-row["b_mid"]/row["a_mid"]) if row["valid"] else None
    row.update(spread=s,spread_bps=10*s if s is not None else None)
    return row


def flush(root,rows):
    if not rows:
        return
    stamp=datetime.fromtimestamp(rows[0]["ts_ms"]/1000,UTC)
    path=root/rows[0]["asset"]/stamp.strftime("%Y-%m-%d")/stamp.strftime("%H.parquet")
    frame=pd.DataFrame(rows)
    for k in frame:
        if k.endswith("_ms"):
            frame[k]=frame[k].astype("Int64")
        elif k not in ("asset","binance","hyper","valid","policy","a_online","b_online"):
            frame[k]=frame[k].astype(float)
    if path.exists():
        frame=pd.concat([pd.read_parquet(path),frame],ignore_index=True)
    frame=frame.drop_duplicates("ts_ms",keep="last").sort_values("ts_ms")
    with atomic_path(path) as tmp:
        frame.to_parquet(tmp,index=False,compression="zstd")
    rows.clear()


def collect(root,seconds=None):
    root=Path(root)
    with worker_lock(root/"_collector") as owned:
        if not owned:
            raise RuntimeError("秒级采集已经运行")
        verify()
        flag=root/"stop"
        flag.unlink(missing_ok=True)
        stop=threading.Event()
        book,status={},{}
        lock=threading.Lock()
        pending={k:[] for k in PAIRS}
        for side in "ab":
            threading.Thread(target=stream,args=(side,book,status,lock,stop),daemon=True).start()
        start=time.monotonic()
        last=0
        state=dict(pid=os.getpid(),policy="session",started=datetime.now(UTC).isoformat())
        try:
            while not flag.exists() and (seconds is None or time.monotonic()-start<seconds):
                due=max(last+1000,(time.time_ns()//1000000000+1)*1000)
                time.sleep(max(0,due/1000-time.time()))
                with lock:
                    ts=time.time_ns()//1000000
                    rows={k:snapshot(k,ts,book,status) for k in PAIRS}
                    state.update(routes=status.copy(),ts_ms=ts,latest=rows)
                last=ts//1000*1000
                for k,batch in pending.items():
                    if batch and batch[0]["ts_ms"]//3600000!=ts//3600000:
                        flush(root,batch)
                    batch.append(rows[k])
                    if len(batch)>=10 or last//1000%10==9:
                        flush(root,batch)
                write_json(root/"status.json",dict(state,running=True))
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            for batch in pending.values():
                flush(root,batch)
            state["routes"]={k:dict(connected=False) for k in URLS}
            write_json(root/"status.json",dict(state,running=False))
