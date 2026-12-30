"""兼容旧命令 python snippet.py [--config config.json]。"""
from star_chat.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())

