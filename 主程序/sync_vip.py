# -*- coding: utf-8 -*-
"""主线(avatar-lottery) 与 VIP 目录(VIP\\avatar-lottery) 之间的**双向**代码同步。

规则:
  - 两边是同一份代码, 只差 VIP 专属的两个文件(vip.json / VIP使用说明.txt)。
  - 自动判方向: 哪边改了就以哪边为源同步到另一边(用上次同步的快照比对, 不是简单比新旧)。
  - 两边同时改了同一文件 → 以 mtime 较新的一方为准, 另一方自动备份到 _冲突备份\\时间戳\\,
    不会静默丢改动。
  - 主线专属的「新电脑使用说明.txt」不会进 VIP(VIP 用 VIP使用说明.txt 取代)。

用法:
  python sync_vip.py               # 双向自动同步(哪边改同步哪边)
  python sync_vip.py --to-vip      # 强制: 主线 -> VIP
  python sync_vip.py --to-main     # 强制: VIP -> 主线
  python sync_vip.py --watch       # 实时监视(每 2 秒扫一次, 有改动立刻同步)
  python sync_vip.py --pack        # 同步后直接产出 摇摇机-VIP包.zip

注意: 同步只保证两边**代码一致**; 已经跑起来的服务要重启才会加载新代码。
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

# G1 修复: 不再硬编码绝对路径, 以脚本所在目录为基准(脚本放在摇摇机根目录)
BASE = Path(__file__).resolve().parent
MAIN = BASE / "avatar-lottery"
VIP = BASE / "VIP" / "avatar-lottery"
STATE_FILE = BASE / ".sync_state.json"
CONFLICT_DIR = BASE / "_冲突备份"
# 包名带当天日期做版本区分; 可通过 --tag 覆盖
DEFAULT_TAG = time.strftime("%Y%m%d")
WATCH_INTERVAL = 2.0

sys.path.insert(0, str(BASE))
import pack_new_pc as pack  # 复用同一套排除规则

VIP_JSON = {"vip": True, "note": "VIP 版: 无使用时间限制, 不显示任何授权机制"}

# VIP 专属: 只存在于 VIP, 由本脚本维护, 不参与双向同步
VIP_ONLY = {"vip.json", "VIP使用说明.txt"}
# 主线专属: 不进 VIP(内容写着7天试用/授权码), VIP 里若存在则删除
MAIN_ONLY = {"新电脑使用说明.txt",
             # 2026-12-07: updater.py 已移出 MAIN_ONLY, 改为两副本共同持有并参与同步,
             # VIP 包同样具备拉取增量包的能力(渠道回落见 updater.pick_channel)。
             "version.local.json"}     # 更新落地的运行期版本, 属主目录专属状态
# 目录专属启动脚本: 内容因目录而异(VIP 固化 vip, 主线固化 normal), 不参与双向同步,
# 由 ensure_launcher_version() 按目标目录各自维护, 防止双向同步把版本值抹平
DIR_SPECIFIC = {"启动摇摇机.bat",
                "version.txt"}   # 单行版本号(启动脚本直接 set /p 读), 两个目录各自固化, 不参与同步

USAGE_TXT = f"""摇摇机 · VIP 版 使用说明
版本: {DEFAULT_TAG} · {pack.DEFAULT_TAG}
================================

一、安装（第一次用）
  1) 把整个压缩包解压到任意文件夹（建议 D:\\摇摇机，路径里尽量不要有特殊符号）
  2) 双击「一键修复.bat」：自动注册 yaoyaoji:// 协议 → 体检环境 → 缺什么就地离线装 → 拉起服务
  3) 体检通过后会自动打开摇摇机页面；页面打不开时手动访问 http://127.0.0.1:8900

二、使用
  1) 点页面上的「扫码登录抖音」，用抖音 APP 扫码（换电脑/清缓存后要重新扫）
  2) 连接直播间二选一：
     · 自己开播：点「自己」，开播后 30 秒内自动识别并连接
     · 别人的直播间：点顶部「手动输入ID」→ 填直播间 ID → 点连接
  3) 设置中奖人数、名次区间 → 点「开始」摇奖 → 点「停止」定格
  4) 点中奖头像或名单里的头像，可在页面内直接看 TA 的抖音主页

