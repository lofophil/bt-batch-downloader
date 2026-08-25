#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BT 下载器 —— 打包脚本
把 bt_downloader_gui.py 打包成 Windows 免安装程序。
由 build.bat 调用，也可以直接运行: python build_exe.py
"""

import os
import sys
import shutil
import struct
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "bt_downloader_gui.py"
LOG = HERE / "build_log.txt"
APP = "BTDownloader"

log_fp = None


def say(msg=""):
    print(msg, flush=True)
    if log_fp:
        log_fp.write(msg + "\n")
        log_fp.flush()


def run(cmd, desc):
    """执行命令，输出实时写入日志，只在屏幕上显示结果。"""
    say(f"    -> {desc} ...")
    if log_fp:
        log_fp.write(f"\n$ {' '.join(cmd)}\n")
        log_fp.flush()
    try:
        p = subprocess.run(cmd, stdout=log_fp, stderr=subprocess.STDOUT, text=True)
    except FileNotFoundError as e:
        say(f"    [X] 命令无法执行: {e}")
        return False
    if p.returncode != 0:
        say(f"    [X] 失败 (返回码 {p.returncode})")
        return False
    say("       OK")
    return True


MIRROR = "https://pypi.tuna.tsinghua.edu.cn/simple"


def pip_install(pkg, desc, optional=False):
    """先走默认源，失败自动换清华镜像重试一次。"""
    base = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check"]
    if run(base + [pkg], desc):
        return True
    say("       默认源失败，改用清华镜像重试 ...")
    if run(base + ["-i", MIRROR, "--trusted-host", "pypi.tuna.tsinghua.edu.cn", pkg],
           f"{desc}（镜像源）"):
        return True
    return False


def fail(msg):
    say()
    say("=" * 62)
    say("  打包失败")
    say("=" * 62)
    say(msg)
    say()
    say(f"完整日志: {LOG}")
    return 1


def main():
    global log_fp
    log_fp = open(LOG, "w", encoding="utf-8")

    say("=" * 62)
    say("  BT 批量下载器 —— 打包工具")
    say("=" * 62)
    say(f"工作目录: {HERE}")
    say()

    # ---- 0. Python 环境 ----
    say("[0/4] 检查 Python 环境")
    bits = struct.calcsize("P") * 8
    say(f"    版本: {sys.version.split()[0]}   位数: {bits} 位")
    if bits != 64:
        return fail(
            f"当前是 {bits} 位 Python，但 libtorrent 只提供 64 位版本。\n"
            "请到 python.org 下载 Windows installer (64-bit) 重装。"
        )
    if sys.version_info < (3, 8):
        return fail("Python 版本过低，请升级到 3.9 以上。")
    say("       OK")

    # ---- 1. 源码 ----
    say()
    say("[1/4] 检查源码文件")
    if not SRC.exists():
        return fail(
            f"找不到 {SRC.name}\n"
            f"请确认它和本脚本在同一个文件夹里。\n"
            f"当前文件夹内容: {[p.name for p in HERE.iterdir()][:20]}"
        )
    say(f"    找到 {SRC.name} ({SRC.stat().st_size // 1024} KB)")
    say("       OK")

    # ---- 2. 依赖 ----
    say()
    say("[2/4] 安装依赖（首次约 1-3 分钟，请耐心等待）")

    if not pip_install("libtorrent", "安装 libtorrent"):
        return fail("libtorrent 安装失败（默认源和清华镜像都试过了）。常见原因：\n"
                    "  1) Python 版本太新，还没有对应的 wheel —— 建议用 3.11 或 3.12；\n"
                    "  2) 网络被防火墙/代理拦截；\n"
                    "  3) 32 位 Python（本脚本已检查过，应该不是）。\n"
                    "详细报错见 build_log.txt 末尾。")

    if not pip_install("pyinstaller", "安装 pyinstaller"):
        return fail("pyinstaller 安装失败，请查看日志。")

    has_dnd = pip_install("tkinterdnd2", "安装 tkinterdnd2（拖拽支持，可选）")
    if not has_dnd:
        say("       (可选组件，跳过。程序仍可用，只是不支持拖拽)")

    # ---- 2.5 导入自检 ----
    say()
    say("    验证模块导入")
    check = subprocess.run(
        [sys.executable, "-c",
         "import libtorrent, tkinter; print(libtorrent.__version__)"],
        capture_output=True, text=True)
    if check.returncode != 0:
        if log_fp:
            log_fp.write(check.stdout + check.stderr)
        err = (check.stderr or "").strip()
        if "tkinter" in err:
            return fail("tkinter 缺失。重装 Python 时请勾选 "
                        "'tcl/tk and IDLE' 组件。")
        return fail(f"模块导入失败：\n{err[:500]}")
    say(f"    libtorrent {check.stdout.strip()}   tkinter 正常")
    say("       OK")

    # ---- 3. 打包 ----
    onefile = "--onefile" in sys.argv
    mode_txt = "单文件版 (BTDownloader.exe 独立一个文件)" if onefile \
        else "文件夹版 (exe + _internal)"
    say()
    say("[3/4] 开始打包")
    say(f"    模式: {mode_txt}")
    if onefile:
        say("    提示: 单文件版每次启动需先解压到临时目录，会慢 5-15 秒，")
        say("          且被杀毒软件误报的概率明显更高。")
    say("    这一步需要 2-5 分钟，屏幕会长时间没有输出，属于正常现象。")
    say("    请不要用鼠标点击本窗口内部，否则进程会被冻结。")

    for d in ("build", "dist"):
        if (HERE / d).exists():
            shutil.rmtree(HERE / d, ignore_errors=True)
    spec = HERE / f"{APP}.spec"
    if spec.exists():
        spec.unlink()

    cmd = [sys.executable, "-m", "PyInstaller",
           "--noconfirm",
           "--onefile" if onefile else "--onedir",
           "--windowed",            # 不弹黑窗口
           "--name", APP,
           "--collect-binaries", "libtorrent",
           "--hidden-import", "libtorrent",
           # 剔除用不上的大块头，减小体积
           "--exclude-module", "numpy",
           "--exclude-module", "pandas",
           "--exclude-module", "matplotlib",
           "--exclude-module", "PIL",
           "--exclude-module", "scipy",
           "--exclude-module", "pytest",
           "--distpath", str(HERE / "dist"),
           "--workpath", str(HERE / "build"),
           "--specpath", str(HERE)]
    if has_dnd:
        cmd += ["--collect-all", "tkinterdnd2"]
    cmd.append(str(SRC))

    if not run(cmd, "PyInstaller 构建"):
        return fail("构建失败，请把 build_log.txt 最后 30 行发出来。")

    # ---- 4. 验收 ----
    say()
    say("[4/4] 检查产物")
    if onefile:
        exe = HERE / "dist" / f"{APP}.exe"
        out_dir = HERE / "dist"
    else:
        out_dir = HERE / "dist" / APP
        exe = out_dir / f"{APP}.exe"

    if not exe.exists():
        return fail(
            "构建命令跑完了，但找不到 exe 文件。\n"
            "最可能是被杀毒软件（尤其 360）当成木马删掉了。\n"
            "请打开 360 的「恢复区 / 隔离沙箱」，找到并恢复它，\n"
            "然后把该文件夹加入信任列表后重新打包。")

    if onefile:
        size_mb = exe.stat().st_size / 1024 / 1024
        say(f"    {exe.name}   {size_mb:.1f} MB（单个文件）")
    else:
        size_mb = sum(f.stat().st_size for f in out_dir.rglob("*")
                      if f.is_file()) / 1024 / 1024
        say(f"    {exe.name}   文件夹总大小 {size_mb:.1f} MB")

    say()
    say("=" * 62)
    say("  打包成功")
    say("=" * 62)
    if onefile:
        say(f"  单文件 exe: {exe}")
        say()
        say("  用法：把这一个 exe 复制到 F:\\360Downloads\\video\\ 下双击运行。")
        say("        下载内容保存在 exe 所在的那个目录。")
        say("        首次启动较慢（要解压），属正常现象。")
    else:
        say(f"  程序文件夹: {out_dir}")
        say(f"  启动文件:   {APP}.exe")
        say()
        say("  用法：把整个 BTDownloader 文件夹复制到")
        say("        F:\\360Downloads\\video\\ 下面，双击里面的 exe 运行。")
        say("        下载内容会保存在 exe 所在的那个目录。")
    say("=" * 62)

    try:
        os.startfile(str(out_dir))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    except Exception:
        import traceback
        tb = traceback.format_exc()
        print(tb)
        if log_fp:
            log_fp.write(tb)
    finally:
        if log_fp:
            log_fp.close()
    sys.exit(code)
