"""Hourly walk-forward Maker/Taker and Mid proxies, one matched batch per valid second."""
import time
from math import isfinite
from datetime import datetime, UTC
import numpy as np
import pandas as pd
from .collector import PAIRS
from .reprice import recalc
from .state import atomic_path

H=3600
WINDOWS=(3,8,24,72)
BBO=["a_bid","a_ask","b_bid","b_ask"]
DEPTH=[name+"_qty" for name in BBO]
DEPTH_RATIO=1.0
FEE_A=.0001
CAP=10000.
CLIP=100.


def hyper_fee(asset):
    return .0007 if asset=="XAU" else 0.


def round_trip_permille(asset):
    return 2000.*(FEE_A+hyper_fee(asset))


def load(root,asset):
    files=sorted((root/asset).glob("*/*.parquet"))
    if not files:
        return None
    def read(p):
        part=pd.read_parquet(p)
        if "policy" not in part or part.policy.isna().any():
            part=recalc(part)
        return part[["ts_ms","a_mid","b_mid","spread","valid",*BBO,*DEPTH]]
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


def quotes_for_replay(frame):
    fields=["a_mid","b_mid","spread",*BBO]
    quotes=frame.loc[frame.valid].reindex(columns=[*fields,*DEPTH]).dropna(subset=fields)
    quotes[DEPTH]=quotes[DEPTH].fillna(0.)
    return quotes


class Account:
    def __init__(self,asset,model='A',depth_ratio=DEPTH_RATIO):
        if not 0<depth_ratio<=1:
            raise ValueError("depth_ratio 必须在 (0,1] 内")
        self.depth_ratio=depth_ratio
        self.model=model
        self.pending=None
        self.gold=asset=="XAU"
        self.fee_b=hyper_fee(asset)
        self.q=self.initial=None
        self.gross=self.fees=self.peak=self.dd=self.static=0.
        self.count=self.blocked=self.held=0
        self.avg_s=0.
        self.fee_width=round_trip_permille(asset)
        self.reductions=self.below_fee=0

    @property
    def q_dev(self):
        return self.q-self.initial if self.gold else self.q

    def signal(self,spread,lo,hi,mid_a,mid_b):
        return (0 if hi<=lo else 1 if spread>=hi else -1 if spread<=lo else 0),False

    def mark(self,a,b):
        # q > 0 means short Binance, long Hyper. Identical underlying quantities.
        if self.q is None:
            self.q=self.initial=CAP*.5/b if self.gold else 0.
            self.start=self.last=b-a
        self.gross+=self.q*((b-a)-self.last)
        self.last=b-a
        self.static=self.initial*(self.last-self.start)

    def step(self,a,b,s,lo,hi,ts=None,ab=None,aa=None,bb=None,ba=None,
             a_bid_qty=0.,a_ask_qty=0.,b_bid_qty=0.,b_ask_qty=0.):
        self.mark(a,b)
        sign,close_only=self.signal(s,lo,hi,a,b)
        if self.model=="B":
            if self.pending:
                prev,direction,limit,qty,was_close=self.pending
                self.pending=None
                if ts==prev+1:
                    # A resting order can be hit before we can cancel at this snapshot.
                    if (ab>=limit if direction>0 else aa<=limit):
                        hedge=ba if direction>0 else bb
                        depth=b_ask_qty if direction>0 else b_bid_qty
                        qty=self.constrain(direction,qty,limit,hedge,was_close,depth)
                        if qty:
                            self.fill(direction,qty,limit,hedge,a,b)
                        sign=0
                    elif sign==direction:
                        close_only=was_close or close_only
                        behind=limit>aa if direction>0 else limit<ab
                        if not behind:
                            if close_only:
                                qty=min(qty,abs(self.q_dev))
                            if qty>1e-12:
                                self.pending=(ts,direction,limit,qty,close_only)
                            sign=0
            if sign:
                limit=aa if sign>0 else ab
                qty=self.size(sign,limit,ba if sign>0 else bb,close_only,
                              b_ask_qty if sign>0 else b_bid_qty)
                if qty:
                    self.pending=(ts,sign,limit,qty,close_only)
        elif sign:
            self.fill(sign,self.size(sign,a,b,close_only),a,b,a,b)
        self.record_equity()

    def record_equity(self):
        self.held+=int(abs(self.q)>1e-10)
        net=self.gross-self.fees
        self.peak=max(self.peak,net)
        self.dd=max(self.dd,self.peak-net)

    def size(self,sign,a,b,close_only=False,depth=None):
        return self.constrain(sign,CLIP/max(a,b),a,b,close_only,depth)

    def constrain(self,sign,qty,price_a,price_b,close_only,depth):
        if depth is not None:
            if not isfinite(depth) or depth<=0:
                return 0.
            qty=min(qty,depth*self.depth_ratio)
        if close_only:
            if self.q_dev*sign>=-1e-10:
                return 0.
            qty=min(qty,abs(self.q_dev))
        if self.gold and sign<0:
            qty=min(qty,self.q)
        if self.q*sign>=0 and (abs(self.q)+qty)*max(price_a,price_b)>CAP+1e-8:
            self.blocked+=1
            return 0.
        return qty if qty>1e-12 else 0.

    def fill(self,sign,qty,fill_a,fill_b,mid_a,mid_b):
        if not isfinite(qty) or qty<=1e-12:
            return
        previous=self.q_dev
        fill_s=1000.*(1.-fill_b/fill_a)
        if sign*previous < -1e-10:
            width=sign*(fill_s-self.avg_s)
            self.reductions+=1
            self.below_fee+=int(width<self.fee_width-1e-10)
        # Mark the newly filled position to the same mids used for existing inventory.
        self.gross+=sign*qty*((mid_b-mid_a)-(fill_b-fill_a))
        self.q+=sign*qty
        if abs(self.q_dev)<=1e-10:
            self.avg_s=0.
        elif abs(previous)<=1e-10 or previous*self.q_dev<0:
            self.avg_s=fill_s
        elif previous*sign>0:
            self.avg_s=(abs(previous)*self.avg_s+qty*fill_s)/(abs(previous)+qty)
        self.fees+=qty*(fill_a*FEE_A+fill_b*self.fee_b)
        self.count+=1

    def result(self):
        net=self.gross-self.fees
        return dict(gross=self.gross,fees=self.fees,net=net,return_pct=100*net/(2*CAP),
                    static=self.static,incremental=net-self.static,drawdown=self.dd,
                    batches=self.count,blocked=self.blocked,held_valid_seconds=self.held,final_qty=self.q)


