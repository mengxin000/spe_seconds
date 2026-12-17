import numpy as np
import pandas as pd
import pytest
from spe_seconds.collector import snapshot,flush
from spe_seconds.replay import Account,bands,compare,H


def test_sign_units_age(tmp_path):
    quotes={("a","XAU"):(1000,999,99.,101.,1.,1.),("b","XAU"):(999,990,98.,100.,1.,1.)}
    ok=snapshot("XAU",1001,quotes,5000)
    assert ok["spread"]==pytest.approx(10)
    assert ok["spread_bps"]==pytest.approx(100)
    assert not snapshot("XAU",7000,quotes,5000)["valid"]
    assert not snapshot("XAU",998,quotes,5000)["valid"]
    flush(tmp_path,[ok])
    flush(tmp_path,[ok])
    assert len(pd.read_parquet(tmp_path/"XAU/1970-01-01/00.parquet"))==1


def test_perp_sign_reverse_and_cost():
    book=Account("KORU",False)
    book.step(100.,99.,10.,-10.,10.)
    assert book.q==1.
    book.step(99.,100.,-10.,-10.,10.)
    assert book.q==0 and book.result()["net"]==pytest.approx(2-.0199)
    book.step(99.,100.,-10.,-10.,10.)
    assert book.q==-1.
    for i in range(110):
        book.step(99.,100.,-10.,-10.,10.)
    assert book.q==-100 and book.blocked==11


def test_gold_inventory_and_static():
    book=Account("XAU",False)
    book.step(100.,100.,0.,-1.,1.)
    assert book.q==50 and book.fees==0
    book.step(100.,101.,-10.,-1.,1.)
    assert book.static==50 and book.gross==50
    assert book.fees==pytest.approx(100/101*(.01+.0707))
    for i in range(100):
        book.step(100.,101.,-10.,-1.,1.)
    assert book.q==0


def test_filter_and_mark_open_position():
    book=Account("UNITREE",True)
    book.step(100.,100.,.1,-.09,.09)
    assert book.q==0
    book.step(100.,99.,10.,-1.,1.)
    book.step(100.,98.,20.,-1.,1.)
    assert book.result()["net"]==pytest.approx(-1.02)
    book.step(100.,100.,-.1,-.09,.09)
    assert book.q==1


def test_no_lookahead_and_shared_start():
    t=np.arange(25*H)
    df=pd.DataFrame(dict(a_mid=100.,b_mid=99.,spread=np.sin(t),valid=True))
    before=bands(df,24*H,3)
    df.loc[24*H:,"spread"]=20
    assert bands(df,24*H,3)==before
    assert not compare(df,"UNITREE",24*H)
    rows=compare(df,"UNITREE",25*H)
    assert len(rows)==6 and all(r["valid_seconds"]==3600 for r in rows)
    assert all(r["p95"]<1 for r in rows)
