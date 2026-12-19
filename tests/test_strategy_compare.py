import numpy as np
import pandas as pd
import pytest

from spe_seconds.quantiles import DAY, RESET, STRATEGIES, InventoryAccount, simulate
from spe_seconds.strategy_compare import comparison_tables, selections


def account(asset,strategy,**options):
    book=InventoryAccount(asset,strategy=strategy,**options)
    book.mid_q=0.
    book.step(100,100,0,-3,3,0,99,101,99,101,1,1,1,1)
    return book


@pytest.mark.parametrize("strategy",STRATEGIES[1:])
@pytest.mark.parametrize("asset",["XAU","KORU","UNITREE"])
@pytest.mark.parametrize("side",[-1,1])
def test_reprice_close_only(strategy,asset,side):
    book=account(asset,strategy)
    book.fill(-side,.15,100,100,100,100)
    hedge=100-side*.4
    def quote(second,price):
        book.step(price,100,4*side,-.4,.4,second,price-.1,price+.1,
                  hedge-.01,hedge+.01,1,1,2,2)
    quote(1,100)
    assert book.pending[-1]
    quote(2,100-.02*side)
    assert book.count==1
    assert book.pending[2]==pytest.approx(100+.08*side)
    assert book.pending[3]==pytest.approx(.15)
    assert book.pending[4]
    quote(3,100+.2*side)
    assert book.count==2 and book.q==pytest.approx(book.initial)
    assert book.avg_s==0


@pytest.mark.parametrize("side",[-1,1])
@pytest.mark.parametrize("depth,expected",[(.1,.05),(2,.2),(0,0),(-1,0),(np.nan,0)])
def test_depth_twice(side,depth,expected):
    book=account("UNITREE","S1_band",depth_ratio=.5)
    def tick(second,price,available):
        bid,ask=(2.,available) if side>0 else (available,2.)
        book.step(price,100,side*3,-2,2,second,price-.1,price+.1,99,101,1,1,bid,ask)
    tick(1,100,.4)
    assert book.pending[3]==pytest.approx(.2)
    tick(2,100+side,depth)
    assert book.q==pytest.approx(side*expected)
    assert book.count==int(expected>0) and np.isfinite(book.gross)


def test_weighted_fill_and_flip():
    book=account("XAU","S2_tail_tp")
    book.fill(1,.3,100,99.6,100,100)
    book.fill(1,.1,100,99.8,100,100)
    assert book.avg_s==pytest.approx(3.5)
    book.fill(-1,.2,100,100,100,100)
    assert book.avg_s==pytest.approx(3.5)
    book.fill(-1,.3,100,100.1,100,100)
    assert book.avg_s==pytest.approx(-1.)
    assert book.q_dev==pytest.approx(-.1)
    assert book.fee_width==1.6 and book.target==2.
    assert book.size(-1,100,100,True)==0.
    assert book.size(-1,100,100,False,.01)==pytest.approx(.01)
    book.q=.001
    assert book.size(-1,100,100,False,.1)==.001


def test_thresholds_and_gamma():
    slide=account("KORU","S3_slide_fixed")
    assert slide.target==1. and slide.fee_width==.2
    assert not slide.gate(2) and slide.gate(2.01)
    slide.q=25
    assert slide.signal(1.12,-3,3,100,100)==(0,False)
    assert slide.signal(1.125,-3,3,100,100)==(1,False)
    linear=account("KORU",STRATEGIES[3])
    tail=account("KORU",STRATEGIES[4])
    for side in [-1,1]:
        linear.q=tail.q=side*25
        assert linear.signal(1.2*side,-3,3,100,100)==(side,False)
        assert tail.signal(1.2*side,-3,3,100,100)==(0,False)
        assert tail.signal(1.75*side,-3,3,100,100)==(side,False)
    assert account("XAU","S2_tail_tp",widths={"XAU":2.4}).target==2.4


def test_gate_closed_still_allows_profit_exit_and_records_bad_hedge():
    book=account("XAU","S2_tail_tp")
    book.fill(1,.2,100,99.6,100,100)
    assert book.signal(6,-.5,.5,100,100)==(0,False)
    book.step(100.01,99.91,1,-.5,.5,1,100,100.02,99.9,99.92,1,1,1,1)
    assert book.pending[-1]
    book.step(99.99,99.71,2.8,-.5,.5,2,99.98,100,99.7,99.72,1,1,1,1)
    assert book.reductions==book.below_fee==1
    assert book.q_dev==pytest.approx(0)


def test_grid_and_baseline():
    start=RESET+DAY
    frame=pd.DataFrame(dict(a_mid=100.,b_mid=100.,spread=[-.5,.5,4.,-4.,4.],valid=True,
                            a_bid=[99.,99.,99.,101.,99.],a_ask=[101.,101.,101.,103.,101.],
                            b_bid=99.,b_ask=101.,a_bid_qty=1.,a_ask_qty=1.,b_bid_qty=1.,b_ask_qty=1.),
                       index=[start-2,start-1,start,start+1,start+DAY])
    rows=[]
    for asset in ("KORU","UNITREE","XAU"):
        rows.extend(simulate(frame,asset,start+DAY+1,STRATEGIES))
    daily,summary=comparison_tables(rows)
    assert len(daily)==300 and len(summary)==150 and set(summary.model)=={"B"}
    assert (summary.closed_days==1).all()
    assert (daily.iloc[:50].mid_q==0).all()
    best,fixed=selections(summary)
    assert len(best)==len(fixed)==15
    assert set(fixed.n)=={5}
    assert (best.loc[best.gate_pass_days=="0/2","band"]=="—").all()
    for _,group in summary.groupby("asset"):
        baseline=group.loc[(group.strategy=="S1_band")&(group.n==5),"incremental"].item()
        np.testing.assert_allclose(group.vs_s1_p5,group.incremental-baseline)
