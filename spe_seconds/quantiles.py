"""Daily 09:30 Beijing quantile comparison, separate from the hourly experiment."""
from datetime import datetime, timedelta, timezone
import time
import numpy as np
import pandas as pd

from .replay import Account, CAP, PAIRS, BBO, load
from .state import atomic_path

DAY=86400
RESET=5400  # UTC 01:30
BJ=timezone(timedelta(hours=8))
STEP=.05  # 0.5 bps in the screener's per-mille units


class InventoryAccount(Account):
    def __init__(self,asset,model):
        super().__init__(asset,model)
        self.steps=0

    def step(self,a,b,s,lo,hi,ts=None,ab=None,aa=None,bb=None,ba=None):
        shift=STEP*self.steps
        super().step(a,b,s,lo+shift,hi+shift,ts,ab,aa,bb,ba)

    def fill(self,sign,qty,fill_a,fill_b,mid_a,mid_b):
        if not qty:
            return
        super().fill(sign,qty,fill_a,fill_b,mid_a,mid_b)
        value=self.q*(mid_b if self.gold else max(mid_a,mid_b))
        lower=CAP*(.2 if self.gold else -.8)
        if value>CAP*.8+1e-8:
            self.steps=max(0,self.steps+sign)
        elif value<lower-1e-8:
            self.steps=min(0,self.steps+sign)
        else:
            self.steps=0


def stamp(t):
    return datetime.fromtimestamp(int(t),BJ).isoformat()


def simulate(df,asset,end):
    end=min(int(end),int(df.index[-1])+1)
    first=(int(df.index[0])-RESET)//DAY*DAY+RESET+DAY
    quotes=df.loc[df.valid,["a_mid","b_mid","spread",*BBO]].dropna()
    books={(n,m):InventoryAccount(asset,m) for n in range(1,11) for m in ("B","A")}
    rows=[]
    for start in range(first,end,DAY):
        stop=min(start+DAY,end)
        lookback=max(start-3*DAY,int(df.index[0]))
        left,split,right=quotes.index.searchsorted([lookback,start,stop])
        if right==split or split==left:
            continue
        past=quotes.spread.iloc[left:split].to_numpy()
        low,high=np.quantile(past,[np.arange(1,11)/100,1-np.arange(1,11)/100])
        values=list(quotes.iloc[split:right].itertuples(index=True,name=None))
        for (n,model),book in books.items():
            lo,hi=float(low[n-1]),float(high[n-1])
            # Replace old unfilled orders, never reset inventory or its cost.
            book.pending=None
            prior=book.gross-book.fees
            for ts,a,b,s,ab,aa,bb,ba in values:
                book.step(a,b,s,lo,hi,ts,ab,aa,bb,ba)
            state=book.result()
            rows.append(dict(asset=asset,model=model,n=n,band=f"P{n}/P{100-n}",
                start_bjt=stamp(start),end_bjt=stamp(stop),history_start_bjt=stamp(lookback),
                history_seconds=len(past),history_coverage=len(past)/(start-lookback),
                valid_seconds=len(values),elapsed=stop-start,partial=stop<start+DAY,
                low=lo,high=hi,end_shift_bps=book.steps*.5,day_net=state["net"]-prior,**state))
    return rows


def run(root,results):
    rows=[]
    now=int(time.time())
    for asset in PAIRS:
        df=load(root,asset)
        data=[] if df is None or df.empty else simulate(df,asset,now)
        if not data:
            print(asset,"等待北京时间 09:30 前后的有效行情")
            continue
        last=data[-1]
        print(asset,data[0]["start_bjt"],"→",last["end_bjt"],
              "最新形成样本",last["history_seconds"],"秒",
              f"覆盖 {last['history_coverage']:.2%}", "末日未结束" if last["partial"] else "")
        rows.extend(data)
    if not rows:
        return
    daily=pd.DataFrame(rows)
    keys=["asset","model","n"]
    final=daily.groupby(keys).tail(1).copy()
    grouped=daily.groupby(keys)
    final["start_bjt"]=grouped.start_bjt.transform("first")
    final["valid_seconds"]=grouped.valid_seconds.transform("sum")
    final["elapsed"]=(pd.to_datetime(final.end_bjt)-pd.to_datetime(final.start_bjt)).dt.total_seconds()
    final["coverage"]=final.valid_seconds/final.elapsed
    final["rank"]=final.net.where(final.batches>0).groupby([final.asset,final.model]).rank(method="min",ascending=False)
    final=final.sort_values(["asset","model","rank","n"],ascending=[True,False,True,True])
    for name,frame in (("daily",daily),("summary",final)):
        with atomic_path(results/"quantiles"/(name+".csv")) as tmp:
            frame.to_csv(tmp,index=False,encoding="utf-8-sig")
    table=final[["asset","model","band","low","high","net","drawdown","batches","coverage","rank"]].copy()
    table.columns=["标的","撮合","分位","下轨‰","上轨‰","净收益U","回撤U","批次","覆盖","排名"]
    with pd.option_context("display.unicode.east_asian_width",True):
        print(table.to_string(index=False,na_rep="—",float_format=lambda v:f"{v:.4f}",formatters={"覆盖":"{:.1%}".format,"排名":"{:.0f}".format}))
