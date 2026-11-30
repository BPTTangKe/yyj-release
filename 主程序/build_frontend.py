# -*- coding: utf-8 -*-
"""static/index.html 前端混淆构建脚本(2026-11-06)

背景(对应「二、反编译防护」2.2 条):
  改造前 static/index.html 是纯文本明文, 任何拿到安装包的人直接打开就能看到全部 API 端点、
  抖音直播间 URL 构造方式和观众头像获取逻辑。加一层混淆/Terser 压缩后, 阅读与直接抄袭成本
  明显抬高(变量名全部变成单字母、注释清空、表达式被重写、整体压成单行)。

工程约定(重要):
  * 明文源 = src/index.src.html     <<< 以后改前端请改这个文件
  * 发布产物 = static/index.html    <<< 由本脚本生成, 不要手改
  * src 目录在 pack_new_pc.py 的 SKIP_DIRS 里, 明文源不会被打进发布包

保留名(reserved)说明:
  混淆会重命名顶层声明, 以下名字一旦改名就会断链, 必须原样保留:
    toggleLimitOverlay / closeVpToast / submitVideoSerial  —— HTML 内联 onclick 直接写死了函数名
    API                                                    —— 第二个 script 块引用
    _breathPhase                                           —— 代码里显式写 window._breathPhase

用法:
  python build_frontend.py                  # 主线
  python build_frontend.py --src VIP\\avatar-lottery
  python build_frontend.py --src avatar-lottery --no-mangle-toplevel   # 出问题时的降级档
"""
import argparse
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(r"D:\_抖音\摇摇机\主程序")
RESERVED = ["toggleLimitOverlay", "closeVpToast", "submitVideoSerial", "API", "_breathPhase"]
SCRIPT_RE = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.S | re.I)

# terser 运行环境: 放构建临时目录, 首次使用自动安装(只需一次, 后续复用)
TERSER_ENV = Path(os.environ.get("TEMP", "")) / "yyj_terser_env"
MINIFY_JS = r"""
// terser Node API 封装: 从 stdin 读 {code,reserved,toplevel}, 向 stdout 写压缩结果
const path = require('path');
const modPath = process.env.TERSER_MOD + '/node_modules/terser';
const { minify } = require(modPath);
let buf = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', d => buf += d);
process.stdin.on('end', async () => {
  const req = JSON.parse(buf);
  const opts = {
    compress: { passes: 2 },
    mangle: req.toplevel ? { toplevel: true, reserved: req.reserved } : { toplevel: false },
    format: { comments: false },
    module: false,
  };
  try {
    const out = await minify(req.code, opts);
    if (out.error) throw out.error;
    process.stdout.write(out.code);
  } catch (e) {
    process.stderr.write('terser: ' + (e && e.message ? e.message : String(e)));
    process.exit(1);
  }
});
"""


def _ensure_terser():
    """确保 terser 已装在 TERSER_ENV 下, 返回该目录"""
    marker = TERSER_ENV / "node_modules" / "terser" / "package.json"
    if marker.is_file():
        return TERSER_ENV
    TERSER_ENV.mkdir(parents=True, exist_ok=True)
    print(f"首次运行: 安装 terser 到 {TERSER_ENV} ...")
    r = subprocess.run(["npm.cmd", "install", "terser@5.51.2", "--no-audit", "--no-fund",
                        "--loglevel=error", "--prefix", str(TERSER_ENV)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0 or not marker.is_file():
        print((r.stderr or "")[-1500:])
        raise SystemExit("terser 安装失败(检查 npm / 网络)")
    return TERSER_ENV


def terser(src_js: str, toplevel: bool = True) -> str:
    env = _ensure_terser()
    mjs = env / "minify.js"
    if not mjs.is_file():
        mjs.write_text(MINIFY_JS, encoding="utf-8")
    payload = json.dumps({"code": src_js, "reserved": RESERVED, "toplevel": toplevel})
    r = subprocess.run(["node", str(mjs)], input=payload, capture_output=True,
                       text=True, encoding="utf-8", errors="replace",
                       env={**os.environ, "TERSER_MOD": str(env)})
    if r.returncode != 0 or not (r.stdout or "").strip():
        print("--- terser stderr ---\n", (r.stderr or "")[-2000:])
        raise SystemExit("terser 失败")
    return r.stdout


def build(proj: Path, toplevel: bool = True):
    src_html = proj / "src" / "index.src.html"
    out_html = proj / "static" / "index.html"
    if not src_html.is_file():
        if not out_html.is_file():
            raise SystemExit(f"既没有明文源 {src_html}, 也没有 {out_html}")
        src_html.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(out_html, src_html)
        print(f"初始化明文源: {src_html}  ({src_html.stat().st_size} B)")
    text = src_html.read_text(encoding="utf-8")

    stats = []

    def repl(m):
        attrs, js = m.group(1), m.group(2)
        if not js.strip():
            return m.group(0)
        before = len(js)
        minified = terser(js, toplevel).strip()
        stats.append((before, len(minified)))
        return f"<script{attrs}>{minified}</script>"

    new = SCRIPT_RE.sub(repl, text)
    out_html.write_text(new, encoding="utf-8")
    tb = sum(s[0] for s in stats); ta = sum(s[1] for s in stats)
    print(f"源文件   : {src_html}  ({len(text)} 字符)")
    print(f"脚本块   : {len(stats)} 个, JS {tb} -> {ta} 字符 ({ta*100//max(tb,1)}%)")
    print(f"产物     : {out_html}  ({len(new)} 字符)")
    return new


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="avatar-lottery")
    ap.add_argument("--no-mangle-toplevel", action="store_true", help="降级: 不重命名顶层声明")
    a = ap.parse_args()
    proj = (ROOT / a.src) if not Path(a.src).is_absolute() else Path(a.src)
    build(proj, toplevel=not a.no_mangle_toplevel)


if __name__ == "__main__":
    main()

