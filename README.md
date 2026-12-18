# SPE Seconds

独立的 Binance / Hyperliquid 秒级价差采集和历史回放工具。无需账户密钥，不下单，无分钟研究工程依赖。需 Python 3.11+ 和 uv。所有命令在仓库根目录运行。

## Linux 服务器

```bash
git clone <你的仓库地址> spe-seconds
cd spe-seconds
uv sync --locked
uv run --locked pytest -q
screen -dmS spe-seconds uv run --locked --no-sync python -u -m spe_seconds collect
uv run --locked --no-sync python -m spe_seconds status
```

`screen -r spe-seconds` 连接，Ctrl+A 再按 D 分离。断开 SSH 不影响采集。服务器重启后需要重新启动。建议保持系统时钟同步。若身份核验失败，先在前台执行 collect 查看错误。更新代码前先执行 stop，确认进程退出，再 git pull 和 uv sync。

## 操作

```bash
uv run --locked python -m spe_seconds collect
uv run --locked python -m spe_seconds status
uv run --locked python -m spe_seconds params
uv run --locked python -m spe_seconds compare
uv run --locked python -m spe_seconds stop
```

第一条为前台常驻采集，已启动 screen 时无需重复执行。支持 Windows PowerShell。可用 `collect --seconds 60 --data demo` 做有时限的测试，测试目录不要上传。可用 `--data /srv/spe/data` 指定持久目录，所有命令应使用相同目录。compare 可用 `--results` 指定结果目录。Git 默认忽略 data、logs、results、Parquet、虚拟环境和本地环境变量文件。服务器不会自动获得其他机器的行情数据。

## 采样

| 资产 | Binance 永续 A | Hyperliquid B | B 单边费率 |
|---|---|---|---|
| XAU | XAUUSDT | @182 XAUT0/USDC 现货 | 7 bps |
| UNITREE | UNITREEUSDT | xyz:UNITREE 永续 | 0 |
| KORU | KORUUSDT | xyz:KORU 永续 | 0 |

启动时按官方标识核验，按名称和 token ID 关联。Binance bookTicker 和 Hyperliquid bbo / l2Book 使用本地最新已收到的盘口。报价币按 1:1，黄金代币溢价保留在价差中。每秒记录本地 UTC 采样时间、双腿交易所及接收时间、盘口价格数量、Mid、有效性。连接正常时保留本次会话的最新有效盘口，age_ms 只作诊断。每 10 秒主动 Ping，Pong 超时、连接断开或订阅报错时清空该腿，重连后等待各自首条盘口。交易所时间超前超过 1 秒、异常盘口或单腿缺失时价差留空。心跳只证明连接可用，不能排除个别订阅静默失效。每约 10 秒原子更新 data/资产/YYYY-MM-DD/HH.parquet，正常退出刷新尾批。强制终止可能丢失尚未写入的尾批。重启不伪造断流数据。

筛选器原值 spread = 1000 × (1 − B_mid / A_mid)，单位为千分点。spread_bps = 10 × spread。P95 卖 A 买 B，P5 买 A 卖 B。params 显示最后已落盘整点之前的历史阈值。报价无效和缺失秒不参与分位数或成交，不压缩真实时间。形成期内任一整小时无有效数据时暂不出参数。

## 每日分位数组合回测

运行 `uv run --locked python -m spe_seconds quantiles`，直接读取现有秒级数据，写入 results/quantiles/summary.csv 和 daily.csv，不影响采集和旧版结果。每日北京时间 09:30 用此前最多72小时的有效价差计算 P1/P99 到 P10/P90，不足72小时用已有样本。首次回放从有历史的首个 09:30 起算。最后一天可未完成，查看 partial、history_coverage 和 coverage。缺秒不补成交，恢复后按新价格重估持仓。

每日换基础线时撤掉旧挂单，保留仓位、库存偏移及账户权益。双永续用较大腿的带符号名义金额判断 ±80% 警戒线；黄金用现货名义金额判断 20% 和 80%。仅在成交后调整，超过上限每加一批两线同升 0.05‰，减仓对称恢复，低于下限镜像处理，回到区间清零。B 挂单为主，A 中间价对照，沿用下述费率和撮合。分别按累计净收益排名，无成交不排名。low/high 是最近初始化的基础阈值，end_shift_bps 为期末偏移。daily.csv 的 day_net 为当日净增量，net 为累计收益。

### 每日归档和读数

可单独启动一次后台回测，不需要重启采集器。

```bash
mkdir -p logs
screen -dmS spe-quantiles bash -c 'uv run --locked --no-sync python -u -m spe_seconds quantiles --watch >> logs/quantiles.log 2>&1'
tail -n 70 logs/quantiles.log
```

