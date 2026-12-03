"""AES-256-GCM 密钥加密：nonce(12B) || ciphertext。解密仅发生在网关进程内存。"""
import base64
import hashlib
import json
import os
import secrets

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def load_or_create_master_key(env_secret: str, keyfile: str) -> bytes:
    """环境变量优先；否则从 keyfile 读取/生成（首次启动自动落盘）。"""
    if env_secret:
        try:
            raw = base64.b64decode(env_secret, validate=True)
            if len(raw) == 32:
                return raw
        except Exception:
            pass
        return hashlib.sha256(env_secret.encode("utf-8")).digest()
    path = os.path.dirname(keyfile)
    if path:
        os.makedirs(path, exist_ok=True)
    if os.path.exists(keyfile):
        with open(keyfile, "r", encoding="utf-8") as f:
            return bytes.fromhex(f.read().strip())
    key = secrets.token_bytes(32)
    with open(keyfile, "w", encoding="utf-8") as f:
        f.write(key.hex())
    return key


class Crypto:
    def __init__(self, master_key: bytes) -> None:
        if len(master_key) != 32:
            raise ValueError("master key must be 32 bytes")
        self.master_key = master_key
        self._aead = AESGCM(master_key)

    def encrypt_json(self, obj) -> bytes:
        nonce = os.urandom(12)
        return nonce + self._aead.encrypt(nonce, json.dumps(obj).encode("utf-8"), None)

    def decrypt_json(self, blob: bytes):
        if not blob:
            return {}
        nonce, ct = blob[:12], blob[12:]
        return json.loads(self._aead.decrypt(nonce, ct, None).decode("utf-8"))
