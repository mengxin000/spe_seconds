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

## 固定间距双边网格

在根目录运行 `uv run --locked python -m spe_seconds grid`。默认读取 `grid.toml`，`profit_bps = 5.0` 在双腿往返费率上增加 5 bps 目标利润。KORU 和 UNITREE 间距 0.7‰，XAU 为 2.1‰。改用固定千二时将该行替换为 `gap_permille = 2.0`。单标的小节可覆盖全局设置，同一小节两项互斥。每次启动或 `--watch` 每日回放前重新读取，修改会应用于整段历史。需要保留旧参数的结果时，用 `--results` 区分目录。

```bash
cp grid.toml my-grid.toml
nano my-grid.toml
uv run --locked python -m spe_seconds grid --config my-grid.toml --results results/custom
```

只跑三标的各十档。每天北京时间 09:30 用此前最多 72 小时的 P50 为初始中心，限制在 [下界+半间距, 上界−半间距]。归一化持仓从零到正满仓时中心线性移至最高可用中心，负方向移至最低可用中心。外侧宽度不大于间距时只按 P50 两侧半间距向初始币数减仓。跨日撤单，库存与权益保留。

每秒同时报价。Binance 卖单按 Hyper 卖一 / (1−上轨/1000) 向上取整，买单按 Hyper 买一 / (1−下轨/1000) 向下取整。若报价将直接成交，改挂 Binance 同侧一档。价格步长取自本地样本常见最小盘口间隔，可手工修正。仅相邻下一秒能扫到旧报价，按旧限价与当秒 Hyper 对手价成交，检查两次 Hyper 深度，然后按最新仓位重报。缺秒撤单。固定间距只约束目标价差，成交不保证覆盖成本。

默认输出 `results/grid/daily.csv` 和 `results/grid/summary.csv`。low/high 是外侧分位，initial_low/high 是零偏仓基础线，end_low/high 是期末目标线，单位均为 ‰。gate_pass 标记能否新增仓位。无成交不排名。P5 对照也可能无成交。旧版横评命令独立保留，不参与 grid。

## 五版本横评

```bash
uv run --locked python -m spe_seconds strategy_compare
uv run --locked python -m spe_seconds strategy_compare --depth-ratio 0.5 --tp XAU 2.0 --results results/half
```

第一条运行默认配置，第二条示范按比例使用盘口深度并覆写标的止盈宽度。可加 `--watch` 启动即跑，之后每日北京时间 09:30:30 重算。采集器独立运行。

共三个标的，每个标的十档分位、五个策略，只用 B 撮合。每个交易日 09:30 用此前最多 72 小时的有效价差计算上下轨和 P50。账户跨日连续，未成交挂单在日界撤销。所有策略宽度单位为 ‰。D 默认取 1 与往返费率宽度加 0.4 中的较大值，黄金 2.0，另两组 1.0。

- S1_band 使用下述通道比例偏移。
- S2_tail_tp 在宽度大于 D 时用上下轨入场。S3_slide_fixed 要求宽度大于 max(2, 2D)，从 P50 两侧 D/2 起按仓位线性移向外轨。两者优先按偏仓的成交数量加权价差回归 D 触发只减仓，窄通道仍允许止盈。
- S4_hysteresis_g1.0 和 S4_hysteresis_g0.5 分别按仓位绝对值及其平方根移动中心，触发线为中心两侧 D/2。宽度不超过 D 时只允许向底仓减仓。黄金只减仓以初始现货币数为界，永续以零为界。

`results/strategy_compare/daily.csv` 按交易日输出，单日指标看 day_ 前缀，vs_s1_p5 与 capital_efficiency 也按当日计算。`summary.csv` 汇总全程，轨道为最新日基础值。vs_s1_p5 是同标的相对 S1 P5/P95 多出的增量收益，资金效率为增量 U 除以平均仓位百分数（下限 0.000001）。gate_pass_days 为通过门控的交易日数/参与回放的交易日数，含进行中交易日。胜/完只看结束日。终端各组按增量选过门控档位，全被拦截显示 —，第二张固定看 P5/P95。缺历史的标的不生成虚构记录。

reductions 统计减小偏仓的成交批次，below_fee 统计相对偏仓均价收敛不足往返费率宽度的批次。仅用于诊断，成交照常记账。阈值按 Mid 触发，实际模拟成交宽度可能更小。

## 每日分位数组合回测

运行 `uv run --locked python -m spe_seconds quantiles`，直接读取现有秒级数据，写入 results/quantiles/summary.csv 和 daily.csv，不影响采集和旧版结果。每日北京时间 09:30 用此前最多72小时的有效价差计算 P1/P99 到 P10/P90，不足72小时用已有样本。首次回放从有历史的首个 09:30 起算。最后一天可未完成，查看 partial、history_coverage 和 coverage。缺秒不补成交，恢复后按新价格重估持仓。

每日换基础线时撤掉旧挂单，保留仓位及账户权益。双永续用较大腿带符号名义金额除以单腿上限，黄金将现货占比从 0%～100% 映射至 -1～1。归一化仓位绝对值超过 0.8 时两线顺仓位方向平移，至满仓时最大移动通道宽度的 30%。只跑 B，按累计净收益排名，无成交不排名。low/high 是最近初始化的基础阈值，end_shift_bps 为期末偏移。daily.csv 的 day_net 为当日净增量，net 为累计收益。

