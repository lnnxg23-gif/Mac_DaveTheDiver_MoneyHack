# Dave the Diver Gold Editor for macOS

一个无第三方依赖的 macOS 命令行脚本，用于安全修改《Dave the Diver》的金币。

脚本会：

- 自动发现 macOS 本地存档和 Steam Remote 存档；
- 默认选择最近修改的 `GameSave_*_GD.sav`；
- 修改前进行字节级往返校验，失败时拒绝写入；
- 默认同步内容完全一致的本地/Steam 镜像；
- 写入前自动备份，并生成 `manifest.json`；
- 写入后重新解码验证金币数。

## 使用

请先退出游戏和 Steam 云存档同步，再执行：

```bash
python3 dave_gold_mac.py --show
python3 dave_gold_mac.py --amount 50000 --dry-run
python3 dave_gold_mac.py --amount 50000 --apply
```

默认金额是 `50000`；使用 `--amount` 可以设置任意想要的非负整数金币数量，当前上限为 `999999999`。例如：

```bash
python3 dave_gold_mac.py --amount 1 --dry-run
python3 dave_gold_mac.py --amount 1234567 --dry-run
```

脚本不会因为直接运行而写入文件，必须显式添加 `--apply`。

常用选项：

```bash
# 指定某个存档，只改这个文件
python3 dave_gold_mac.py --file "/path/to/GameSave_00_GD.sav" --amount 50000 --no-sync-mirrors --apply

# 自定义备份目录
python3 dave_gold_mac.py --amount 50000 --backup-dir ~/Documents/DaveBackups --apply

# 存档镜像不一致时，确认后强制同步同名镜像
python3 dave_gold_mac.py --amount 50000 --force-mirrors --apply
```

默认存档目录：

```text
~/Library/Application Support/com.nexon.dave/SteamSData/*/GameSave_*_GD.sav
~/Library/Application Support/Steam/userdata/*/1868140/remote/GameSave_*_GD.sav
```

备份默认写入 `~/Documents/Dave_the_Diver_Backups/YYYYmmdd_HHMMSS/`。不要把 `.sav` 文件或备份目录提交到 GitHub。

## 安全说明

- 这是本地单机存档编辑器，不修改游戏程序。
- 脚本只访问 `PlayerInfo.m_Gold`；其他 JSON 字段会保留。
- 如果本地镜像和 Steam 镜像内容不一致，脚本默认停止，避免覆盖较新的存档；确认后可使用 `--force-mirrors`。
- 如果 Steam 出现云存档冲突，请选择刚刚修改的本机版本。
- 请保留自动生成的备份，出现异常时用备份恢复。

存档编码和活动存档命名参考了开源项目 [FNGarvin/DaveSaveEd](https://github.com/FNGarvin/DaveSaveEd)。本项目为独立工具，与 Mintrocket 或 Nexon 无关。

## 开发检查

```bash
python3 -m unittest -v
```
