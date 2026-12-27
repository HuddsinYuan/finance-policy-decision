"""Interactive enrollment, keeps existing tokens intact."""

import ctypes as ct
from getpass import getpass
from storage import keychain
from collect import news

if __name__ == "__main__":
    if keychain("x.v1"):
        raise SystemExit("已配置。更换时请先在钥匙串中移除 local.homefinance.x.v1。")
    print("每周读取美联储、欧洲央行和国际清算银行的公开帖文。会消耗 X API 额度。")
    token = getpass("确认授权后输入只读 Bearer Token（回车退出） ").strip().encode()
    if not token:
        raise SystemExit()
    service = b"local.homefinance.x.v1"
    api = ct.CDLL("/System/Library/Frameworks/Security.framework/Security")
    rc = api.SecKeychainAddGenericPassword(
        None, len(service), service, 5, b"local", len(token), token, None
    )
    if rc:
        raise SystemExit("未能写入钥匙串")
    news(social=True)