### 每日归档和读数

可单独启动一次后台回测，不需要重启采集器。

```bash
mkdir -p logs
screen -dmS spe-quantiles bash -c 'uv run --locked --no-sync python -u -m spe_seconds quantiles --watch >> logs/quantiles.log 2>&1'
tail -n 70 logs/quantiles.log
```

启动立即回放，随后每天北京时间 09:30:30 重新读取已落盘数据。手动和后台运行都会补存已结束交易日到 `results/quantiles/snapshots/YYYY-MM-DD/标的.csv`，使用交易日起始日期。新版快照每标的10行，不覆盖旧文件。若采集滞后，等数据落盘后再运行一次 quantiles 即可补存。汇总和每日表每次重算，原始数据或规则修订后可能与快照不同。partial 为假只说明已跨过日界，缺口另看 day_coverage。没有可用历史或当日完全无有效报价时跳过该日。

- 增量U 为账户净收益减静态底仓收益，比P5多U 为相对同标的同撮合 P5/P95 的净收益差。累计排名包括未结束日。胜/完和 worst_day_incremental 仅统计已结束日，按日增量严格大于零计胜。
- daily.csv 中 day_net、day_incremental、day_fees、day_batches、day_drawdown、day_rank、day_vs_p5 分别为当日净收益、相对静态底仓的增量、费用、批次、从日初权益起算的最大回撤、当日排名和相对 P5/P95 差额。当日无成交不排当日名次。原累计字段仍保留。
- 仓位按每个有效秒撮合后的 Mid 名义价值统计。双永续按较大腿绝对值，超过80%算重仓。XAU 均仓按现货，低于20%或高于80%均计入重仓。满仓按较大腿剩余额度不足100 U估算。day_longest_heavy_seconds 为当日最长连续重仓秒数，缺秒和日界中断计时。累计比例按有效秒加权。

## 旧版小时窗口回测

每个 UTC 整点以此前完整窗口有效秒计算 P5/P95，下一小时固定。最近连续的有效小时满 4、9、25、73 小时时分别加入 3、8、24、72 小时窗口。各组在最长窗口形成后从相同初始资金、仓位和时间重新起跑，组别切换前后的累计金额不可直接相减。仅用 B，按扣费净收益排序。无成交不排名，只有一个可比窗口时不排名。上下轨相同不交易。已有仓位跨小时保留，不使用未来价格。

```bash
uv run --locked python -m spe_seconds compare
uv run --locked python -m spe_seconds compare --max-window 8
screen -dmS spe-compare uv run --locked --no-sync python -u -m spe_seconds compare --watch
```

默认比较输出到 results/。--max-window 8 始终保留 3h、8h 的较长共同区间并单独输出到 results/max-8h/。--watch 启动即跑，之后每小时第 30 秒重新读取已落盘行情。停止比较用 screen -S spe-compare -X quit，不影响采集。每次成功比较覆盖对应目录的 CSV，数据不足时旧文件仍保留，请核对 end_utc。小时内部分缺秒会降低覆盖率，整小时无有效行情则从缺口后重新积累。

初始每腿 10,000 U，双腿总权益 20,000 U。每秒至多一批，按 100 除以挂单价和对冲报价中较大者确定双腿相同数量。任一腿新增后名义金额不得超过 10,000 U，价格变化造成超限不强平。双永续允许穿零反向。黄金初始 5,000 U 现货加等数量永续空仓，假设已建仓不收初始化费用，现货不能卖空。以有效秒 Mid 变化按持仓数量累计权益，成交时计入成交价和 Mid 之差，包含未平仓损益。单边 Binance Maker 1 bps，Hyper Taker 见上表。无资金费、杠杆、排队、额外滑点或额外延迟，不能据此确认实际成交。

B 触发后只挂一批，币安买单挂买一、卖单挂卖一。下一秒起，卖一不高于挂买价或买一不低于挂卖价时按原挂价成交，Hyper 同秒卖在买一、买在卖一。挂单和成交时分别按 Hyper 对应侧一档数量截断。先检查旧单是否成交，同向信号仍在且旧单落后时重挂到新买一或卖一，下秒起才可能成交。遇缺秒或无效秒取消挂单。旧 A 分支仅供 Python 兼容调用。

results/hourly.csv 保存逐小时参数、历史覆盖率、有效秒数和累计账本。summary.csv 按净收益排名，static 为初始底仓不动收益，incremental 为相对增量。整小时无有效行情时中断该标的已开始的比较。部分缺秒仍会产生探索性结果，先检查覆盖率，尤其是流动性弱的 XAU。数据未够时不会生成虚构排名。

## 旧版数据重算

停止旧进程后使用新版本启动，删除旧命令中的 --max-age-ms。运行 `uv run --locked python -m spe_seconds reprice`，生成 results/coverage.csv 和 results/recomputed 下的旧版重算副本，不覆盖原始文件。params 和 compare 读取旧版数据时自动采用同一规则。旧采集器在已知断线时清空报价，但没有逐秒心跳，legacy_inferred 表示按该秒保留的双腿盘口推断，无法验证历史订阅。覆盖率以实际记录秒数为分母，missing_seconds 为首尾间无记录的秒数。P5、P95 使用千分值，宽度以 bps 表示。
