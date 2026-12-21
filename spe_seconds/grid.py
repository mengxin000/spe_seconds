"""Fixed-width inventory grid using paired Binance maker quotes."""
from functools import partial
from math import ceil, floor, isfinite
from pathlib import Path
import time
import tomllib

import pandas as pd

from .quantiles import simulate, tables
from .replay import Account, CAP, PAIRS, load, round_trip_permille
from .state import atomic_path


def gap_setting(settings,scope):
    if "profit_bps" in settings and "gap_permille" in settings:
        raise ValueError(f"{scope} 的 profit_bps 和 gap_permille 只能选一个")
    for name,limit in (("profit_bps",10000),("gap_permille",1000)):
        if name in settings:
            value=settings[name]
            if type(value) not in (float,int) or not 0<value<limit:
                raise ValueError(f"{scope} 的 {name} 必须在 (0, {limit}) 内")
            return name,value


def read_config(path):
    with path.open("rb") as stream:
        settings=tomllib.load(stream)
    unknown=set(settings)-{"profit_bps","gap_permille","depth_ratio",*PAIRS}
    if unknown:
        raise ValueError(f"未知配置项 {sorted(unknown)}")
    ratio=settings.get("depth_ratio",1.)
    if type(ratio) not in (float,int) or not 0<ratio<=1:
        raise ValueError("depth_ratio 应在 (0, 1] 内")
    default=gap_setting(settings,"全局") or ("profit_bps",5.)
    options={}
    for asset in PAIRS:
        local=settings.get(asset,{})
        if not isinstance(local,dict) or set(local)-{"tick_size","gap_permille","profit_bps"}:
            raise ValueError(f"{asset} 仅支持 tick_size、profit_bps 和 gap_permille")
        mode,value=gap_setting(local,asset) or default
        gap=round_trip_permille(asset)+value/10 if mode=="profit_bps" else value
        tick=local.get("tick_size")
        if type(gap) not in (float,int) or not 0<gap<1000:
            raise ValueError(f"{asset} 的 gap_permille 应在 (0, 1000) 内")
        if type(tick) not in (float,int) or not isfinite(tick) or tick<=0:
            raise ValueError(f"{asset} 需要正数 tick_size")
        options[asset]=dict(gap=gap,tick=tick,depth_ratio=ratio)
    return options


class GridAccount(Account):
    def __init__(self,asset,gap,tick,depth_ratio=1.):
        super().__init__(asset,"B",depth_ratio)
        self.target=gap
        self.half=gap/2
        self.tick=tick

    def gate(self,width):
        return width>self.target

    def configure(self,lo,hi):
        self.pending=None
        self.enabled=self.gate(hi-lo)
        self.base=min(hi-self.half,max(lo+self.half,self.mid_q)) if self.enabled else self.mid_q
        self.up=max(0.,hi-self.half-self.base) if self.enabled else 0.
        self.down=max(0.,self.base-lo-self.half) if self.enabled else 0.
        self.center=self.base

    def limits(self,ab,aa,bb,ba):
        upper=self.center+self.half
        lower=self.center-self.half
        if upper>=1000:
            raise ValueError("目标上轨超出可报价范围")
        sell=ceil(ba/(1-upper/1000)/self.tick-1e-9)*self.tick
        buy=floor(bb/(1-lower/1000)/self.tick+1e-9)*self.tick
        return (aa if sell<=ab else sell),(ab if buy>=aa else buy)

    def step(self,a,b,s,lo,hi,ts,ab,aa,bb,ba,a_bid_qty,a_ask_qty,b_bid_qty,b_ask_qty):
        self.mark(a,b)
        if self.pending and ts==self.pending[0]+1:
            _,sell,sell_qty,buy,buy_qty=self.pending
            if sell_qty and ab>=sell-1e-12:
                qty=self.constrain(1,sell_qty,sell,ba,not self.enabled,b_ask_qty)
                self.fill(1,qty,sell,ba,a,b)
            elif buy_qty and aa<=buy+1e-12:
                qty=self.constrain(-1,buy_qty,buy,bb,not self.enabled,b_bid_qty)
                self.fill(-1,qty,buy,bb,a,b)
        self.pending=None
        position=2*self.q*b/CAP-1 if self.gold else self.q*max(a,b)/CAP
        position=min(1.,max(-1.,position))
        self.center=self.base+position*(self.up if position>=0 else self.down)
        if ab<aa and (self.enabled or abs(self.q_dev)>1e-10):
            sell,buy=self.limits(ab,aa,bb,ba)
            sell_qty=self.size(1,sell,ba,not self.enabled,b_ask_qty)
            buy_qty=self.size(-1,buy,bb,not self.enabled,b_bid_qty) if buy>0 else 0.
            self.pending=(ts,sell,sell_qty,buy,buy_qty)
        self.record_equity()


def run(root,results,config=Path("grid.toml")):
    options=read_config(config)
    end=int(time.time())
    rows=[]
    for asset,params in options.items():
        fee=round_trip_permille(asset)
        print(f"{asset}  回放十档  往返费 {fee*10:g} + 目标 {10*(params['gap']-fee):g} bps"
              f"  总间距 {params['gap']:g}‰",flush=True)
        frame=load(root,asset)
        if frame is not None and not frame.empty:
            factory=partial(GridAccount,asset,**params)
            rows.extend(simulate(frame,asset,end,grid_factory=factory,depth_ratio=params["depth_ratio"]))
    if not rows:
        print("等待北京时间 09:30 前后的有效行情")
        return
    daily,summary=tables(rows)
    summary["days"]=summary.gate_pass_count.astype(str)+"/"+summary.total_days.astype(str)
    for name,frame in (("daily",daily),("summary",summary)):
        frame["band_width"]=frame.high-frame.low
        frame["fee_bps"]=frame.asset.map(round_trip_permille)*10
        frame["profit_bps"]=frame.target*10-frame.fee_bps
        with atomic_path(results/"grid"/(name+".csv")) as tmp:
            frame.to_csv(tmp,index=False,encoding="utf-8-sig")
    table=summary[["asset","band","low","high","band_width","target","incremental",
                   "vs_p5","drawdown","batches","heavy_pct","days","coverage","rank"]].copy()
    table.columns=["标的","分位","下分位‰","上分位‰","宽度‰","间距‰","增量U","比P5多U","回撤U","批次","重仓%","准入天","覆盖","排名"]
    print("最新日分位区间与累计回测（含未结束日），宽度大于间距才允许加仓")
    with pd.option_context("display.unicode.east_asian_width",True):
        print(table.to_string(index=False,na_rep="—",float_format="{:.2f}".format,
                              formatters={"覆盖":"{:.1%}".format,"排名":"{:.0f}".format,
                                          "下分位‰":"{:.3f}".format,"上分位‰":"{:.3f}".format,
                                          "宽度‰":"{:.3f}".format}))
