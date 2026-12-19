# -*- coding: utf-8 -*-
"""按用户名调用 Sherlock，只检索主流公开平台。

只由用户打开会话时触发；外层负责每个会话只检索一次。这里不读写配置文件，
不打开浏览器，只运行 Sherlock 并把找到的公开主页解析回来。
"""
from __future__ import annotations

import importlib.util
import locale
import os
import re
import shutil
import subprocess
import sys

_FOUND = re.compile(r"^\[\+\]\s*([^:]+?):\s*(https?://\S+)\s*$")
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)?)")

# 只查常见主流平台，避免默认的数百个站点拖慢检索并产生大量噪音。
MAINSTREAM_SITES = (
    "GitHub",
    "Twitter",
    "Instagram",
    "YouTube",
    "Reddit",
    "TikTok",
    "LinkedIn",
    "Telegram",
    "Pinterest",
    "threads",
    "Bluesky",
)


class SherlockUnavailable(RuntimeError):
    """没有安装 Sherlock，或者无法启动它。"""


def _decode_output(raw) -> str:
    """解码子进程输出；Windows 上 Sherlock 可能按 GBK 写标准输出。"""
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    encodings = []
    for encoding in ("utf-8", locale.getpreferredencoding(False), "gb18030", "cp936"):
        if encoding and encoding.lower() not in {item.lower() for item in encodings}:
            encodings.append(encoding)
    for encoding in encodings:
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


def _command_prefix() -> list[str]:
    """优先使用与当前解释器同目录的 sherlock，再用 python -m。"""
    if getattr(sys, "frozen", False):
        executable = shutil.which("sherlock")
        if not executable:
            raise SherlockUnavailable("未找到 sherlock 命令，请重新安装本程序的依赖。")
        return [executable]
    if importlib.util.find_spec("sherlock_project") is None:
        raise SherlockUnavailable("未安装 sherlock-project，请重新安装 requirements.txt 中的依赖。")
    return [sys.executable, "-m", "sherlock_project"]


def parse_found(stdout: str) -> list[dict]:
    """解析 Sherlock 的 ``[+] 站点: URL`` 行；保留顺序并去重。"""
    found: list[dict] = []
    seen: set[str] = set()
    for raw in (stdout or "").splitlines():
        line = _ANSI.sub("", raw).strip()
        match = _FOUND.match(line)
        if not match:
            continue
        site, url = match.group(1).strip(), match.group(2).strip()
        if not site or url in seen or "\ufffd" in site or "\ufffd" in url:
            continue
        seen.add(url)
        found.append({"site": site, "url": url})
    return found


def lookup(username: str, *, site_timeout: float = 5.0, overall_timeout: float = 180.0) -> list[dict]:
    """运行 Sherlock 并返回 ``[{"site": ..., "url": ...}]``。

    这是阻塞调用，调用方应放在后台线程。命令失败、超时或没有输出完成标记时
    抛异常；正常结束但没有命中时返回空列表（Sherlock 找不到也会正常结束）。
    """
    username = str(username or "").strip()
    if not username:
        raise ValueError("没有可用于检索的会话显示名。")
    command = _command_prefix() + [
        "--print-found", "--no-color",
        "--timeout", str(max(1, int(site_timeout))),
    ]
    for site in MAINSTREAM_SITES:
        command.extend(["--site", site])
    command.append(username)
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    try:
        completed = subprocess.run(
            command, capture_output=True, timeout=max(1.0, float(overall_timeout)),
            creationflags=creationflags, env=env,
        )
    except FileNotFoundError as exc:
        raise SherlockUnavailable("未找到 sherlock 可执行文件。") from exc
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError("Sherlock 检索超时。") from exc
    stdout = _decode_output(completed.stdout)
    stderr = _decode_output(completed.stderr)
    # Sherlock 某些版本在缺少结果时仍返回 0；用完成标记判断是否真的跑完。
    if "Search completed" not in stdout and "Search completed" not in stderr:
        detail = (stderr or stdout).strip().splitlines()
        message = detail[-1] if detail else "Sherlock 没有正常完成。"
        raise RuntimeError(message[:300])
    return parse_found(stdout)
