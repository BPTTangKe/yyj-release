# -*- coding: utf-8 -*-
"""backend_src.py -> backend.cp313-win_amd64.pyd 标准构建脚本(2026-11-06)

为什么要有这个脚本:
  之前每次编译都是手敲一长串 Nuitka 参数, 漏一个参数(尤其是 --remove-output)就会把
  backend.build/ 中间产物留在磁盘上, 里面包含 .c/.h/.o 与完整的 Python 常量表,
  等于把源码又明文摊开一份。参数固化后不会再有"这次忘了加"的情况。

加固参数说明:
  中间产物清理              编译阶段不再传 --remove-output(见 NUITKA_ARGS 内 2026-11-19
                             注释), 改由本脚本 _purge_work() 编译后清理, 效果等同:
                             backend.build/ 里的 .c/.h/.obj 不留在磁盘上
  --python-flag=no_docstrings
                             丢弃 docstring, 减少二进制里可直接检索的说明性文本
  --lto=yes                  链接时优化, 跨编译单元内联, 减少可读函数符号
  --no-pyi-file              不产出 .pyi 类型存根(存根会把模块级 API 名全列出来)

用法:
  python build_backend.py                     # 编译主线 -> 写回 avatar-lottery/
  python build_backend.py --src VIP\\avatar-lottery
  python build_backend.py --src VIP\\avatar-lottery --out-dir <目录>   # 只编译不部署
"""
import argparse
import hashlib
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(r"D:\_抖音\摇摇机\主程序")
PY313 = Path(os.path.expandvars(r"%LOCALAPPDATA%\Programs\Python\Python313\python.exe"))
PYD_NAME = "backend.cp313-win_amd64.pyd"

NUITKA_ARGS = [
    # 2026-11-18 修正: Nuitka 4.3.5 已移除旧的 `--module` 开关, 改由 `--mode=module` 指定
    # 编译模式; 继续传 `--module` 会被静默忽略(只报 WARNING: --no-pyi-file has no effect
    # when neither --mode=module ...), 实际按 accelerated 模式编译, 随后在
    # MainControl 里 assert not os.path.exists(source_dir) 崩掉。--mode=module 新旧版本都支持。
    "--mode=module",
    "--assume-yes-for-downloads",
    "--no-pyi-file",
    # 2026-11-19 修正: 不再传 --remove-output。Nuitka 4.3.5 在 Windows 下删除
    # backend.build/ 时, 若有文件仍被占用(clcache/杀软/索引服务), removeDirectory 只删掉
    # 一部分, 随后 MainControl.py L1394 `assert not os.path.exists(source_dir)` 直接
    # AssertionError 崩溃 —— 此时 pyd 其实已链接完成落盘, 脚本却按 rc!=0 判失败, 表现为
    # "编译失败但目录里明明有 pyd"。改为编译阶段保留, 由本脚本编译后 _purge_work() 自行
    # 清理(带重试), 中间产物照样不落盘, 又不会误报失败。
    "--python-flag=no_docstrings",
    "--lto=yes",
    "--quiet",
]


def sha16(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16]


def _purge_work(work: Path, tries: int = 4) -> list:
    """清理编译工作目录(含 backend.build 中间产物, 内有 .c/.h/.obj 等于源码明文副本)。

    Windows 下刚链接完的 .obj/.lib 常被 clcache 或杀软短暂占用, 单次 rmtree 会半途失败,
    因此: 先清只读位 -> rmtree -> 每次失败后 sleep 0.8s 重试, 最多 tries 次。
    返回仍残留的顶层项名(空列表 = 清理干净)。
    """
    for i in range(tries):
        if not work.exists():
            return []
        try:
            for p in work.rglob("*"):
                try:
                    p.chmod(0o666)
                except Exception:
                    pass
            shutil.rmtree(work, ignore_errors=False)
        except Exception as exc:
            print(f"清理重试 {i + 1}/{tries}: {exc}")
            time.sleep(0.8)
            continue
        if not work.exists():
            return []
    return [p.name for p in work.iterdir()] if work.exists() else []


def build(src_dir: Path, out_dir: Path, port_check: int = 0) -> Path:
    src_py = src_dir / "src" / "backend_src.py"
    if not src_py.is_file():
        raise SystemExit(f"找不到源码: {src_py}")
    if not PY313.is_file():
        raise SystemExit(f"找不到 Python 3.13: {PY313}")

    work = Path(tempfile.mkdtemp(prefix="yyj_build_"))
    print(f"构建目录: {work}")
    shutil.copy2(src_py, work / "backend.py")
    print(f"源文件  : {src_py}  ({src_py.stat().st_size} B, sha {sha16(src_py)})")

    cmd = [str(PY313), "-m", "nuitka"] + NUITKA_ARGS + ["backend.py"]
    t0 = time.time()
    print("编译命令:", " ".join(cmd[1:]))
    r = subprocess.run(cmd, cwd=str(work), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")

    # rc!=0 但 pyd 已经落盘 = 链接其实成功, 失败点在收尾阶段(见 NUITKA_ARGS 注释里的
    # remove-output 断言崩溃)。此时不应误报编译失败, 只提示并继续走产物校验。
    pyd = work / PYD_NAME
    if r.returncode != 0 and pyd.is_file():
        print(f"[警告] Nuitka rc={r.returncode} 但 {PYD_NAME} 已产出, 按收尾阶段异常处理")
        print("--- stderr(tail) ---\n", (r.stderr or "")[-1200:])
    elif r.returncode != 0:
        print("--- stdout ---\n", (r.stdout or "")[-3000:])
        print("--- stderr ---\n", (r.stderr or "")[-3000:])
        raise SystemExit(f"Nuitka 编译失败(rc={r.returncode})")

    if not pyd.is_file():
        raise SystemExit(f"未产出 {PYD_NAME}, 实际目录内容: {[p.name for p in work.iterdir()]}")

    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / PYD_NAME
    shutil.copy2(pyd, dest)
    print(f"产出    : {dest}  ({dest.stat().st_size} B, sha {sha16(dest)})")
    print(f"耗时    : {time.time() - t0:.0f}s")

    # 中间产物清理: 由本脚本负责(不再依赖 --remove-output), 失败则明确告警残留路径
    leftover = _purge_work(work)
    if leftover:
        print(f"[警告] 中间产物未清干净, 请手动删除: {work}  残留: {leftover}")
    else:
        print("中间产物: 已清理(源码明文副本未残留在磁盘)")
    return dest


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="avatar-lottery", help="项目目录(含 src/backend_src.py)")
    ap.add_argument("--out-dir", default="", help="pyd 输出目录; 留空 = 直接写回项目目录")
    a = ap.parse_args()
    src_dir = (ROOT / a.src) if not Path(a.src).is_absolute() else Path(a.src)
    out_dir = Path(a.out_dir) if a.out_dir else src_dir
    build(src_dir, out_dir)


if __name__ == "__main__":
    main()
