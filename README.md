# yyj-release

摇摇机（抖音直播间头像抽奖桌面工具）的**更新分发仓库**。

本仓库只存放更新器所需的启动器层文件与发布清单，不包含核心业务源码、授权密钥与安装包本体。

## 目录约定

| 路径 | 说明 |
| --- | --- |
| `主程序/avatar-lottery/updater.py` | 静默更新器（只在「新电脑包」中分发） |
| `主程序/avatar-lottery/version.txt` | 版本号单源，启动脚本与更新器共同读取 |
| `主程序/VIP/avatar-lottery/version.txt` | VIP 渠道版本号，与主包同号 |
| `主程序/sync_vip.py` | 双副本同步脚本（MAIN_ONLY / DIR_SPECIFIC 隔离策略） |
| `主程序/pack_new_pc.py` | 打包脚本（`--vip` 分支强制剔除更新器） |

## 更新机制

更新器从本仓库的最新 Release 读取 `version.json`，比对版本后下载对应更新包并校验 Ed25519 签名（公钥内置于 `updater.py`）。

- 主包（新电脑包）参与自动更新
- VIP 包同版本号但包级不含 `updater.py`，不参与自动更新