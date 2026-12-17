# -*- coding: utf-8 -*-
"""摇摇机 · 启动加载器

后端核心逻辑已使用 Nuitka 编译为 backend.cp313-win_amd64.pyd(二进制扩展模块),
本文件仅承担: 环境校验 -> 加载扩展模块 -> 调用入口 main()。
改动业务逻辑请修改 src/backend_src.py 后重新编译, 勿直接改本文件。
"""
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)


def _check_python():
    """扩展模块按 CPython 3.13 的 ABI 编译, 版本不符会直接加载失败, 此处前置拦下并给出可读提示"""
    if sys.version_info[:2] != (3, 13):
        raise SystemExit(
            "摇摇机需要 Python 3.13 运行, 当前为 %d.%d.%d。\n"
            "请先运行「首次安装.bat」安装内置 Python 3.13 后再启动。"
            % (sys.version_info[0], sys.version_info[1], sys.version_info[2])
        )


def _start_updater_check():
    """冷启动后台检查更新。

    2026-12-07 起 VIP 包同样携带 updater.py; VIP 目录在清单无 vip 渠道时自动回落到
    normal 渠道拉普通增量包, VIP 身份由 vip.json + 启动脚本 YYJ_FORCE_VERSION 维持,
    二者都在 updater 的 DENY_NAMES 内、永不被覆盖。
    全程吞掉异常: 更新链路任何故障都不得影响软件正常启动。
    """
    try:
        import updater
        updater.start_background_check()
    except Exception:
        pass


def _read_version():
    """读取本目录真实版本: version.local.json > version.txt > 环境变量 YYJ_VERSION; 取不到返回空串"""
    import json

    try:
        p = os.path.join(BASE, "version.local.json")
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                v = str((json.load(f) or {}).get("version") or "").strip()
            if v:
                return v
    except Exception:
        pass
    try:
        p = os.path.join(BASE, "version.txt")
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                v = f.readline().strip()
            if v:
                return v
    except Exception:
        pass
    return (os.environ.get("YYJ_VERSION") or "").strip()


def _sync_front_version():
    """把界面上的版本号同步为本目录真实版本, 只在值变化时写盘。

    只作用于本目录的 static/index.html 与 src/index.src.html;
    其它目录(如自动摇摇)不参与, 版本号保持各自启动脚本里的固定值。
    全过程吞掉异常: 版本号同步失败不得影响软件启动。
    """
    import re

    ver = _read_version()
    if not ver or not re.match(r"^\d+\.\d+\.\d+$", ver):
        return
    for rel in (os.path.join("static", "index.html"), os.path.join("src", "index.src.html")):
        path = os.path.join(BASE, rel)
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
        except Exception:
            pass


def main():
    _check_python()
    _sync_front_version()
    _start_updater_check()
    try:
        import backend
    except ImportError as exc:
        raise SystemExit(
            "后端组件 backend.cp313-win_amd64.pyd 加载失败: %s\n"
            "请运行「一键修复.bat」重建运行环境。" % exc
        )
    backend.main()


if __name__ == "__main__":
    main()
