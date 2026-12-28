"""支持通过 ``python -m pyisland_toast`` 启动。"""

from .app import main

if __name__ == "__main__":
    raise SystemExit(main())