def compare(df,asset,end,max_window=72):
    """Use the latest uninterrupted hourly block and a shared account start."""
    if df.empty:
        return []
    end=min(int(end),int(df.index[-1])+1)//H*H
    first=((int(df.index[0])+H-1)//H)*H
    observed=set(df.index[(df.index<end)&df.valid]//H)
    for hour in range(end-H,first-H,-H):
        if hour//H not in observed:
            first=hour+H
            break
    windows=tuple(w for w in WINDOWS if w<=max_window and first+(w+1)*H<=end)
    if not windows:
        return []
    start=first+max(windows)*H
    accounts={(window,"B"):Account(asset,"B") for window in windows}
    rows=[]
    for hour in range(start,end,H):
        levels={w:bands(df,hour,w) for w in windows}
        part=df.iloc[df.index.searchsorted(hour):df.index.searchsorted(hour+H)]
        quotes=quotes_for_replay(part)
        prices=list(quotes.itertuples(index=True,name=None))
        if not len(prices) or not all(levels.values()):
            raise ValueError(f"{asset} 无法形成共同回测区间")
        for (w,f),book in accounts.items():
            lo,hi,coverage=levels[w]
            for tick in prices:
                book.step(*tick[1:4],lo,hi,tick[0],*tick[4:])
            rows.append(dict(asset=asset,hour_utc=datetime.fromtimestamp(hour,UTC).isoformat(),
                             start_utc=datetime.fromtimestamp(start,UTC).isoformat(),
                             end_utc=datetime.fromtimestamp(hour+H,UTC).isoformat(),
                             hours=(hour+H-start)//H,group="+".join(map(str,windows)),
                             window=w,model=f,p5=lo,p95=hi,history_coverage=coverage,
                             valid_seconds=len(prices),**book.result()))
    return rows


def run(root,results,action,max_window=72):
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
                data=compare(df,asset,end,max_window)
            except ValueError as exc:
                print(exc)
                continue
            if not data:
                print("等待连续 3h 形成期和首个完整回测小时")
            else:
                last=data[-1]
                print(f"{asset}  窗口 {last['group']}h  共同回测 {last['hours']}h  {last['start_utc']} → {last['end_utc']}")
            rows.extend(data)
    if rows:
        frame=pd.DataFrame(rows)
        keys=["asset","model","window"]
        final=frame.groupby(keys).tail(1).copy()
        final["coverage"]=frame.groupby(keys).valid_seconds.transform("mean").loc[final.index]/H
        groups=final.net.where(final.batches>0).groupby([final.asset,final.model])
        final["rank"]=groups.rank(method="min",ascending=False).where(groups.transform("count")>1)
        final=final.sort_values(["asset","model","rank","window"],ascending=[True,False,True,True])
        for name,table in [("hourly",frame),("summary",final)]:
            with atomic_path(results/(name+".csv")) as p:
                table.to_csv(p,index=False,encoding="utf-8-sig")
        display=final[["asset","model","window","net","fees","drawdown","batches","coverage","rank"]].copy()
        display["model"]=display.model.map({"B":"B 挂单","A":"A 中间价"})
        display.columns=["标的","策略","窗口h","净收益U","手续费U","最大回撤U","批次","覆盖率","排名"]
        with pd.option_context("display.unicode.east_asian_width",True):
            print(display.to_string(index=False,na_rep="—",formatters={"覆盖率":"{:.2%}".format}))
