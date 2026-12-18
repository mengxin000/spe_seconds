import argparse
from pathlib import Path
from . import main

parser=argparse.ArgumentParser(prog="spe_seconds")
parser.add_argument("action",choices=["collect","params","compare","quantiles","status","stop","reprice"])
parser.add_argument("--data",type=Path,default=Path("data"))
parser.add_argument("--results",type=Path,default=Path("results"))
parser.add_argument("--seconds",type=int)
parser.add_argument("--max-window",type=int,choices=(3,8,24,72),default=72)
parser.add_argument("--watch",action="store_true",help="启动即跑，quantiles 每日北京时间 09:30:30 重跑，compare 每小时重跑")
try:
    raise SystemExit(main(parser.parse_args()))
except (ValueError,RuntimeError,OSError) as error:
    parser.exit(1,str(error)+"\n")