三、接收新电脑版数据（4.0.4 新增）
  1) 页面最下方（邮箱 / 版本号那一行）点带绿点的「接收新电脑版数据」按钮（只有 VIP 版才有）
  2) 弹出「📡 新电脑版实时数据」面板，状态变成「已连接 · 正在接收上报」就说明接通了
  3) 表格一行代表一台新电脑：
     · 机器码：那台电脑自己的机器码，可与它页面上显示的机器码对号
     · 登录账号 / 直播间 / 在线人数 / 公网IP：它当前的实际状态
     · 最后更新：显示「刚刚」或「N 秒前」；超过 15 秒收不到新数据，整行会变灰，
       说明那台电脑已退出（关软件、断网或退出登录），不是故障
  4) 面板底部「已收 N 帧 | 在线机器 N 台」= 累计收到的帧数 / 当前在线机器台数
  5) 关闭：点右上角「✕ 关闭并断开连接」、点面板外的黑色遮罩、或按 Esc；
     关闭后立即断开连接，不在后台占用网络
  6) 三点说明：
     · 只有面板打开时才接收，关闭期间的记录不会补发
     · 最多同时显示 200 台机器
     · 数据经公共 MQTT 服务器中转（broker.emqx.io / broker.hivemq.com），不经过作者服务器，
       作者不保存任何数据；两边只要能上网就能收到

四、VIP 版说明
  · 没有任何使用时间限制，也不需要授权码，页面不会显示任何授权相关信息
  · 请不要删除程序目录下的 vip.json（它是 VIP 标识）
  · VIP 版只接收、不上报：不会把你的登录账号、直播间、在线人数发给任何一台新电脑
  · 换电脑：整包重新解压到新电脑即可（登录态不带走，需要重新扫码）

五、出问题怎么办
  · 先双击「一键修复.bat」，它会自己体检并修复（Python / Chrome / 依赖 / 协议）
  · 还是不行：运行「环境自检.bat」，把生成的「环境自检报告.txt」发给作者
  · 页面改动没生效：按 Ctrl+F5 强制刷新一次
  · 接收面板一直「未连接」或反复重连：先确认能上网；公共 MQTT 服务器偶尔抖动，
    等 10-60 秒会自动重连；仍不行按 Ctrl+F5 刷新页面再点一次
  · 面板显示「未获授权：vip_only」：程序目录下的 vip.json 丢了，把原来那份放回去再启动
  · 表格里看不到某台新电脑：确认那台电脑已扫码登录（它未登录时不上报），且它也能上网
  · 某行一直灰着：那台电脑已停（关软件 / 断网 / 退出登录），属正常显示
