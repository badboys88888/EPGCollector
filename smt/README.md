# SMT EPG

SMT 频道表的中文节目单。`mapping.json` 把 SMT 流 id / 台名映射到标准
`tvg-id`，`refresh_smt_epg.py` 合并多个 EPG 源、机翻非中文标题，生成
`smt-epg.xml.gz`。

**不含 TID**：映射里只有流 id、台名和 tvg-id，没有账号/凭证，也不要往里加。

## GitHub Actions（自动）

`.github/workflows/smt-epg.yml` 每天 04:10 北京时间跑
`python3 smt/refresh_smt_epg.py --epg-only`，只凭 `mapping.json` 生成
`smt/smt-epg.xml.gz` 并提交。成品地址：

```
https://raw.githubusercontent.com/badboys88888/EPGCollector/main/smt/smt-epg.xml.gz
```

播放器订阅表头 `x-tvg-url` 指到这个地址即可（频道 `tvg-id` 需已按
`mapping.json` 改好，见本地模式）。

## 本地模式（改 tvg-id + 生成订阅）

在装了 SMT 的机器上：

```sh
python3 refresh_smt_epg.py --base . \
  --list-url http://127.0.0.1:11989/smt.m3u \
  --host <订阅对外 host:port> \
  --epg-url <smt-epg.xml.gz 对外地址>
```

生成 `smt-epg.m3u`（tvg-id 已改、表头带 EPG 地址）和 `smt-epg.xml.gz`。
流地址里的 id 不能动，改的只是 `tvg-id` 属性。

## 补绑新台

1. 在 SMT 表里找到台名和流 id（`/smt/<id>`）。
2. 抓帧看台标/字幕定版本，再到 EPG 源里找对应 id，核对当前节目对得上画面。
3. `mapping.json` 三处一起加：`by_stream`、`by_name`、`display`。
4. 跑一遍 `--epg-only` 确认该 id 真有节目再提交。
