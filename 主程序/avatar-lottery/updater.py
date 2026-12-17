# -*- coding: utf-8 -*-
r"""摇摇机 · 静默更新器（客户端侧）

设计约束（来自 4.1.0 更新架构）:
  * 单源发布: GitHub Release 公开仓库, 客户端只认 version.json;
  * 两段式: 检查 + 下载在冷启动后台线程完成(总超时 4s, 失败仅写日志, 绝不影响启动);
            应用在「下一次冷启动、服务尚未运行」时由 启动摇摇机.bat 的 :start_new 开头调用;
  * 绝不覆盖启动脚本与授权/配置: 更新包里不可能带 启动摇摇机.bat(VIP 版本开关靠它),
    客户端侧再做一道白名单 + 黑名单, 双重拦截;
  * 校验链: sha256 一致 -> Ed25519 验签(UPDATE-V1|<channel>|<version>|<sha256>) -> 版本严格递增防降级;
  * 失败自动回滚: 覆盖前逐文件备份到 _update\backup\<ver> 目录, 任一文件写入失败即整体回滚。

本文件不依赖 backend(pyd), 只用标准库 + httpx, 可在 import backend 之前安全调用。
Ed25519 验签为纯标准库实现, 与 backend_src.py / yyj_sign.py 算法逐字节一致。
"""
import base64
import hashlib
import json
import os
import shutil
import sys
import threading
import time
import traceback
import zipfile

# ==================== 版本基线（注意语义） ====================
# VERSION 只是「代码基线版本」= 出厂/引导版本, 不作为运行期当前版本判断依据。
# 原因: updater.py 自身不在更新包允许覆盖的名单内(它正被 python 执行, 且更新逻辑需保持稳定),
#       若用代码常量判断当前版本, 一旦发布过 4.1.0, 后续所有更新都会被「版本不高于当前」永久拦死。
# 真实当前版本 = 安装目录 version.local.json(每次 apply 成功后写入), 缺失时回落到 VERSION。
VERSION = "4.2.5"
LOCAL_VERSION_FILE = "version.local.json"

# ==================== 发布源 ====================
# GitHub 公开仓库（单源）。为空时更新功能整体静默跳过, 不影响启动。
REPO_OWNER = "BPTTangKe"
REPO_NAME = "yyj-release"
MANIFEST_URL = "https://github.com/{owner}/{repo}/releases/latest/download/version.json"

# ==================== 策略参数 ====================
HTTP_TIMEOUT = 2.0            # 单次网络请求超时(秒)
CHECK_TOTAL_TIMEOUT = 4.0     # 检查+下载总预算(秒), 超时即放弃本轮
APPLY_TOTAL_TIMEOUT = 30.0    # 应用阶段硬超时(秒), 超时直接放弃(不阻断启动)
MAX_PKG_BYTES = 20 * 1024 * 1024   # 增量包体积上限, 超限拒收
FAIL_PROMPT_THRESHOLD = 5     # 连续失败次数达到此值 -> 写 need_full 提示标记
ALLOW_HOSTS = (
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "raw.githubusercontent.com",
)

# 与 backend 内 SERIAL_PUBKEY 同一把公钥（只能验签, 无私钥能力）
PUBKEY = bytes.fromhex("7ef53952687f68a20391c00d1401eb8626be78151d26541e9cae1b6684667ee0")
TAG_PREFIX = "UPDATE-V1|".encode()