"""


# ---------- 同步专用排除(根因修复 2026-11-28) ----------
# 发布包的排除规则不能照搬到「两副本源码同步」上:
#   pack.SKIP_DIRS 含 "src"(发布包不得带明文后端源码), pack.skip_file() 又拦 backend*.py,
#   于是 src/backend_src.py 永不参与同步 —— 主线改了 67 行, VIP 毫无察觉, 静默分叉成过期副本,
#   最后只能靠人工覆盖兜底(sync 报「无变化」是假成功)。
# 同步只在本机两副本之间发生, 源码必须纳入比对, 才能做到「改一份、两边一致」。
# 打包侧(pack_new_pc.py)保持不变: src 依旧绝不出包。
SYNC_SKIP_DIRS = set(pack.SKIP_DIRS) - {"src"}
SYNC_SKIP_DIRS.add("__pycache__")    # 解释器缓存不跨副本同步, 否则会把陈旧 .pyc 带过去


def _sync_skip_file(p: Path, rel) -> bool:
    """src/ 下的 .py 是源码本体, 必须参与同步; 其余文件沿用发布包排除规则"""
    name = p.name
    low = name.lower()
    # 运行期/编译产物不参与同步(2026-11-28 实跑暴露):
    #   · backend.cp313-win_amd64.pyd 由 build_backend.py 单独产出, 且服务运行时被占用,
    #     纳入同步只会每轮 PermissionError 并堆积 conflict 备份垃圾;
    #   · 启动日志.txt / 启动日志.txt.1 这类轮转日志是各副本自己的运行记录, 互拷无意义。
    if p.suffix.lower() == ".pyd":
        return True
    if name.startswith("启动日志"):
        return True
    if ("txt." in low or "log." in low) and low.rsplit(".", 1)[-1].isdigit():
        return True
    if Path(rel).parts[:1] == ("src",) and p.suffix == ".py" and not pack.is_bak_file(p):
        return False
    return pack.skip_file(p, rel, vip=True)


# ---------- 快照 ----------
BIG_FILE = 8 * 1024 * 1024   # 超过这个大小只记 (mtime,size), 不做哈希(安装包里的 exe)


def fingerprint(p: Path) -> str:
    """内容指纹: 小文件算 md5(避免 mtime 抖动被误判成「改过」), 大文件退化为 mtime+size"""
    st = p.stat()
    if st.st_size > BIG_FILE:
        return f"big-{int(st.st_mtime)}-{st.st_size}"
    try:
        h = hashlib.md5()
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return f"err-{int(st.st_mtime)}-{st.st_size}"


def snap(root: Path) -> dict:
    """{相对路径: 内容指纹} —— 只统计参与同步的代码文件"""
    out = {}
    if not root.exists():
        return out
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SYNC_SKIP_DIRS]
        dp = Path(dirpath)
        for fn in filenames:
            p = dp / fn
            rel = p.relative_to(root)
            if fn in VIP_ONLY or fn in MAIN_ONLY or fn in DIR_SPECIFIC:
                continue
            if _sync_skip_file(p, rel):
                continue
            out[str(rel).replace("\\", "/")] = fingerprint(p)
    return out


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: dict):
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def backup_conflict(rel: str, src_file: Path):
    """两边都改了: 被覆盖的一方先备份, 不静默丢改动"""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dst = CONFLICT_DIR / stamp / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_file, dst)
    return dst


def copy_file(rel: str, src_root: Path, dst_root: Path, tag: str) -> bool:
    """复制(带重试: 目标可能被杀毒/索引服务瞬时占用)。失败返回 False, 不中断整轮同步"""
    s, d = src_root / rel, dst_root / rel
    d.parent.mkdir(parents=True, exist_ok=True)
    last = None
    for i in range(4):
        try:
            shutil.copy2(s, d)
            print(f"  {tag} {rel}")
            return True
        except Exception as e:      # PermissionError 多为瞬时占用, 重试几次一般能过
            last = e
            time.sleep(0.4 * (i + 1))
    print(f"  ✗ {tag} {rel} 失败({type(last).__name__}: {last}) —— 多半是该文件正被服务占用")
    return False


# ---------- 核心 ----------
def do_sync(force: str = None, quiet: bool = False) -> int:
    if not MAIN.exists():
        raise SystemExit(f"主线目录不存在: {MAIN}")
    VIP.mkdir(parents=True, exist_ok=True)

    m_now, v_now = snap(MAIN), snap(VIP)
    state = load_state()
    new_state = {}
    n = 0

    for rel in sorted(set(m_now) | set(v_now)):
        m, v = m_now.get(rel), v_now.get(rel)
        old = state.get(rel) or {}
        old_m, old_v = old.get("main"), old.get("vip")
        # 记录本次状态(先存「同步前」的文件指纹, 复制后目标会变, 但要与目标源一致)
        fm, fv = m, v

        if m and not v:
            # 只有主线有 → 复制到 VIP
            if copy_file(rel, MAIN, VIP, "主线→VIP(新增)"):
                fv, n = m, n + 1
        elif v and not m:
            # 只有 VIP 有 → 复制到主线
            if copy_file(rel, VIP, MAIN, "VIP→主线(新增)"):
                fm, n = v, n + 1
        elif m and v:
            m_changed = (old_m is not None and m != old_m)
            v_changed = (old_v is not None and v != old_v)
            if force == "to_vip" or (force is None and m_changed and not v_changed):
                if m != v:
                    if copy_file(rel, MAIN, VIP, "主线→VIP"):
                        fv, n = m, n + 1
                else:
                    fv = m
            elif force == "to_main" or (force is None and v_changed and not m_changed):
                if m != v:
                    if copy_file(rel, VIP, MAIN, "VIP→主线"):
                        fm, n = v, n + 1
                else:
                    fm = v
            elif force is None and m_changed and v_changed:
                # 两边都改了: 以「最后修改时间」较新的一方为准, 另一方自动备份, 不静默丢改动
                try:
                    newer_main = (MAIN / rel).stat().st_mtime >= (VIP / rel).stat().st_mtime
                except Exception:
                    newer_main = True
                if newer_main:
                    try:
                        backup_conflict(rel, VIP / rel)
                    except Exception:
                        pass
                    if copy_file(rel, MAIN, VIP, "主线→VIP(两边都改过, 取较新的主线, 已备份VIP版)"):
                        fv, n = m, n + 1
                else:
                    try:
                        backup_conflict(rel, MAIN / rel)
                    except Exception:
                        pass
                    if copy_file(rel, VIP, MAIN, "VIP→主线(两边都改过, 取较新的VIP, 已备份主线版)"):
                        fm, n = v, n + 1
            elif force is None and (old_m is None or old_v is None):
                # 首次登记/新出现的文件: 内容不同时以主线为准
                if m != v:
                    if copy_file(rel, MAIN, VIP, "首次对齐(以主线为准)"):
                        fv, n = m, n + 1
        # 复制失败时保持原指纹, 下一轮会继续尝试(不会假装同步成功)
        new_state[rel] = {"main": fm, "vip": fv}

    # VIP 专属文件: 确保存在且内容正确(G9 修复: 内容一致时不重写, 避免 watch 每 2 秒刷 mtime)
    _write_if_changed(VIP / "vip.json", json.dumps(VIP_JSON, ensure_ascii=False, indent=2) + "\n")
    _write_if_changed(VIP / "VIP使用说明.txt", USAGE_TXT)
    # VIP 里不能有主线那份写着「7天试用/授权码」的说明
    for name in MAIN_ONLY:
        p = VIP / name
        if p.exists():
            p.unlink()
            print("  移除(VIP不需要)", name)

    save_state(new_state)
    ensure_launcher_version()
    if n:
        print(f"同步 {n} 个文件 —— 两边代码已一致")
    elif not quiet:
        print("无变化")
    return n


def ensure_launcher_version():
    """目录专属启动脚本: VIP 副本固化 vip, 主线固化 normal。

    同步本身会忽略 启动摇摇机.bat(DIR_SPECIFIC), 但历史遗留或手动复制可能让它内容一致;
    这里按目标目录强制修正版本值, 保证「VIP 无授权 / 新电脑版有授权」的文件级差异不丢失。
    """
    for root, want in ((MAIN, "normal"), (VIP, "vip")):
        p = root / "启动摇摇机.bat"
        if not p.exists():
            continue
        try:
            raw = p.read_bytes().decode("gbk", errors="replace")
        except Exception:
            continue
        if "set YYJ_FORCE_VERSION=" not in raw:
            continue
        new = raw.replace("set YYJ_FORCE_VERSION=vip", f"set YYJ_FORCE_VERSION={want}") \
                 .replace("set YYJ_FORCE_VERSION=normal", f"set YYJ_FORCE_VERSION={want}")
        if new != raw:
            p.write_bytes(new.encode("gbk", errors="replace"))
            print(f"  修正启动脚本版本: {root.name} -> {want}")


def _write_if_changed(path: Path, content: str) -> None:
    """G9 修复: 仅内容不一致时才写入, 避免 watch 模式下每 2 秒无条件重写造成 mtime 抖动"""
    try:
        if path.read_text(encoding="utf-8") == content:
            return
    except Exception:
        pass
    path.write_text(content, encoding="utf-8")


def _quick_meta(root: Path) -> dict:
    """G9 修复: watch 预检只收集 (mtime, size), 不读文件内容/md5;
    mtime+size 全部一致时跳过完整快照与同步(文件内容没变就无需哈希比对)"""
    out = {}
    if not root.exists():
        return out
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SYNC_SKIP_DIRS]
        dp = Path(dirpath)
        for fn in filenames:
            if fn in VIP_ONLY or fn in MAIN_ONLY or fn in DIR_SPECIFIC:
                continue
            p = dp / fn
            rel = str(p.relative_to(root)).replace("\\", "/")
            if _sync_skip_file(p, rel):
                continue
            try:
                st = p.stat()
                out[rel] = (int(st.st_mtime), st.st_size)
            except Exception:
                out[rel] = None
    return out


def watch():
    print(f"实时同步已启动(每 {WATCH_INTERVAL}s 扫描一次, Ctrl+C 停止)")
    prev = None
    try:
        while True:
            try:
                # G9 修复: 先轻量预检 mtime+size, 无变化则跳过完整快照(md5)与同步
                m_meta = _quick_meta(MAIN)
                v_meta = _quick_meta(VIP)
                if prev is None or m_meta != prev[0] or v_meta != prev[1]:
                    do_sync(quiet=True)
                    prev = (m_meta, v_meta)
            except Exception as e:
                print("同步出错:", e)
            time.sleep(WATCH_INTERVAL)
    except KeyboardInterrupt:
        print("\n已停止")


def do_pack(tag: str = DEFAULT_TAG):
    out = BASE / f"摇摇机-VIP包-{tag}.zip"
    cmd = [sys.executable, str(BASE / "pack_new_pc.py"),
           "--src", str(VIP), "--out", str(out), "--vip"]
    print("打包:", " ".join(cmd))
    subprocess.run(cmd, check=True)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--to-vip", action="store_true", help="强制 主线 -> VIP")
    ap.add_argument("--to-main", action="store_true", help="强制 VIP -> 主线")
    ap.add_argument("--watch", action="store_true", help="实时监视, 有改动立刻双向同步")
    ap.add_argument("--pack", action="store_true", help="同步后产出 VIP 包")
    ap.add_argument("--tag", default=DEFAULT_TAG, help=f"包名日期后缀(默认 {DEFAULT_TAG})")
    a = ap.parse_args()
    force = "to_vip" if a.to_vip else ("to_main" if a.to_main else None)
    if a.watch:
        watch()
        return
    do_sync(force)
    if a.pack:
        print("VIP 包:", do_pack(a.tag))


if __name__ == "__main__":
    main()
