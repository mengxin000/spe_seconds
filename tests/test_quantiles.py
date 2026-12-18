import numpy as np
import pandas as pd
import pytest
from spe_seconds.quantiles import InventoryAccount,simulate,DAY,RESET


@pytest.mark.parametrize("asset,side,initial",[
    ("UNITREE",1,80),("KORU",-1,-80),("XAU",1,80),("XAU",-1,20)])
def test_recovery(asset,side,initial):
    book=InventoryAccount(asset,"A")
    book.step(100,100,0,-1,1)
    book.q=initial
    for i in range(10):
        book.step(100,100,2*side,-1,1)
    assert book.steps==10*side
    book.step(100,100,1.49*side,-1,1)
    assert book.steps==10*side
    for i in range(10):
        book.step(100,100,-side,-1,1)
        assert book.steps==side*(9-i)
    assert book.q==initial


def test_b_moves_on_fill_only():
    book=InventoryAccount("UNITREE","B")
    book.step(100,100,0,-1,1,0,99,101,99,101)
    book.q=80
    book.step(100,100,2,-1,1,1,99,101,99,101)
    assert book.pending and book.steps==0
    book.step(102,100,2,-1,1,2,101,103,99,101)
    assert book.count==1 and book.steps==1


def test_daily_lookback_no_leak_and_carry():
    start=RESET+4*DAY
    t=np.r_[start-3*DAY-1,start-3*DAY,start-1,start,start+1,start+DAY]
    df=pd.DataFrame(dict(a_mid=100.,b_mid=[99.,100.1,99.9,99.8,99.8,99.7],
                         spread=[-500.,-1.,1.,2.,2.,3.],valid=True,
                         a_bid=99.,a_ask=101.,b_bid=99.,b_ask=101.),index=t)
    rows=simulate(df,"KORU",start+DAY+1)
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
