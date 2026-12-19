"""Daily Model B strategy comparison on shared formation and replay intervals."""
import time

import pandas as pd

from .quantiles import STRATEGIES, simulate, tables
from .replay import DEPTH_RATIO, PAIRS, load
from .state import atomic_path


def comparison_tables(rows):
    daily,summary=tables(rows)
    for frame,per_day in ((daily,True),(summary,False)):
        keys=["asset","model"]
        if per_day:
            keys.append("start_bjt")
            frame["gate_pass_count"]=frame.gate_pass.astype(int)
            frame["total_days"]=1
        prefix="day_" if per_day else ""
        profit=frame[prefix+"incremental"]
        baseline=profit.where((frame.strategy=="S1_band") & (frame.n==5))
        frame["vs_s1_p5"]=profit-baseline.groupby([frame[key] for key in keys]).transform("first")
        frame["capital_efficiency"]=profit/frame[prefix+"avg_position_pct"].clip(lower=1e-6)
        frame["gate_pass_days"]=frame.gate_pass_count.astype(str)+"/"+frame.total_days.astype(str)
        if per_day:
            frame["wins"]=(profit>0).astype(int).astype(str)+"/1"
            frame.loc[frame.partial,"wins"]="0/0"
        else:
            frame["wins"]=frame.winning_days.astype(str)+"/"+frame.closed_days.astype(str)
    return daily,summary


def selections(summary):
    best=[]
    fixed=[]
    for asset in PAIRS:
        for strategy in STRATEGIES:
            group=summary.loc[(summary.asset==asset)&(summary.strategy==strategy)]
            missing=dict(asset=asset,strategy=strategy,band="—")
            if group.empty:
                fixed.append(missing)
                best.append(missing)
                continue
            fixed.append(group.loc[group.n==5].iloc[0].to_dict())
            enabled=group.loc[group.gate_pass_count>0]
            if enabled.empty:
                best.append(dict(missing,gate_pass_days=group.iloc[0].gate_pass_days))
            else:
                best.append(enabled.loc[enabled.incremental.idxmax()].to_dict())
    return pd.DataFrame(best),pd.DataFrame(fixed)


def display(summary):
    fields=["asset","strategy","band","incremental","vs_s1_p5","drawdown","batches",
            "heavy_pct","full_pct","gate_pass_days","wins","coverage"]
    titles=["最优档位（按增量U，含未结束日）","P5/P95 同档横评"]
    for title,frame in zip(titles,selections(summary)):
        table=frame.reindex(columns=fields)
        table.columns=["标的","策略","分位","增量U","比基准U","回撤U","批次","重仓%","满仓%","过门控","胜/完","覆盖"]
        print(title)
        with pd.option_context("display.unicode.east_asian_width",True):
            print(table.to_string(index=False,na_rep="—",float_format="{:.2f}".format,
                                  formatters={"批次":"{:.0f}".format,"覆盖":"{:.1%}".format}))


def run(root,results,depth_ratio=DEPTH_RATIO,widths=None):
    rows=[]
    end=int(time.time())
    for asset in PAIRS:
        frame=load(root,asset)
        if frame is not None and not frame.empty:
            rows.extend(simulate(frame,asset,end,STRATEGIES,depth_ratio=depth_ratio,widths=widths))
    if not rows:
        print("等待北京时间 09:30 前后的有效行情")
        return
    daily,summary=comparison_tables(rows)
    for name,frame in (("daily",daily),("summary",summary)):
        with atomic_path(results/"strategy_compare"/(name+".csv")) as tmp:
            frame.to_csv(tmp,index=False,encoding="utf-8-sig")
    display(summary)
