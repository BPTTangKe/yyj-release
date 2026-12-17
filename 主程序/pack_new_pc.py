# -*- coding: utf-8 -*-
"""把 avatar-lottery 打包成新电脑压缩包(剔除本机专属/调试残留)

用法:
  python pack_new_pc.py                       # 主线 -> 摇摇机-新电脑包-<日期>.zip
  python sync_vip.py --pack                   # 同步 VIP 目录后自动产出 摇摇机-VIP包-<日期>.zip
  python pack_new_pc.py --src VIP\\avatar-lottery --out 摇摇机-VIP包.zip --vip

文件名默认带当天日期(YYYYMMDD)做版本区分, 可用 --tag 指定别的后缀(如 --tag 20261024-fix1)。
"""
import argparse
import os
import time
import zipfile
from pathlib import Path

DEFAULT_SRC = Path(r"D:\_抖音\摇摇机\主程序\avatar-lottery")
# 默认包名带版本号, 方便按版本区分(旧包不会被覆盖, 也不会和新包混淆)
DEFAULT_TAG = "Final4.2.5"
DEFAULT_OUT = Path(rf"D:\_抖音\摇摇机\主程序\摇摇机-新电脑包-{DEFAULT_TAG}.zip")
ROOT = "avatar-lottery"

# 目录: 整棵子树剔除
SKIP_DIRS = {
    "browser_profile",        # 登录态+缓存(1GB+, 换电脑必须重新扫码)
    "browser_profile_qrtest",
    "__pycache__",
    "_trash_20261023",
    "runtime_shots",          # 运行期截图(观众主页蒙版用), 无需带走
    "yyj_test_profile_a2",   # Playwright 自动化测试遗留 profile, 非产品文件
    "yyj_test_profile_a3",
    ".git",
    "src",                    # 明文后端源码(backend_src.py), 仅开发期留存, 发布包绝不可带出
    "_update",                # 静默更新落地区(pending包/backup备份/update.log), 本机状态, 不得入包
}
# 文件: 按名字或后缀剔除
SKIP_NAMES = {
    "backend.py",             # 明文后端源码(已编译为 backend.cp313-win_amd64.pyd), 发布包绝不可带出
    "room_config.json",       # 旧房间号, 会让新电脑连错直播间
    "machine_code.json",      # 本机机器码缓存, 新电脑必须重新生成
    "license.json",           # 本机序列号, 一机一码
    "video_license.json",     # 本机视频模块授权(机器码+序列号), 新电脑必须重新授权
    "usage.json",             # 本机首次运行时间(7天试用起点), 新电脑必须重新计时
    "countdowns.json",        # 摁人倒计时运行态数据(本机观众), 运行周期自动重建, 不得入包
    "python_path.txt",        # 本机 Python 路径
    "douyinLive.zip",         # 原始压缩包, 已解压在 douyinLive/
    "环境自检报告.txt",
    "启动日志.txt",
    "启动日志.err.txt",       # 运行期 stderr 日志(VIP 副本实测 6.12MB), 不得入包
    "debug.log", "debug.log.1", "debug.log.2", "debug.log.3",
    "run_backend.log", "fixout.log", "fixerr.log",
    "test_parse.js",          # 开发用回归脚本
    "monitor_rank.py",        # 开发用名次一致性监控脚本
    "monitor_rank.log",       # 名次监控输出
    "pd.json",                # 开发期面板解析调试输出
    "rank_chat.json", "rank_hour.json", "rank_tab.json",   # 运行期榜单快照缓存
    "debug_diag.flag",        # 调试诊断标志(0字节残留)
    "debug_title.png",        # 调试诊断截图残留
    "debug_captcha.png",      # 验证码调试截图(165KB, 历史包曾误带出, 2026-11-10 补入剔除名单)
    "douyin_cookies.json",   # 本机抖音扫码登录态 cookie, 换电脑必须重新扫码, 不得入包
    "替换后端pyd.bat",        # 作者侧 pyd 热替换工具(指向 .new 备份件), 客户包无意义
    "watchdog.pid",           # 看门狗进程 PID(本机 43452), 入包会让客户机「停止看门狗」误杀他人进程, 2026-11-22 补入
    "启动错误.txt",           # 运行期 stderr/启动错误日志(148KB, 含本机直播间号与观众昵称), 2026-11-22 补入
    "identity_cache.json",    # 身份库缓存(本机观众 sec_uid, 上限 5000 条), 运行期自动重建, 2026-11-22 补入
    "mic_link_samples.json",  # 连麦协议调试抓包样本(含真实观众昵称/头像/roomId), 运行期自动重建, 2026-11-22 补入
    "version.local.json",     # 更新落地后的运行期版本(本机状态); 出厂版本以 version.txt/VERSION 为准
    "work_lock.json",         # 2026-12-08 远程停止工作锁定态(本机状态); 入包会让新电脑装完即被锁死, 绝不入包
}
SKIP_SUFFIX = {".bak", ".pyc", ".log", ".zip", ".err", ".pid"}   # .err: 启动日志.err.txt 之外的 stderr 转储(实测 6MB+); .pid: 本机进程号文件


