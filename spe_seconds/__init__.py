"""Second-resolution research commands."""
from pathlib import Path
import time
from .state import read_json


def main(args):
    root=args.data
    if args.watch and args.action not in ("compare","quantiles"):
        raise ValueError("--watch 只用于 compare 或 quantiles")
    if args.action=="collect":
        from .collector import collect
        if args.seconds is not None and args.seconds<=0:
            raise ValueError("采样参数必须为正")
        collect(root,args.seconds)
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