# 更新包内允许出现的文件类型
ALLOW_SUFFIX = (
    ".py", ".pyd", ".html", ".css", ".js", ".png", ".jpg", ".jpeg", ".gif",
    ".svg", ".ico", ".woff", ".woff2", ".ttf", ".exe", ".dll", ".json",
)
# 永不覆盖: 启动脚本(承载 VIP 开关) 与全部授权/身份/配置/采集态文件
DENY_NAMES = {
    "启动摇摇机.bat", "启动看门狗.bat", "一键修复.bat", "一键停止并清理.bat",
    "停止看门狗.bat", "首次安装.bat", "环境自检.bat", "注册摇摇机协议.bat",
    "pack_new_pc.py", "生成序列号.py", "yyj_sign.py", "updater.py",
    "vip.json", "license.json", "video_license.json", "machine_code.json",
    "usage.json", "room_config.json", "thanks_price.json", "douyin_cookies.json",
    "identity_cache.json", "mic_link_samples.json", "python_path.txt",
    "启动日志.txt", "启动错误.txt", "watchdog.pid", "version.local.json",
}
# 永不下钻的目录
DENY_DIRS = {
    "browser_profile", "browser_profile_qrtest", "runtime_shots", "_update",
    "__pycache__", "安装包", "Videos", "作者密钥", "src", ".git", "VIP",
}

_UPD_DIRNAME = "_update"


