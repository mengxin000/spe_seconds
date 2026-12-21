import pytest

from spe_seconds.grid import GridAccount,read_config


def make_book(asset="KORU"):
    book=GridAccount(asset,2.,.01)
    book.mid_q=0.
    book.configure(-3.,3.)
    return book


def tick(book,second,price=100.,depth=1.):
    book.step(price,100.,0.,-3.,3.,second,price-.01,price+.01,99.99,100.01,1.,1.,depth,depth)


@pytest.mark.parametrize("side",[-1,1])
def test_two_sided_and_requote(side):
    book=make_book()
    tick(book,1,depth=.3)
    assert book.count==0
    assert book.pending==pytest.approx((1,100.12,.3,99.89,.3))
    tick(book,2,100+side*.2,.15)
    assert book.q==pytest.approx(side*.15)
    assert book.count==1
    assert book.center==pytest.approx(side*.15*max(100,100+side*.2)/10000*2.)
    assert book.pending[0]==2
    assert book.pending[1]>book.pending[3]


def test_gap_and_passive_prices():
    book=make_book()
    tick(book,1)
    tick(book,3,101.)
    assert book.count==0
    assert book.pending[1]==101.01
    assert book.limits(98.99,99.01,99.99,100.01)[1]==98.99


@pytest.mark.parametrize("side",[-1,1])
def test_inventory_boundaries(side):
    book=make_book()
    tick(book,1)
    book.q=side*100.
    tick(book,2)
    assert book.center==side*2.
    assert book.center+side*book.half==side*3.
    assert book.pending[2 if side>0 else 4]==0
    book.mid_q=-2.8
    book.configure(-3,3)
    assert book.base==-2
    assert book.pending is None


@pytest.mark.parametrize("side",[-1,1])
def test_narrow_day_only_returns_to_gold_base(side):
    book=make_book("XAU")
    tick(book,1)
    assert book.center==0
    book.q+=side*.2
    book.configure(-.4,.4)
    tick(book,2)
    assert book.pending[2 if side>0 else 4]==0.
    tick(book,3,100-side*.3)
    assert book.q==book.initial
    assert book.pending is None


def test_config_per_asset(tmp_path):
    path=tmp_path/"grid.toml"
    path.write_text("gap_permille=2.0\n[XAU]\ntick_size=0.01\n[UNITREE]\ntick_size=0.01\n"
                    "[KORU]\ntick_size=0.001\ngap_permille=1.1\n")
    options=read_config(path)
    assert options["KORU"]["gap"]==1.1
    assert options["XAU"]["gap"]==2.
    path.write_text(path.read_text().replace("1.1","-1"))
    with pytest.raises(ValueError):
        read_config(path)


def test_profit_bps_and_overrides(tmp_path):
    path=tmp_path/"grid.toml"
    config="profit_bps=5\n[XAU]\ntick_size=0.01\n[UNITREE]\ntick_size=0.01\n[KORU]\ntick_size=0.001\n"
    path.write_text(config)
    options=read_config(path)
    assert options["XAU"]["gap"]==pytest.approx(2.1)
    assert options["UNITREE"]["gap"]==options["KORU"]["gap"]==pytest.approx(.7)
    path.write_text(config+"profit_bps=8\n")
    assert read_config(path)["KORU"]["gap"]==pytest.approx(1.)
    path.write_text(config+"gap_permille=2\n")
    assert read_config(path)["KORU"]["gap"]==2
    for invalid in ("profit_bps=-1","profit_bps=nan","profit_bps=5\ngap_permille=2"):
        path.write_text(config+invalid)
        with pytest.raises(ValueError):
            read_config(path)
