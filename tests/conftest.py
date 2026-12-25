"""測試一律在自己的設定下跑：介面語言固定中文、不讀這台電腦的設定檔。"""
import os

os.environ["RHL_LANG"] = "zh-Hant"
os.environ["RHL_CONFIG"] = "/nonexistent/rhl-config.json"
os.environ.pop("RHL_STATUS_PUSH", None)