启动立即回放，随后每天北京时间 09:30:30 重新读取已落盘数据。手动和后台运行都会补存已结束交易日到 `results/quantiles/snapshots/YYYY-MM-DD/标的.csv`，使用交易日起始日期。每份快照保留首次生成的20行，不覆盖旧文件。若采集滞后，等数据落盘后再运行一次 quantiles 即可补存。汇总和每日表每次重算，原始数据修订后可能与快照不同。partial 为假只说明已跨过日界，缺口另看 day_coverage。没有可用历史或当日完全无有效报价时跳过该日。

- 增量U 为账户净收益减静态底仓收益，比P5多U 为相对同标的同撮合 P5/P95 的净收益差。累计排名包括未结束日。胜/完和 worst_day_incremental 仅统计已结束日，按日增量严格大于零计胜。
- daily.csv 中 day_net、day_incremental、day_fees、day_batches、day_drawdown、day_rank、day_vs_p5 分别为当日净收益、相对静态底仓的增量、费用、批次、从日初权益起算的最大回撤、当日排名和相对 P5/P95 差额。当日无成交不排当日名次。原累计字段仍保留。
- 仓位按每个有效秒撮合后的 Mid 名义价值统计。双永续按较大腿绝对值，超过80%算重仓。XAU 均仓按现货，低于20%或高于80%均计入重仓。满仓按较大腿剩余额度不足100 U估算。day_longest_heavy_seconds 为当日最长连续重仓秒数，缺秒和日界中断计时。累计比例按有效秒加权。

## 旧版小时窗口回测

每个 UTC 整点以 [整点 − 窗口, 整点) 有效秒计算 P5/P95，下一小时固定。首个不完整小时不用于形成参数。每个标的在最近连续的有效小时内，满 4 小时可单独回测 3h，满 9 小时比较 3h 和 8h，满 25 小时比较 3h、8h、24h，满 73 小时加入 72h。各组在最长窗口形成后从相同初始资金、仓位和时间重新起跑，组别切换前后的累计金额不可直接相减。B 为主，A 为对照，分别按扣费净收益排序。无成交不排名，只有一个可比窗口时不排名。上下轨相同不交易。已有仓位跨小时保留，不使用未来价格。

```bash
uv run --locked python -m spe_seconds compare
uv run --locked python -m spe_seconds compare --max-window 8
screen -dmS spe-compare uv run --locked --no-sync python -u -m spe_seconds compare --watch
```

默认比较输出到 results/。--max-window 8 始终保留 3h、8h 的较长共同区间并单独输出到 results/max-8h/。--watch 启动即跑，之后每小时第 30 秒重新读取已落盘行情。停止比较用 screen -S spe-compare -X quit，不影响采集。每次成功比较覆盖对应目录的 CSV，数据不足时旧文件仍保留，请核对 end_utc。小时内部分缺秒会降低覆盖率，整小时无有效行情则从缺口后重新积累。

初始每腿 10,000 U，双腿总权益 20,000 U。每秒至多一批，按 100 / max(A_mid,B_mid) 确定相同数量，任一腿新增后名义金额不得超过 10,000 U，价格变化造成超限不强平。双永续允许穿零反向。黄金初始 5,000 U 现货加等数量永续空仓，假设已建仓不收初始化费用，现货不能卖空。以有效秒 Mid 变化按持仓数量累计权益，成交时计入成交价和 Mid 之差，包含未平仓损益。单边 Binance Maker 1 bps，Hyper Taker 见上表。无资金费、杠杆、排队、额外滑点、延迟或深度模拟，不能据此确认实际成交。

B 触发后只挂一批，币安买单挂买一、卖单挂卖一。下一秒起，卖一不高于挂买价或买一不低于挂卖价时按原挂价成交，Hyper 同秒卖在买一、买在卖一。先检查已挂订单能否成交，未成交且信号消失时撤单。遇缺秒或无效秒取消挂单。A 仍在信号秒以双腿 Mid 成交。

results/hourly.csv 保存逐小时参数、历史覆盖率、有效秒数和累计账本。summary.csv 按净收益排名，static 为初始底仓不动收益，incremental 为相对增量。整小时无有效行情时中断该标的已开始的比较。部分缺秒仍会产生探索性结果，先检查覆盖率，尤其是流动性弱的 XAU。数据未够时不会生成虚构排名。

## 旧版数据重算

停止旧进程后使用新版本启动，删除旧命令中的 --max-age-ms。运行 `uv run --locked python -m spe_seconds reprice`，生成 results/coverage.csv 和 results/recomputed 下的旧版重算副本，不覆盖原始文件。params 和 compare 读取旧版数据时自动采用同一规则。旧采集器在已知断线时清空报价，但没有逐秒心跳，legacy_inferred 表示按该秒保留的双腿盘口推断，无法验证历史订阅。覆盖率以实际记录秒数为分母，missing_seconds 为首尾间无记录的秒数。P5、P95 使用千分值，宽度以 bps 表示。
