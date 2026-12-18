"""Hourly walk-forward mid-price proxy, one matched batch per valid second."""
import time
from datetime import datetime, UTC
import numpy as np
import pandas as pd
from .collector import PAIRS
from .reprice import recalc
from .state import atomic_path

H=3600
WINDOWS=(3,8,24)
CAP=10000.
CLIP=100.


def load(root,asset):
    files=sorted((root/asset).glob("*/*.parquet"))
    if not files:
        return None
    def read(p):
        part=pd.read_parquet(p)
        if "policy" not in part or part.policy.isna().any():
            part=recalc(part)
        return part[["ts_ms","a_mid","b_mid","spread","valid"]]
    df=pd.concat([read(p) for p in files])
    df=df.sort_values("ts_ms")
    df.index=(df.ts_ms//1000).astype("int64")
    return df[~df.index.duplicated(keep="last")]


def bands(df,end,hours):
    start=end-hours*H
    if start<df.index[0]:
        return None
    block=df.iloc[df.index.searchsorted(start):df.index.searchsorted(end)]
    if len(np.unique(block.index[block.valid]//H))<hours:
        return None
    values=block.spread.where(block.valid).dropna()
    if values.empty:
        return None
    lo,hi=np.quantile(values,[.05,.95])
    return float(lo),float(hi),len(values)/(hours*H)


class Account:
    def __init__(self,asset,filtered):
        self.gold=asset=="XAU"
        self.filtered=filtered
        self.fee_b=.0007 if self.gold else 0.
        self.q=self.initial=None
        self.gross=self.fees=self.peak=self.dd=self.static=0.
        self.count=self.blocked=self.held=0

    def step(self,a,b,s,lo,hi):
        # q > 0 means short Binance, long Hyper. Identical underlying quantities.
        if self.q is None:
            self.q=self.initial=CAP*.5/b if self.gold else 0.
            self.start=self.last=b-a
        self.gross+=self.q*((b-a)-self.last)
        self.last=b-a
        self.static=self.initial*(self.last-self.start)
        sign=0 if hi<=lo else 1 if s>=hi else -1 if s<=lo else 0
        if sign:
            price=max(a,b)
            units=CLIP/price
            if self.filtered and (hi-lo)*10<=2*(1e-4+self.fee_b)*1e4:
                units=min(units,max(0.,-sign*self.q))
            if self.gold and sign<0:
                units=min(units,self.q)
            if self.q*sign>=0 and (abs(self.q)+units)*price>CAP+1e-8:
                units=0.
                self.blocked+=1
            if units>1e-12:
                self.q+=sign*units
                self.fees+=units*(a*.0001+b*self.fee_b)
                self.count+=1
        self.held+=int(abs(self.q)>1e-10)
        net=self.gross-self.fees
        self.peak=max(self.peak,net)
        self.dd=max(self.dd,self.peak-net)

    def result(self):
        net=self.gross-self.fees
        return dict(gross=self.gross,fees=self.fees,net=net,return_pct=100*net/(2*CAP),
                    static=self.static,incremental=net-self.static,drawdown=self.dd,
                    batches=self.count,blocked=self.blocked,held_valid_seconds=self.held,final_qty=self.q)


def compare(df,asset,end):
    first=((df.index[0]+H-1)//H+24)*H
    accounts={(w,f):Account(asset,f) for w in WINDOWS for f in (False,True)}
    rows=[]
    for hour in range(first,end-H+1,H):
        levels={w:bands(df,hour,w) for w in WINDOWS}
        part=df.iloc[df.index.searchsorted(hour):df.index.searchsorted(hour+H)]
        prices=part.loc[part.valid,["a_mid","b_mid","spread"]].dropna().to_numpy(float)
        if not len(prices) or not all(levels.values()):
            if rows:
                raise ValueError(f"{asset} 出现整小时断流，停止排名")
            continue
        for (w,f),book in accounts.items():
            lo,hi,coverage=levels[w]
            for a,b,s in prices:
                book.step(a,b,s,lo,hi)
            rows.append(dict(asset=asset,hour_utc=datetime.fromtimestamp(hour,UTC).isoformat(),
                             window=w,filter_cost=f,p5=lo,p95=hi,history_coverage=coverage,
                             valid_seconds=len(prices),**book.result()))
    return rows


def run(root,results,action):
    rows=[]
    for asset in PAIRS:
        df=load(root,asset)
        if df is None:
            print(asset,"等待采集")
            continue
        end=min(int(time.time()),int(df.index[-1])+1)//H*H
        print(asset,"采集秒数",len(df),"有效秒数",int(df.valid.sum()),"最近落盘",datetime.fromtimestamp(df.index[-1],UTC))
        if action=="params":
            for w in WINDOWS:
                b=bands(df,end,w)
                print(w,"h",f"P5 {b[0]:+.5f}  P95 {b[1]:+.5f} ‰  覆盖 {b[2]:.1%}" if b else "等待完整形成期")
        else:
            try:
                data=compare(df,asset,end)
            except ValueError as exc:
                print(exc)
                continue
            if not data:
                print("等待共同 24h 历史和首个完整回测小时")
            rows.extend(data)
    if rows:
        frame=pd.DataFrame(rows)
        final=frame.groupby(["asset","filter_cost","window"]).tail(1).copy()
        final["rank"]=final.groupby(["asset","filter_cost"]).net.rank(method="min",ascending=False)
        for name,table in [("hourly",frame),("summary",final)]:
            with atomic_path(results/(name+".csv")) as p:
                table.to_csv(p,index=False,encoding="utf-8-sig")
        print(final[["asset","filter_cost","window","net","fees","drawdown","batches","rank"]].to_string(index=False))