def is_bak_file(p: Path) -> bool:
    """*.bak-* 系列历史备份(如 backend.py.bak-20261023): 后缀不是 .bak 但属备份残留, 一律不进包

    2026-11-10 扩展: 除 .bak 外, 还拦 .new- / .old- / .prev- / .orig- 等带日期后缀的替换备份
    (实测 VIP 副本存在 backend.cp313-win_amd64.pyd.new-20261110, 原逻辑未拦, 会被打进包)
    """
    name = p.name.lower()
    if name.endswith(".bak"):
        return True
    for marker in (".bak", ".new", ".old", ".prev", ".orig"):
        idx = name.find(marker)
        if idx < 0:
            continue
        rest = name[idx + len(marker):]
        # 形如 -YYYYMMDD / _YYYYMMDD / -YYYYMMDD-HHMMSS 的后缀视为备份
        if rest.startswith(("-", "_")) and len(rest) > 1:
            return True
        # 2026-11-28: marker 后紧跟序号(非 8 位日期)的备份, 如 "index.html.bak2-balloon",
        # 既不满足 -/_ 开头, 也不满足前 8 位数字, 两条规则都漏拦, 实测 4.0.7 双包各带出 853KB 备份
        if rest[:1].isdigit():
            return True
        # 2026-11-21: "backend_src.py.bak20261121_check" / "*.pyd.bak20261117_1509" 这类
        # 后缀紧贴日期(无 - / _ 分隔)的备份, 原逻辑漏拦, 会被打进客户包(等于带出源码/旧 pyd)
        if len(rest) >= 8 and rest[:8].isdigit():
            return True
    return False


def skip_file(p: Path, rel: Path, vip: bool = False) -> bool:
    """vip=True 时放行 vip.json(VIP 标识); 普通包一律剔除它"""
    if p.name == "vip.json":
        return not vip
    if is_bak_file(p):
        return True
    # 2026-12-07: VIP 包与普通包共用同一份静默更新器(不再排除 updater.py)。
    # 依据: 两副本 src/backend_src.py、前端 html 的 sha256 全等, pyd 仅差 PE 时间戳,
    #       VIP 身份由 vip.json + 启动脚本 YYJ_FORCE_VERSION 运行期维持, 更新包永不覆盖二者,
    #       故 VIP 拉普通渠道增量包不会丢失 VIP 属性。见 updater.update_blocked 注释。
    if p.name in SKIP_NAMES:
        return True
    # 兜底(2026-11-15): 任何 backend_*.py 都是后端明文源码的测试副本
    # (test_s5.py 曾在项目根生成 backend_s5v.py, 被误打进包), 一律不得带出
    if p.suffix == ".py" and p.name.startswith("backend"):
        return True
    # 下划线开头的临时 json(诊断采样输出等): 既不进包、也不参与双向同步
    if p.name.startswith("_") and p.suffix == ".json":
        return True
    # R1 修复: SKIP_SUFFIX 不含 .exe, 原「p.name != douyinLive.exe」是恒真死条件, 删除;
    # bak 前缀判断已由上方 .bak 后缀判断完全覆盖, 一并删除(重复检查)
    if p.suffix in SKIP_SUFFIX:
        return True
    return False


def collect(src: Path, vip: bool = False):
    files = []
    for dirpath, dirnames, filenames in os.walk(src):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        dp = Path(dirpath)
        for fn in filenames:
            p = dp / fn
            rel = p.relative_to(src)
            if skip_file(p, rel, vip):
                print("  跳过", rel)
                continue
            files.append(p)
    return files


def build(src: Path, out: Path, vip: bool = False):
    t0 = time.time()
    files = collect(src, vip)
    total = sum(p.stat().st_size for p in files)
    print(f"待打包 {len(files)} 个文件, 共 {total/1024/1024:.1f} MB")
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        for p in files:
            z.write(p, str(Path(ROOT) / p.relative_to(src)))
            n += 1
    size = out.stat().st_size / 1024 / 1024
    print(f"完成: {out} ({size:.1f} MB), {n} 个文件, 用时 {time.time()-t0:.0f}s")
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(DEFAULT_SRC))
    ap.add_argument("--out", default="", help="输出 zip 路径; 留空则用「摇摇机-新电脑包-<tag>.zip」")
    ap.add_argument("--vip", action="store_true", help="VIP 包: 保留 vip.json")
    ap.add_argument("--tag", default=DEFAULT_TAG, help=f"包名日期后缀(默认 {DEFAULT_TAG})")
    a = ap.parse_args()
    out = Path(a.out) if a.out else Path(rf"D:\_抖音\摇摇机\主程序\摇摇机-新电脑包-{a.tag}.zip")
    build(Path(a.src), out, a.vip)


if __name__ == "__main__":
    main()
