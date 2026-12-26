#!/usr/bin/env python3
"""Start bmguangya: python bmguangya.py, then use the page that opens."""
from __future__ import annotations

import argparse
import os
import signal
import sys
import threading
import webbrowser
from pathlib import Path

try:
    import requests  # noqa: F401
except ImportError:
    sys.exit("缺少依赖，先运行：python -m pip install -r requirements.txt")

from webui.server import App, serve
from webui.settings import Settings

sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))
from bangumi_cloud_download import single_instance_lock  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Bangumi 追番，自动下载到光鸭云盘")
    parser.add_argument("--host", default=os.environ.get("BMGUANGYA_HOST", "127.0.0.1"),
                        help="监听地址；要让手机或其他电脑访问就填 0.0.0.0")
    parser.add_argument("--port", type=int, default=int(os.environ.get("BMGUANGYA_PORT", "9988")))
    parser.add_argument("--data", type=Path, help="数据目录，默认是程序目录下的 data",
                        default=Path(os.environ.get("BMGUANGYA_DATA") or Path(__file__).resolve().parent / "data"))
    parser.add_argument("--config", type=Path, help="沿用已有的 config.json")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--reset-password", action="store_true", help="清除访问密码后退出（先停止程序）")
    args = parser.parse_args()

    try:
        settings = Settings(args.data, args.config)
    except ValueError:
        sys.exit("配置文件损坏，打不开：" + str(args.config or args.data / "config.json"))
    try:
        with single_instance_lock(str(settings.data_dir / "app")):
            if args.reset_password:
                settings.values["app"].pop("password_hash", None)
                settings.save()
                (settings.data_dir / "sessions.json").unlink(missing_ok=True)
                print("访问密码已清除")
                return 0
            app = App(settings)
            try:
                server = serve(app, args.host, args.port)
            except OSError:
                sys.exit(f"端口 {args.port} 被占用，换一个：python bmguangya.py --port 9989")
            address = f"http://localhost:{args.port}"
            print(f"bmguangya 已启动：{address}", flush=True)
            if not app.password_hash and args.host not in ("127.0.0.1", "localhost", "::1"):
                print(f"从其他设备首次打开时需要安装码：{app.setup_code}", flush=True)
            threading.Thread(target=app.runner.schedule_forever, daemon=True).start()
            signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown).start())
            if not args.no_browser:
                threading.Timer(0.5, webbrowser.open, (address,)).start()
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                app.runner.close()
                server.server_close()
    except RuntimeError:
        sys.exit("bmguangya 已经在运行了（同一个数据目录）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
