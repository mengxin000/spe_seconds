"""Second-resolution research commands."""
from pathlib import Path
import time
from .state import read_json


def main(args):
    root=args.data
    if args.watch and args.action not in ("compare","quantiles","strategy_compare","grid"):
        raise ValueError("--watch 只用于回测命令")
    if getattr(args,"config",None) and args.action!="grid":
        raise ValueError("--config 仅用于 grid")
    if args.action!="strategy_compare" and (getattr(args,"depth_ratio",None) is not None or getattr(args,"tp",None)):
        raise ValueError("--depth-ratio 和 --tp 仅用于 strategy_compare")
    if args.action=="collect":
        from .collector import collect
        if args.seconds is not None and args.seconds<=0:
            raise ValueError("采样参数必须为正")
        collect(root,args.seconds)
    elif args.action=="grid":
        from functools import partial
        from . import grid,quantiles
        runner=partial(grid.run,config=args.config or Path("grid.toml"))
        if args.watch:
            quantiles.watch(root,args.results,runner)
        else:
            runner(root,args.results)
    elif args.action=="strategy_compare":
        from functools import partial
        from math import isfinite
        from . import strategy_compare,quantiles
        options={}
        if args.depth_ratio is not None:
            if not 0<args.depth_ratio<=1:
                raise ValueError("--depth-ratio 必须在 (0,1] 内")
            options["depth_ratio"]=args.depth_ratio
        if args.tp:
            widths={}
            for asset,width in args.tp:
                if asset not in strategy_compare.PAIRS or not isfinite(float(width)) or float(width)<=0:
                    raise ValueError("--tp 需要有效标的和正数宽度")
                widths[asset]=float(width)
            options["widths"]=widths
        runner=partial(strategy_compare.run,**options)
        if args.watch:
            quantiles.watch(root,args.results,runner)
        else:
            runner(root,args.results)
    elif args.action=="quantiles":
        from . import quantiles
        (quantiles.watch if args.watch else quantiles.run)(root,args.results)
    elif args.action=="reprice":
        from .reprice import report
        report(root,args.results)
    elif args.action=="stop":
        root.mkdir(exist_ok=True,parents=True)
        (root/"stop").touch()
    elif args.action=="status":
        state=read_json(root/"status.json",{})
        print("运行中" if state.get("running") and time.time()*1000-state.get("ts_ms",0)<5000 else "离线",root,state.get("routes"))
        for k,row in state.get("latest",{}).items():
            print(k,row["spread"],"‰",row["spread_bps"],"bps")
    else:
        from .replay import run
        dest=args.results if args.max_window==72 else args.results/f"max-{args.max_window}h"
        while True:
            now=time.time()
            run(root,dest,args.action,args.max_window)
            if not args.watch:
                break
            # Let the collector publish the final batch of the previous hour.
            next_run=((now-30)//3600+1)*3600+30
            time.sleep(max(1,next_run-time.time()))
    return 0
