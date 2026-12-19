import numpy as np
import pandas as pd
import pytest
from spe_seconds.quantiles import InventoryAccount,simulate,DAY,RESET


@pytest.mark.parametrize("asset,side,initial",[
    ("UNITREE",1,80),("KORU",-1,-80),("XAU",1,90),("XAU",-1,10)])
def test_recovery(asset,side,initial):
    book=InventoryAccount(asset,"A")
    book.step(100,100,0,-1,1)
    book.q=initial
    batches=5 if book.gold else 10
    for index in range(batches):
        book.step(100,100,2*side,-1,1)
    assert book.shift(book.position(100,100),2)==pytest.approx(.3*side)
    book.step(100,100,1.29*side,-1,1)
    assert book.q==initial+side*batches
    for index in range(batches):
        book.step(100,100,-side,-1,1)
        assert book.shift(book.position(100,100),2)==pytest.approx(.3*side*(batches-index-1)/batches)
    assert book.q==initial


def test_b_moves_with_notional():
    book=InventoryAccount("UNITREE","B")
    book.step(100,100,0,-1,1,0,99,101,99,101)
    book.q=80
    book.step(100,100,2,-1,1,1,99,101,99,101,1,1,1,1)
    assert book.pending and book.shift(book.position(100,100),2)==0
    book.step(102,100,2,-1,1,2,101,103,99,101,1,1,1,1)
    assert book.count==1 and 0<book.shift(book.position(102,100),2)<.6


def test_daily_lookback_no_leak_and_carry():
    start=RESET+4*DAY
    t=np.r_[start-3*DAY-1,start-3*DAY,start-1,start,start+1,start+DAY]
    df=pd.DataFrame(dict(a_mid=100.,b_mid=[99.,100.1,99.9,99.8,99.8,99.7],
                         spread=[-500.,-1.,1.,2.,2.,3.],valid=True,
                         a_bid=99.,a_ask=101.,b_bid=99.,b_ask=101.),index=t)
    rows=simulate(df,"KORU",start+DAY+1,models=("B","A"))
    current=[r for r in rows if r["history_seconds"]==2 and r["valid_seconds"]==2]
    assert len(current)==20
    assert {r["band"] for r in current}=={f"P{i}/P{100-i}" for i in range(1,11)}
    assert current[0]["low"]==pytest.approx(-.98)
    assert current[0]["high"]==pytest.approx(.98)
    assert current[0]["model"]=="B"
    assert rows[-1]["final_qty"]==current[-1]["final_qty"]+1
    assert current[-1]["final_qty"]==pytest.approx(3.)
    assert rows[-1]["day_net"]==pytest.approx(3*(99.7-99.8)-.01)
    assert rows[-1]["partial"]


def test_position_seconds_and_gaps():
    from spe_seconds.quantiles import exposure
    times=np.array([1,2,4,5,6,7])
    usage=np.array([.81,.99,.995,1.,.8,.1])
    m=exposure(times,usage)
    assert m["day_longest_heavy_seconds"]==2
    assert m["day_heavy_seconds"]==4
    assert m["day_full_seconds"]==2
    assert m["day_avg_position_pct"]==pytest.approx(100*usage.mean())
    assert exposure(times,usage,usage)["day_heavy_seconds"]==5


def test_daily_stats_and_archive(tmp_path):
    from spe_seconds.quantiles import tables,publish,stamp
    start=RESET+DAY
    t=np.array([start-2,start-1,start,start+1,start+DAY,start+DAY+1])
    df=pd.DataFrame(dict(a_mid=100.,b_mid=[100.1,99.9,99.8,100.,99.7,99.6],
                         spread=[-1.,1.,2.,0.,3.,4.],valid=True,
                         a_bid=99.,a_ask=101.,b_bid=99.,b_ask=101.),index=t)
    daily,final=tables(simulate(df,"KORU",t[-1]+1,models=("B","A")))
    a,b=daily.query("model=='A' and n==5").to_dict("records")
    assert a["day_net"]==pytest.approx(.19)
    assert b["day_net"]==pytest.approx(-.52)
    assert b["day_drawdown"]==pytest.approx(.52)
    assert b["day_batches"]==2 and b["batches"]==3
    assert b["day_fees"]==pytest.approx(.02)
    assert b["day_rank"]==1
    assert daily.query("model=='B'").day_rank.isna().all()
    assert (daily.query("n==5").day_vs_p5==0).all()
    row=final.query("model=='A' and n==5").iloc[0]
    assert row.closed_days==row.winning_days==1
    assert row.worst_day_incremental==pytest.approx(.19)
    assert row.avg_position_pct==pytest.approx(1.75)
    publish(tmp_path,daily,final)
    path=tmp_path/"snapshots"/stamp(start)[:10]/"KORU.csv"
    assert list((tmp_path/"snapshots").rglob("*.csv"))==[path]
    assert len(pd.read_csv(path))==20
    old=path.read_bytes()
    daily["day_net"]=999
    publish(tmp_path,daily,final)
    assert path.read_bytes()==old


def test_watch_beijing(monkeypatch):
    from spe_seconds import quantiles as q
    calls=[]
    monkeypatch.setattr(q,"run",lambda *_:calls.append(1))
    monkeypatch.setattr(q.time,"time",lambda:RESET+DAY-10)
    def stop(seconds):
        assert seconds==40
        raise KeyboardInterrupt
    monkeypatch.setattr(q.time,"sleep",stop)
    with pytest.raises(KeyboardInterrupt):
        q.watch(None,None)
    assert calls==[1]
