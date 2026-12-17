import argparse
from pathlib import Path
from . import main

parser=argparse.ArgumentParser(prog="spe_seconds")
parser.add_argument("action",choices=["collect","params","compare","status","stop"])
parser.add_argument("--data",type=Path,default=Path("data"))
parser.add_argument("--results",type=Path,default=Path("results"))
parser.add_argument("--seconds",type=int)
parser.add_argument("--max-age-ms",type=int,default=5000)
try:
    raise SystemExit(main(parser.parse_args()))
except (ValueError,RuntimeError,OSError) as error:
    parser.exit(1,str(error)+"\n")