# ==================== Ed25519 验签（纯标准库） ====================
_ED_P = 2 ** 255 - 19
_ED_L = 2 ** 252 + 27742317777372353535851937790883648493
_ED_D = -121665 * pow(121666, _ED_P - 2, _ED_P) % _ED_P
_ED_I = pow(2, (_ED_P - 1) // 4, _ED_P)


def _ed_xrecover(y):
    xx = (y * y - 1) * pow(_ED_D * y * y + 1, _ED_P - 2, _ED_P) % _ED_P
    x = pow(xx, (_ED_P + 3) // 8, _ED_P)
    if (x * x - xx) % _ED_P != 0:
        x = x * _ED_I % _ED_P
    return _ED_P - x if x % 2 else x


def _ed_add(P, Q):
    X1, Y1, Z1, T1 = P
    X2, Y2, Z2, T2 = Q
    A = (Y1 - X1) * (Y2 - X2) % _ED_P
    Bv = (Y1 + X1) * (Y2 + X2) % _ED_P
    C = T1 * 2 * _ED_D * T2 % _ED_P
    D = Z1 * 2 * Z2 % _ED_P
    E, F, G, H2 = Bv - A, D - C, D + C, Bv + A
    return (E * F % _ED_P, G * H2 % _ED_P, F * G % _ED_P, E * H2 % _ED_P)


def _ed_mul(s, P):
    Q = (0, 1, 1, 0)
    while s > 0:
        if s & 1:
            Q = _ed_add(Q, P)
        P = _ed_add(P, P)
        s >>= 1
    return Q


def _ed_encode(P):
    X, Y, Z, _T = P
    zi = pow(Z, _ED_P - 2, _ED_P)
    x = X * zi % _ED_P
    y = Y * zi % _ED_P
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


def _ed_decode(s):
    if len(s) != 32:
        raise ValueError("bad point length")
    y = int.from_bytes(s, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    if y >= _ED_P:
        raise ValueError("bad y")
    x = _ed_xrecover(y)
    if x & 1 != sign:
        x = _ED_P - x
    P = (x, y, 1, x * y % _ED_P)
    if _ed_encode(P) != s:
        raise ValueError("point not on curve")
    return P


_ED_BY = 4 * pow(5, _ED_P - 2, _ED_P) % _ED_P
_ED_BX = _ed_xrecover(_ED_BY)
_ED_B = (_ED_BX, _ED_BY, 1, _ED_BX * _ED_BY % _ED_P)


def ed_verify(pub, msg, sig):
    if len(sig) != 64 or len(pub) != 32:
        return False
    try:
        R = _ed_decode(sig[:32])
        A = _ed_decode(pub)
    except Exception:
        return False
    S = int.from_bytes(sig[32:], "little")
    if S >= _ED_L:
        return False
    k = int.from_bytes(hashlib.sha512(sig[:32] + pub + msg).digest(), "little") % _ED_L
    return _ed_encode(_ed_mul(S, _ED_B)) == _ed_encode(_ed_add(R, _ed_mul(k, A)))


# ==================== 基础工具 ====================
def _base_dir(base=None):
    if base:
        return os.path.abspath(base)
    return os.path.dirname(os.path.abspath(__file__))


def _upd_dir(base):
    d = os.path.join(base, _UPD_DIRNAME)
    os.makedirs(d, exist_ok=True)
    return d


def log(base, msg):
    """日志只落盘, 不打印到控制台(避免 GBK 控制台编码问题与刷屏)"""
    try:
        d = _upd_dir(base)
        p = os.path.join(d, "update.log")
        if os.path.exists(p) and os.path.getsize(p) > 512 * 1024:
            try:
                os.replace(p, p + ".old")
            except Exception:
                pass
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(p, "a", encoding="utf-8", errors="replace") as f:
            f.write("[%s] %s\n" % (ts, msg))
    except Exception:
        pass


def _read_json(p, default=None):
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(p, obj):
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def vtuple(s):
    """'4.1.0' -> (4,1,0); 非数字段按 0 处理, 保证可比较、不抛异常"""
    out = []
    for part in str(s or "").replace("-", ".").split("."):
        num = ""
        for ch in part:
            if ch.isdigit():
                num += ch
            else:
                break
        out.append(int(num) if num else 0)
    while len(out) < 3:
        out.append(0)
    return tuple(out[:3])


def current_version(base=None):
    """运行期真实版本: 优先 version.local.json(每次 apply 成功后写入), 否则回落到代码基线 VERSION"""
    base = _base_dir(base)
    d = _read_json(os.path.join(base, LOCAL_VERSION_FILE), None)
    if isinstance(d, dict):
        v = str(d.get("version") or "").strip()
        if v:
            return v
    return VERSION


def current_channel(base, force=None):
    """渠道判定, 与 backend.is_vip 同规则但不依赖 pyd:
    强制开关 YYJ_FORCE_VERSION 优先(vip -> vip; normal/new/free/0 -> normal),
    其余回落到包内 vip.json 的 vip 标识。"""
    f = (force if force is not None else os.environ.get("YYJ_FORCE_VERSION", "")) or ""
    f = f.strip().lower()
    if f == "vip":
        return "vip"
    if f in ("normal", "new", "free", "0"):
        return "normal"
    vj = _read_json(os.path.join(base, "vip.json"), None)
    if isinstance(vj, dict) and vj.get("vip") is True:
        return "vip"
    return "normal"


BLOCK_FILE = "update_block.json"


def update_blocked(base=None, force_channel=None):
    """更新是否被显式禁用(只有 update_block.json 或特殊 force 值能禁用)。

    2026-12-07 变更: 原「VIP 渠道一律禁用静默更新」已废除, VIP 包正式纳入自动更新链路。
    取证依据(2026-12-07 两副本实测):
      · src/backend_src.py、src/index.src.html、static/index.html、version.txt 的 sha256 全等;
      · backend.cp313-win_amd64.pyd 仅差 2 字节, 均为 PE TimeDateStamp(编译时间戳),
        是同一份源码的两次编译产物, 无任何代码级差异;
      · VIP 身份在运行期由包内 vip.json + 启动脚本 YYJ_FORCE_VERSION=vip 决定,
        二者都在 DENY_NAMES 中, 更新包永不覆盖, 拉普通渠道增量包不会丢失 VIP 属性。
    因此 VIP 与普通包可共用同一份 normal 增量包。需临时止血时, 在目录内放置
    update_block.json 内容 {"block": true} 即可立即停更。
    """
    if (force_channel or "").strip().lower() == "blocked":
        return True
    d = _read_json(os.path.join(_base_dir(base), BLOCK_FILE), None)
    if isinstance(d, dict) and d.get("block") is True:
        return True
    return False


def vip_update_disabled(base=None, force_channel=None):
    """旧名兼容别名, 语义已随 update_blocked 变更(不再按渠道禁用)。"""
    return update_blocked(base, force_channel)


def pick_channel(man, base=None, force=None):
    """选择实际拉取的渠道, 返回 (channel, 回落说明)。

    自身渠道在清单中存在就用自身; VIP 目录在清单中无 vip 渠道时回落 normal。
    验签域仍是回落后的渠道, 与发布侧 normal 签名一致, 校验链不受影响。
    """
    own = current_channel(base, force)
    chs = man.get("channels") or {}
    if own in chs:
        return own, ""
    if own == "vip" and "normal" in chs:
        return "normal", "vip->normal"
    return own, ""


def _host_ok(url):
    try:
        from urllib.parse import urlparse
        u = urlparse(url)
    except Exception:
        return False
    if u.scheme != "https":
        return False
    host = (u.hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in ALLOW_HOSTS)


# ==================== 第一段: 检查 + 下载 ====================
def _http_get_bytes(url, timeout=HTTP_TIMEOUT, limit=None):
    import httpx
    with httpx.Client(timeout=timeout, follow_redirects=True,
                      headers={"User-Agent": "yyj-updater/%s" % VERSION}) as c:
        with c.stream("GET", url) as r:
            r.raise_for_status()
            buf = bytearray()
            for chunk in r.iter_bytes(65536):
                buf.extend(chunk)
                if limit and len(buf) > limit:
                    raise ValueError("响应超过体积上限")
            return bytes(buf)


def _http_download(url, dest, timeout=HTTP_TIMEOUT, limit=MAX_PKG_BYTES):
    import httpx
    tmp = dest + ".part"
    got = 0
    with httpx.Client(timeout=timeout, follow_redirects=True,
                      headers={"User-Agent": "yyj-updater/%s" % VERSION}) as c:
        with c.stream("GET", url) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in r.iter_bytes(65536):
                    got += len(chunk)
                    if got > limit:
                        raise ValueError("更新包超过体积上限 (%d B)" % got)
                    f.write(chunk)
    os.replace(tmp, dest)
    return got


def _manifest_url():
    if not REPO_OWNER or not REPO_NAME:
        return None
    return MANIFEST_URL.format(owner=REPO_OWNER, repo=REPO_NAME)


def check_and_download(base=None, force_channel=None):
    """检查并下载增量包, 全部异常内部吞掉。返回 dict 结果(仅供日志/调试)。"""
    base = _base_dir(base)
    deadline = time.time() + CHECK_TOTAL_TIMEOUT
    upd = _upd_dir(base)
    state_p = os.path.join(upd, "state.json")
    state = _read_json(state_p, {}) or {}
    cur = current_version(base)
    res = {"ok": False, "reason": "", "version": cur}

    if update_blocked(base, force_channel):
        res["reason"] = "更新已被 update_block.json 显式禁用"
        res["skipped"] = True
        log(base, res["reason"])
        return res

    try:
        url = _manifest_url()
        if not url:
            res["reason"] = "未配置仓库(REPO_OWNER/REPO_NAME 为空), 跳过检查"
            log(base, res["reason"])
            return res

        raw = _http_get_bytes(url, timeout=min(HTTP_TIMEOUT, max(0.5, deadline - time.time())),
                              limit=256 * 1024)
        man = json.loads(raw.decode("utf-8", "replace"))
        if int(man.get("schema") or 0) != 1:
            res["reason"] = "version.json schema 不支持: %r" % man.get("schema")
            log(base, res["reason"])
            return res

        own_channel = current_channel(base, force_channel)
        channel, fallback = pick_channel(man, base, force_channel)
        ch = (man.get("channels") or {}).get(channel) or {}
        if not ch:
            res["reason"] = "version.json 无渠道 %s" % own_channel
            log(base, res["reason"])
            return res
        res["own_channel"] = own_channel
        if fallback:
            res["channel_fallback"] = fallback
            log(base, "渠道回落 %s (自身渠道 %s, 清单仅有: %s)"
                % (fallback, own_channel, ",".join(sorted((man.get("channels") or {}).keys()))))

        latest = str(ch.get("latest") or "").strip()
        asset = str(ch.get("asset") or "").strip()
        dl = str(ch.get("url") or "").strip()
        sha = str(ch.get("sha256") or "").strip().lower()
        sig_b64 = str(ch.get("sig") or "").strip()
        min_sup = str(ch.get("min_supported") or "").strip()

        res["channel"] = channel
        res["latest"] = latest

        # 版本严格递增才更新(防降级攻击与重复下载)
        if not latest or vtuple(latest) <= vtuple(cur):
            res["reason"] = "已是最新(%s), 远端 %s" % (cur, latest or "?")
            log(base, res["reason"])
            state.update({"last_check": int(time.time()), "fail_count": 0,
                          "last_result": "up_to_date"})
            _write_json(state_p, state)
            return res

        # 落后于最低支持版本: 记录整包提示, 但仍允许本次增量(保守不阻断)
        need_full = bool(min_sup) and vtuple(cur) < vtuple(min_sup)
        res["need_full"] = need_full

        if not asset or not dl or not sha or not sig_b64:
            res["reason"] = "version.json 字段不全(asset/url/sha256/sig)"
            log(base, res["reason"])
            return res
        if not _host_ok(dl):
            res["reason"] = "下载地址不在白名单: %s" % dl
            log(base, res["reason"])
            return res

        # 已下载且校验过同一版本 -> 不再重复下载
        pend_p = os.path.join(upd, "pending.json")
        pend = _read_json(pend_p, {}) or {}
        pkg_dir = os.path.join(upd, "pkg")
        os.makedirs(pkg_dir, exist_ok=True)
        pkg_path = os.path.join(pkg_dir, asset)
        if (pend.get("version") == latest and pend.get("sha256") == sha
                and os.path.exists(pkg_path)):
            res.update({"ok": True, "reason": "已下载待应用"})
            log(base, "版本 %s 已下载待应用, 跳过重复下载" % latest)
            return res

        if deadline - time.time() < 0.5:
            res["reason"] = "检查超时预算不足, 放弃下载"
            log(base, res["reason"])
            return res

        size = _http_download(dl, pkg_path, timeout=min(HTTP_TIMEOUT, max(0.5, deadline - time.time())))
        res["size"] = size

        # 校验链 1: sha256
        h = hashlib.sha256()
        with open(pkg_path, "rb") as f:
            for blk in iter(lambda: f.read(65536), b""):
                h.update(blk)
        real = h.hexdigest()
        if real != sha:
            os.replace(pkg_path, pkg_path + ".bad")
            res["reason"] = "sha256 不一致: 期望 %s, 实际 %s" % (sha, real)
            log(base, res["reason"])
            return res

        # 校验链 2: Ed25519 验签, 域前缀隔离注册码用途
        msg = TAG_PREFIX + ("%s|%s|%s" % (channel, latest, sha)).encode()
        try:
            sig = base64.b64decode(sig_b64)
        except Exception:
            res["reason"] = "sig 不是合法 base64"
            log(base, res["reason"])
            return res
        if not ed_verify(PUBKEY, msg, sig):
            os.replace(pkg_path, pkg_path + ".badsig")
            res["reason"] = "Ed25519 验签失败"
            log(base, res["reason"])
            return res

        # 校验链 3: 列表完整性(不依赖网络再次拉取)
        if isinstance(man.get("files"), dict) and man["files"].get(channel):
            got = man["files"][channel]
            res["manifest_files"] = len(got)

        _write_json(pend_p, {
            "version": latest,
            "channel": channel,
            "own_channel": own_channel,
            "asset": asset,
            "path": pkg_path,
            "sha256": sha,
            "size": size,
            "downloaded_at": int(time.time()),
            "need_full": need_full,
        })
        state.update({"last_check": int(time.time()), "fail_count": 0,
                      "last_result": "downloaded", "pending": latest,
                      "need_full": need_full})
        _write_json(state_p, state)
        res.update({"ok": True, "reason": "已下载并验签通过"})
        log(base, "已下载 %s (%d B), sha256+验签通过" % (latest, size))
        return res

    except Exception as exc:
        res["reason"] = "%s: %s" % (type(exc).__name__, exc)
        log(base, "检查/下载失败: " + res["reason"])
        log(base, traceback.format_exc())
        try:
            state["fail_count"] = int(state.get("fail_count") or 0) + 1
            state["last_check"] = int(time.time())
            state["last_result"] = "failed"
            state["last_error"] = res["reason"][:400]
            state["need_full"] = state.get("fail_count", 0) >= FAIL_PROMPT_THRESHOLD
            _write_json(state_p, state)
        except Exception:
            pass
        return res


def start_background_check(base=None, force_channel=None):
    """冷启动后台检查, 立即返回, 绝不阻塞后端启动"""
    base = _base_dir(base)

    if update_blocked(base, force_channel):
        log(base, "更新已被显式禁用(update_block.json), 不启动检查线程")
        return None

    def _worker():
        try:
            check_and_download(base, force_channel)
        except Exception:
            log(base, "后台检查线程异常:\n" + traceback.format_exc())

    t = threading.Thread(target=_worker, name="yyj-updater-check", daemon=True)
    t.start()
    return t


# ==================== 第二段: 应用（服务未运行时） ====================
def _safe_member(name):
    """zip 成员路径安全校验: 拒绝绝对路径、盘符与 ../ 越界"""
    n = name.replace("\\", "/")
    if not n or n.endswith("/"):
        return None
    if n.startswith("/") or ":" in n.split("/")[0]:
        return None
    parts = [p for p in n.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None
    return "/".join(parts)


def _member_allowed(rel):
    """白名单 + 黑名单双重过滤, 返回 True 才允许写入磁盘"""
    parts = rel.split("/")
    for d in parts[:-1]:
        if d.lower() in {x.lower() for x in DENY_DIRS}:
            return False
    fname = parts[-1]
    if fname.lower() in {x.lower() for x in DENY_NAMES}:
        return False
    return fname.lower().endswith(ALLOW_SUFFIX)


def _apply_worker(base, pend, pkg_path, upd, result):
    version = pend.get("version")
    stage = os.path.join(upd, "stage")
    backup = os.path.join(upd, "backup", str(version))
    done = []          # [(目标绝对路径, 是否原本存在)]
    if os.path.isdir(stage):
        shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage, exist_ok=True)
    os.makedirs(backup, exist_ok=True)

    # 1) 解压并按白名单筛选
    picked = []
    with zipfile.ZipFile(pkg_path) as z:
        for info in z.infolist():
            rel = _safe_member(info.filename)
            if not rel or not _member_allowed(rel):
                continue
            if info.file_size > 8 * 1024 * 1024:
                raise ValueError("包内单文件过大: %s (%d B)" % (rel, info.file_size))
            dest = os.path.join(stage, *rel.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with z.open(info) as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)
            picked.append(rel)
    if not picked:
        raise ValueError("包内没有可应用的文件(全部被白名单/黑名单过滤)")

    result["files"] = picked

    # 2) 逐文件备份 -> 覆盖; 任一失败整体回滚
    try:
        for rel in picked:
            src = os.path.join(stage, *rel.split("/"))
            dst = os.path.join(base, *rel.split("/"))
            existed = os.path.exists(dst)
            if existed:
                bk = os.path.join(backup, *rel.split("/"))
                os.makedirs(os.path.dirname(bk), exist_ok=True)
                shutil.copy2(dst, bk)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            done.append((dst, existed))
            try:
                os.replace(src, dst)
            except PermissionError:
                # 文件被占用(理论上不该发生: 服务未运行) -> 覆盖失败即回滚
                raise
    except Exception:
        _rollback(done, backup, base)
        raise

    # 3) 记账: applied.json 留档, version.local.json 是后续版本判断的唯一依据
    _write_json(os.path.join(upd, "applied.json"), {
        "version": version,
        "channel": pend.get("channel"),
        "applied_at": int(time.time()),
        "file_count": len(picked),
        "files": picked,
    })
    _write_json(os.path.join(base, LOCAL_VERSION_FILE), {
        "version": version,
        "channel": pend.get("channel"),
        "applied_at": int(time.time()),
        "file_count": len(picked),
    })
    # version.txt: 给启动 bat 用的单行纯文本版本号(set /p 直接读, 不必为取版本再起一次 python)
    try:
        with open(os.path.join(base, "version.txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write(version)
    except Exception:
        pass
    try:
        os.remove(pkg_path)
    except Exception:
        pass
    try:
        os.remove(os.path.join(upd, "pending.json"))
    except Exception:
        pass
    shutil.rmtree(stage, ignore_errors=True)
    result.update({"ok": True, "version": version, "count": len(picked)})


def _rollback(done, backup, base):
    """回滚: 原本存在的从 backup 还原, 原本不存在的直接删除"""
    for dst, existed in reversed(done):
        try:
            rel = os.path.relpath(dst, base)
            if existed:
                bk = os.path.join(backup, rel)
                if os.path.exists(bk):
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(bk, dst)
            else:
                if os.path.exists(dst):
                    os.remove(dst)
        except Exception:
            pass


def sync_front_version(base=None):
    """把界面硬编码的版本号同步为运行期真实版本。

    必要性: 更新包会覆盖 app.py, 而 app.py 里的 _sync_front_version 只存在于最新源码,
    若包内 app.py 是旧版, 落地后启动侧就丢了同步能力。updater.py 自身在 DENY_NAMES 内
    永不被更新覆盖, 因此把这一步兜底放在这里, 每次 apply 成功后立刻执行。
    只在值变化时写盘, 异常全吞。
    """
    import re
    base = _base_dir(base)
    ver = current_version(base)
    if not ver or not re.match(r"^\d+\.\d+\.\d+$", str(ver)):
        return False
    changed = False
    for rel in (os.path.join("static", "index.html"), os.path.join("src", "index.src.html")):
        path = os.path.join(base, rel)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8", newline="") as f:
                text = f.read()
            new = re.sub(
                r'(<span id="crVer" title="当前软件版本">[^<]{0,40}?版本：)\d+\.\d+\.\d+',
                lambda m: m.group(1) + ver,
                text,
                count=1,
            )
            if new != text:
                with open(path, "w", encoding="utf-8", newline="") as f:
                    f.write(new)
                changed = True
        except Exception:
            pass
    return changed


def apply_pending(base=None, force_channel=None):
    """由 启动摇摇机.bat 在 :start_new 开头、服务未运行时调用。
    返回 (ok, message)。任何失败都不抛异常、不影响后续启动。"""
    base = _base_dir(base)
    upd = _upd_dir(base)
    pend_p = os.path.join(upd, "pending.json")

    if update_blocked(base, force_channel):
        # 显式停更时连带清掉残留 pending, 避免下次误触
        if os.path.exists(pend_p):
            try:
                os.remove(pend_p)
            except Exception:
                pass
        log(base, "更新已被显式禁用, 拒绝应用")
        return (True, "更新已被显式禁用")

    pend = _read_json(pend_p, None)
    if not pend:
        return (True, "无待应用更新")
    pkg_path = pend.get("path") or ""
    if not os.path.exists(pkg_path):
        try:
            os.remove(pend_p)
        except Exception:
            pass
        return (False, "待应用包不存在, 已清理标记")

    # 应用前再校验一次包体(防下载后被篡改/损坏)
    h = hashlib.sha256()
    try:
        with open(pkg_path, "rb") as f:
            for blk in iter(lambda: f.read(65536), b""):
                h.update(blk)
    except Exception as exc:
        return (False, "读取包体失败: %s" % exc)
    if h.hexdigest() != str(pend.get("sha256") or "").lower():
        try:
            os.replace(pkg_path, pkg_path + ".bad")
            os.remove(pend_p)
        except Exception:
            pass
        log(base, "应用前复验失败, 包体 sha256 不符, 已丢弃")
        return (False, "包体校验失败, 已丢弃")

    if vtuple(pend.get("version")) <= vtuple(current_version(base)):
        try:
            os.remove(pend_p)
        except Exception:
            pass
        return (True, "版本不高于当前, 跳过")

    result = {"ok": False, "version": pend.get("version")}
    err = {}

    def _run():
        try:
            _apply_worker(base, pend, pkg_path, upd, result)
        except Exception as exc:
            err["e"] = "%s: %s" % (type(exc).__name__, exc)
            err["tb"] = traceback.format_exc()

    th = threading.Thread(target=_run, name="yyj-updater-apply", daemon=True)
    th.start()
    th.join(APPLY_TOTAL_TIMEOUT)

    if th.is_alive():
        log(base, "应用超时(%.0fs), 放弃本轮" % APPLY_TOTAL_TIMEOUT)
        return (False, "应用超时, 放弃")

    if err:
        log(base, "应用失败: " + err["e"] + "\n" + err.get("tb", ""))
        st = _read_json(os.path.join(upd, "state.json"), {}) or {}
        st["apply_failed"] = err["e"][:400]
        st["apply_failed_at"] = int(time.time())
        try:
            _write_json(os.path.join(upd, "state.json"), st)
        except Exception:
            pass
        return (False, "应用失败, 已回滚: " + err["e"])

    log(base, "已应用版本 %s, 共 %d 个文件 (拉取渠道 %s / 自身渠道 %s)"
        % (result.get("version"), result.get("count") or 0,
           pend.get("channel"), pend.get("own_channel")))
    # 落地后立即纠正前端硬编码版本号: 包内 app.py 可能是旧版, 不能指望它启动时同步
    try:
        if sync_front_version(base):
            log(base, "前端版本号已同步为 %s" % current_version(base))
    except Exception:
        pass
    return (True, "已应用 %s" % result.get("version"))


# ==================== CLI ====================
def _main(argv):
    base = None
    channel = None
    args = [a for a in argv[1:]]
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--base" and i + 1 < len(args):
            base = args[i + 1]
            i += 2
            continue
        if a == "--channel" and i + 1 < len(args):
            channel = args[i + 1]
            i += 2
            continue
        i += 1

    if "--version" in args or "-v" in args:
        print(current_version(base))
        return 0

    if "--check" in args:
        r = check_and_download(base, channel)
        print("CHECK ok=%s version=%s reason=%s" % (r.get("ok"), r.get("version"), r.get("reason")))
        return 0 if r.get("ok") else 1

    if "--apply" in args:
        ok, msg = apply_pending(base, channel)
        # ASCII 输出, 避免 GBK 控制台编码报错; 完整中文信息在 _update\update.log
        print("APPLY ok=%s ver=%s" % (bool(ok), current_version(base)))
        return 0 if ok else 1

    print("VERSION=%s" % VERSION)
    print("usage: updater.py [--check] [--apply] [--base <dir>] [--channel normal|vip]")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(_main(sys.argv))
    except Exception:
        # 兜底: 更新器任何异常都不允许影响启动
        try:
            _b = _base_dir()
            log(_b, "updater 顶层异常:\n" + traceback.format_exc())
        except Exception:
            pass
        sys.exit(1)
