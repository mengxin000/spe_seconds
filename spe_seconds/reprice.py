"""Reconstruct from each stored snapshot. Never forward-fill across rows."""
import numpy as np
import pandas as pd
from .collector import PAIRS
from .state import atomic_path


def recalc(df):
    df=df.copy()
    old=df.policy.isna() if "policy" in df else pd.Series(True,index=df.index)
    valid=pd.Series(True,index=df.index)
    for side in "ab":
        recv,event,bid,ask,bq,aq=[df[side+"_"+field].astype(float) for field in
                                  ("receive_ms","event_ms","bid","ask","bid_qty","ask_qty")]
        online=df[side+"_online"].eq(True) if side+"_online" in df else False
        good=(old|online)&(recv<=df.ts_ms)&(recv>0)&(event>0)&(event<=df.ts_ms+1000)&(bid<=ask)
        for value in (bid,ask,bq,aq):
            good &= np.isfinite(value)&(value>0)
        key=side+"_mid"
        df[key]=((bid+ask)/2).where(good)
        valid &= good
    df["legacy_inferred"]=old
    df["valid"]=valid
    df["spread"]=(1000*(1-df.b_mid/df.a_mid)).where(valid)
    df["spread_bps"]=10*df.spread
    return df


def summary(asset,frame):
    frame=frame.sort_values("ts_ms")
    frame=frame.loc[~(frame.ts_ms//1000).duplicated(keep="last")]
    new=recalc(frame)
    earlier=frame.valid.astype(bool)
    assert new.valid[earlier].all()
    np.testing.assert_allclose(frame.spread[earlier],new.spread[earlier],atol=1e-10)
    stats=dict(asset=asset,start_utc=pd.to_datetime(frame.ts_ms.min(),unit="ms",utc=True),
               end_utc=pd.to_datetime(frame.ts_ms.max(),unit="ms",utc=True),seconds=len(frame),
               missing_seconds=int(frame.ts_ms.max()//1000-frame.ts_ms.min()//1000+1-len(frame)))
    for name,d in (("old",frame),("new",new)):
        values=d.spread[d.valid]
        stats[name+"_valid"]=len(values)
        stats[name+"_coverage_pct"]=100*len(values)/len(frame)
        for q in (5,95):
            stats[f"{name}_p{q}"]=values.quantile(q/100)
        stats[name+"_width_bps"]=10*(stats[name+"_p95"]-stats[name+"_p5"])
    return stats


def report(root,results):
    rows=[]
    for asset in PAIRS:
        parts=[]
        for path in sorted((root/asset).glob("*/*.parquet")):
            raw=pd.read_parquet(path)
            if "policy" in raw:
                raw=raw.loc[raw.policy.isna()]
            if raw.empty:
                continue
            parts.append(raw)
            updated=recalc(raw)
            updated["original_valid"]=raw.valid
            updated["original_spread"]=raw.spread
            with atomic_path(results/"recomputed"/path.relative_to(root)) as tmp:
                updated.to_parquet(tmp,compression="zstd",index=False)
        if parts:
            rows.append(summary(asset,pd.concat(parts,ignore_index=True)))
    if not rows:
        print("没有旧版快照")
        return
    table=pd.DataFrame(rows)
    with atomic_path(results/"coverage.csv") as tmp:
        table.to_csv(tmp,index=False,encoding="utf-8-sig")
    print(table.to_string(index=False))
