# -*- coding: utf-8 -*-
"""迎风三号 · 云端发布入口（单端口 HTTP 服务）。

和另外两个入口的分工：

* ``app.py`` / ``start.bat`` —— 本机开发，绑 127.0.0.1，可开账号。
* ``serve.py``           —— 正式生产，要求 PostgreSQL、HTTPS、备份密钥等。
* ``cloud_app.py``（本文件）—— 发布成一个公开链接用的最小入口。

它做的事：

1. 绑定 ``0.0.0.0`` 并监听 ``PORT`` 环境变量（发布平台的要求）；
2. 关闭账号认证，打开链接即可使用；关闭平台 AI，访客在浏览器里填自己的
   LLM Key；关闭调试模式；
3. 不走 ``serve.py`` 的 ``validate()``，不要求 DATABASE_URL / 备份密钥 /
   HTTPS / 自定义邀请码；
4. 数据只用项目自带的 SQLite 文件 ``yingfeng.db``，不连任何外部数据库。

启动::

    PORT=5175 python cloud_app.py

发布时以本目录（``program/``）作为发布目录即可，工具会自动安装
``requirements.txt`` 并运行 ``python cloud_app.py``。

注意：云端是独立实例，和本机的 ``yingfeng.db`` 不会互相同步；首次上线时
项目里的 ``yingfeng.db`` 会作为初始数据一起带上去，之后两边各写各的。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# 这些开关必须在 import app 之前设置：app.py 在模块加载时就把它们读成常量。
# 这里用强制赋值而不是 setdefault，避免本机环境变量把云端带成「需要登录」。
os.environ["YINGFENG_AUTH_ENABLED"] = "0"   # 打开即用，不需要邀请码
os.environ["PLATFORM_AI_ENABLED"] = "0"     # 访客自带 LLM Key，后端不配 Key
os.environ["YINGFENG_DEBUG"] = "0"
os.environ["YINGFENG_HTTPS"] = "0"          # 沙箱内是 HTTP，HTTPS 由平台反代终止

# 本机 Windows 可复用随项目自带的 waitress；Linux 发布沙箱用 pip 装的那份。
bundled = BASE_DIR / ".deps"
if bundled.is_dir() and sys.platform.startswith("win"):
    sys.path.insert(0, str(bundled))

from app import app  # noqa: E402  (必须在环境变量设置之后导入)


def main() -> None:
    port = int(os.environ.get("PORT", "5175"))
    print(f"[cloud] 迎风三号 0.0.0.0:{port} | auth=off | sqlite | platform_ai=off",
          flush=True)
    try:
        from waitress import serve
    except ImportError:
        app.run(host="0.0.0.0", port=port, threaded=True, debug=False)
    else:
        serve(app, host="0.0.0.0", port=port, threads=8,
              max_request_body_size=2 * 1024 * 1024)


if __name__ == "__main__":
    main()
