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

    仅普通版目录内有 updater.py; VIP 包不含该文件, 这里 import 失败即跳过, 天然没有更新能力。
    全程吞掉异常: 更新链路任何故障都不得影响软件正常启动。
    """
    try:
        import updater
        updater.start_background_check()
    except Exception:
        pass


def main():
    _check_python()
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
