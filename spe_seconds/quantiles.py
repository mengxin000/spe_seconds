"""Daily 09:30 Beijing quantile comparison, separate from the hourly experiment."""
from datetime import datetime, timedelta, timezone
import time
import numpy as np
import pandas as pd

from .replay import Account, CAP, CLIP, PAIRS, BBO, load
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


def exposure(times,usage,spot=None):
    heavy=usage>.8
    full=usage>1-CLIP/CAP+1e-12
    if spot is not None:
        heavy=(spot>.8)|(spot<.2)
        usage=spot
    idx=times[heavy]
    longest=0
    if idx.size:
        breaks=np.flatnonzero(np.diff(idx)!=1)+1
        longest=int(np.diff(np.r_[0,breaks,idx.size]).max())
    return dict(day_avg_position_pct=100*usage.mean(),day_heavy_seconds=int(heavy.sum()),
                day_full_seconds=int(full.sum()),day_longest_heavy_seconds=longest)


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
        block=quotes.iloc[split:right]
        values=list(block.itertuples(index=True,name=None))
        prices=np.maximum(block.a_mid.to_numpy(),block.b_mid.to_numpy())
        quantities=np.empty(len(values))
        equity=np.empty(len(values)+1)
        for (n,model),book in books.items():
            lo,hi=float(low[n-1]),float(high[n-1])
            # Replace old unfilled orders, never reset inventory or its cost.
            book.pending=None
            prior=book.result()
            equity[0]=prior["net"]
            for i,(ts,a,b,s,ab,aa,bb,ba) in enumerate(values):
                book.step(a,b,s,lo,hi,ts,ab,aa,bb,ba)
                quantities[i]=book.q
                equity[i+1]=book.gross-book.fees
            state=book.result()
            usage=np.abs(quantities)*prices/CAP
            spot=quantities*block.b_mid.to_numpy()/CAP if book.gold else None
            metrics=exposure(block.index.to_numpy(),usage,spot)
            for field in ("gross","net","fees","batches","blocked","static","incremental"):
                metrics["day_"+field]=state[field]-prior[field]
            metrics["day_drawdown"]=float((np.maximum.accumulate(equity)-equity).max())
            rows.append(dict(asset=asset,model=model,n=n,band=f"P{n}/P{100-n}",
                start_bjt=stamp(start),end_bjt=stamp(stop),history_start_bjt=stamp(lookback),
                history_seconds=len(past),history_coverage=len(past)/(start-lookback),
                valid_seconds=len(values),elapsed=stop-start,partial=stop<start+DAY,
                low=lo,high=hi,end_shift_bps=book.steps*.5,**metrics,**state))
    return rows


def tables(rows):
    daily=pd.DataFrame(rows)
    keys=["asset","model","n"]
    groups=[daily[k] for k in ("asset","model","start_bjt")]
    daily["day_rank"]=daily.day_net.where(daily.day_batches>0).groupby(groups).rank(method="min",ascending=False)
    daily["day_vs_p5"]=daily.day_net-daily.day_net.where(daily.n==5).groupby(groups).transform("first")
    daily["day_coverage"]=daily.valid_seconds/daily.elapsed
    for kind in ("heavy","full"):
        daily["day_"+kind+"_pct"]=100*daily["day_"+kind+"_seconds"]/daily.valid_seconds
    grouped=daily.groupby(keys)
    final=grouped.tail(1).copy()
    final["start_bjt"]=grouped.start_bjt.transform("first")
    final["valid_seconds"]=grouped.valid_seconds.transform("sum")
    final["elapsed"]=(pd.to_datetime(final.end_bjt)-pd.to_datetime(final.start_bjt)).dt.total_seconds()
    final["coverage"]=final.valid_seconds/final.elapsed
    by_key=[daily[k] for k in keys]
    total=(daily.day_avg_position_pct*daily.valid_seconds).groupby(by_key).transform("sum")
    final["avg_position_pct"]=total/final.valid_seconds
    for kind in ("heavy","full"):
        final[kind+"_pct"]=100*grouped["day_"+kind+"_seconds"].transform("sum")/final.valid_seconds
    closed=daily.day_incremental.where(~daily.partial)
    final["closed_days"]=closed.groupby(by_key).transform("count")
    final["winning_days"]=(closed>0).groupby(by_key).transform("sum")
    final["worst_day_incremental"]=closed.groupby(by_key).transform("min")
    final["vs_p5"]=grouped.day_vs_p5.transform("sum")
    final["rank"]=final.net.where(final.batches>0).groupby([final.asset,final.model]).rank(method="min",ascending=False)
    final=final.sort_values(["asset","model","rank","n"],ascending=[True,False,True,True])
    return daily,final.drop(columns=[k for k in final if k.startswith("day_") and k!="day_net"])


def publish(dest,daily,final):
    for name,frame in (("daily",daily),("summary",final)):
        with atomic_path(dest/(name+".csv")) as tmp:
            frame.to_csv(tmp,index=False,encoding="utf-8-sig")
    for (start,asset),frame in daily.loc[~daily.partial].groupby(["start_bjt","asset"]):
        path=dest/"snapshots"/start[:10]/(asset+".csv")
        if not path.exists():
            with atomic_path(path) as tmp:
                frame.to_csv(tmp,index=False,encoding="utf-8-sig")
            print("已归档",path)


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
    daily,final=tables(rows)
    publish(results/"quantiles",daily,final)
    print("累计结果（含未结束日）  胜/完 = 策略增量为正天数 / 已结束天数")
    final["wins"]=final.winning_days.astype(str)+"/"+final.closed_days.astype(str)
    table=final[["asset","model","band","low","high","net","incremental","vs_p5","drawdown",
                 "batches","avg_position_pct","heavy_pct","full_pct","wins","coverage","rank"]].copy()
    table.columns=["标的","撮合","分位","下轨‰","上轨‰","净收益U","增量U","比P5多U","回撤U","批次",
                   "均仓%","重仓%","满仓%","胜/完","覆盖","排名"]
    formats={"覆盖":"{:.1%}".format,"排名":"{:.0f}".format,"下轨‰":"{:.4f}".format,"上轨‰":"{:.4f}".format}
    with pd.option_context("display.unicode.east_asian_width",True):
        print(table.to_string(index=False,na_rep="—",float_format=lambda v:f"{v:.2f}",formatters=formats))


def watch(root,results):
    while True:
        now=time.time()
        next_run=((now-RESET-30)//DAY+1)*DAY+RESET+30
        try:
            run(root,results)
        except (OSError,ValueError,RuntimeError) as exc:
            print("回测失败，60 秒后重试",exc,flush=True)
            time.sleep(60)
            continue
        print("下次回测",stamp(next_run),flush=True)
        time.sleep(max(1,next_run-time.time()))
