import numpy as np
import pandas as pd
import pytest
from spe_seconds.collector import snapshot,flush
from spe_seconds.replay import Account,bands,compare,H


def test_sign_units_age(tmp_path):
    quotes={("a","XAU"):(1000,999,99.,101.,1.,1.),("b","XAU"):(999,990,98.,100.,1.,1.)}
    status={side:dict(connected=True) for side in "ab"}
    ok=snapshot("XAU",1001,quotes,status)
    assert ok["spread"]==pytest.approx(10)
    assert ok["spread_bps"]==pytest.approx(100)
    assert snapshot("XAU",70000,quotes,status)["valid"]
    assert not snapshot("XAU",998,quotes,status)["valid"]
    assert not snapshot("XAU",70000,quotes,{"a":status["a"]})["valid"]
    assert not snapshot("XAU",70000,{},status)["valid"]
    flush(tmp_path,[ok])
    flush(tmp_path,[ok])
    assert len(pd.read_parquet(tmp_path/"XAU/1970-01-01/00.parquet"))==1


def test_perp_sign_reverse_and_cost():
    book=Account("KORU")
    book.step(100.,99.,10.,-10.,10.)
    assert book.q==1.
    book.step(99.,100.,-10.,-10.,10.)
    assert book.q==0 and book.result()["net"]==pytest.approx(2-.0199)
    book.step(99.,100.,-10.,-10.,10.)
    assert book.q==-1.
    for i in range(110):
        book.step(99.,100.,-10.,-10.,10.)
    assert book.q==-100 and book.blocked==11


def test_legacy_reprice_only_uses_same_second_book(tmp_path):
    from spe_seconds.reprice import recalc
    from spe_seconds.replay import load
    quotes={("a","XAU"):(1000,999,99.,101.,1.,1.),("b","XAU"):(999,990,98.,100.,1.,1.)}
    status={s:dict(connected=True) for s in "ab"}
    tick=snapshot("XAU",9000,quotes,status)
    old={k:v for k,v in tick.items() if k not in ("policy","a_online","b_online")}
    old.update(valid=False,spread=None,spread_bps=None,a_mid=None,b_mid=None)
    gap=dict(old,ts_ms=10000,a_receive_ms=None,a_bid=None)
    offline=dict(tick,ts_ms=11000,b_online=False,valid=False,spread=None)
    df=pd.DataFrame([old,gap,offline,dict(old,ts_ms=12000,b_bid=150.)])
    fixed=recalc(df)
    assert fixed.valid.tolist()==[True,False,False,False]
    assert fixed.spread.iloc[0]==pytest.approx(10)
    assert fixed.spread.iloc[1:].isna().all()
    assert not df.valid.any()
    flush(tmp_path,[old,gap])
    flush(tmp_path,[offline])
    assert load(tmp_path,"XAU").valid.tolist()==[True,False,False]


def test_gold_inventory_and_static():
    book=Account("XAU")
    book.step(100.,100.,0.,-1.,1.)
    assert book.q==50 and book.fees==0
    book.step(100.,101.,-10.,-1.,1.)
    assert book.static==50 and book.gross==50
    assert book.fees==pytest.approx(100/101*(.01+.0707))
    for i in range(100):
        book.step(100.,101.,-10.,-1.,1.)
    assert book.q==0


def test_resting_limit_then_hyper_taker():
    book=Account("UNITREE","B")
    book.step(100.,98.,20.,-1.,1.,0,99.,101.,97.,99.)
    book.step(100.,98.,20.,-1.,1.,1,99.,101.,97.,99.)
    assert book.count==0
    book.step(102.,103.,-10.,-1.,1.,2,101.,103.,102.,104.)
    assert book.count==1 and book.q==pytest.approx(100/101)
    assert book.gross==pytest.approx(-2*100/101)
    assert book.fees==pytest.approx(.01)


def test_buy_cancel_gap_and_bid_hedge():
    book=Account("UNITREE","B")
    def tick(t,s=0):
        book.step(100.,101.,s,-1.,1.,t,99.,101.,100.,102.)
    tick(0,-10)
    tick(1)
    assert book.pending is None
    tick(2,-10)
    book.step(98.,101.,-10.,-1.,1.,4,97.,99.,100.,102.)
    assert book.count==0
    book.step(96.,101.,-10.,-1.,1.,5,95.,97.,100.,102.)
    assert book.q==-1 and book.gross==-2


def test_no_lookahead_and_shared_start():
    t=np.arange(25*H)
    df=pd.DataFrame(dict(a_bid=99.,a_ask=101.,b_bid=98.,b_ask=100.,a_mid=100.,b_mid=99.,spread=np.sin(t),valid=True))
    before=bands(df,24*H,3)
    df.loc[24*H:,"spread"]=20
    assert bands(df,24*H,3)==before
    assert not compare(df,"UNITREE",4*H-1)
    assert len(compare(df,"UNITREE",4*H))==2
    pair=compare(df,"UNITREE",24*H)
    assert len(pair)==16*4 and {r["window"] for r in pair}=={3,8}
    rows=compare(df,"UNITREE",25*H)
    assert len(rows)==6 and all(r["valid_seconds"]==3600 for r in rows)
    assert all(r["p95"]<1 for r in rows)
    assert compare(df,"UNITREE",25*H,8)[:len(pair)]==pair


def test_server_partial_hour_and_gap():
    t=np.arange(38*60+1,16*H+40*60+20)
    df=pd.DataFrame(dict(a_bid=99.,a_ask=101.,b_bid=98.,b_ask=100.,a_mid=100.,b_mid=99.,spread=np.zeros(len(t)),valid=True),index=t)
    rows=compare(df,"XAU",17*H)
    assert len(rows)==7*4
    assert {r["window"] for r in rows}=={3,8}
    assert rows[0]["start_utc"]=="1970-01-01T09:00:00+00:00"
    assert rows[-1]["end_utc"]=="1970-01-01T16:00:00+00:00"
    df.loc[10*H:11*H-1,"valid"]=False
    rows=compare(df,"XAU",17*H)
    assert len(rows)==4 and all(r["window"]==3 for r in rows)


def test_auto_report_and_preserved_pair(tmp_path,monkeypatch):
    from spe_seconds import replay
    t=np.arange(25*H)
    df=pd.DataFrame(dict(a_bid=99.,a_ask=101.,b_bid=98.,b_ask=100.,a_mid=100.,b_mid=99.,spread=np.zeros(len(t)),valid=True))
    monkeypatch.setattr(replay,"load",lambda root,asset:df if asset=="XAU" else None)
    for w,n,hours in [(8,4,17),(24,6,1)]:
        replay.run(tmp_path,tmp_path,"compare",w)
        summary=pd.read_csv(tmp_path/"summary.csv")
        assert len(summary)==n and (summary.hours==hours).all()
        assert (summary.coverage==1).all() and summary["rank"].isna().all()


def test_72h_joins_after_first_full_hour():
    t=np.arange(73*H)
    df=pd.DataFrame(dict(a_bid=99.,a_ask=101.,b_bid=98.,b_ask=100.,
                         a_mid=100.,b_mid=99.,spread=np.sin(t),valid=True))
    rows=compare(df,"KORU",73*H)
    assert {(r["model"],r["window"]) for r in rows}=={
        (m,w) for m in "AB" for w in (3,8,24,72)}
    assert {r["start_utc"] for r in rows}=={"1970-01-04T00:00:00+00:00"}
    assert all(r["hours"]==1 for r in rows)
    assert all(r["batches"]==0 for r in rows if r["model"]=="B")
    assert all(r["batches"]>0 for r in rows if r["model"]=="A")
