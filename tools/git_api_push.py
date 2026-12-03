# ArKon GitHub 断网推送工具（github.com 直连被阻断时，经 api.github.com 推送）
#
# 用法：python tools/git_api_push.py "commit message 可选，默认取本地 HEAD"
# 原理：读本地 HEAD 的 tree 与远端 main 的 base_tree 构建增量 tree → commit(parents=[远端 head])
#       → force 更新远端 main。之后网络恢复时本地对齐方法见下方说明。
#
# ⚠️ 本地与远端历史对齐（首次 API 推送导致两端 root commit sha 不同，树内容一致）：
#   网络恢复后执行一次：
#     git fetch origin main
#     git reset --soft origin/main
#   之后正常 add/commit/push 即可（远端历史为准）。
import base64
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

REPO = "duanda1700/arkon"
API = "https://api.github.com"
ROOT = Path(__file__).resolve().parent.parent


def gcm_token() -> str:
    creds = subprocess.run(
        ["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
        capture_output=True, text=True, cwd=str(ROOT)).stdout
    return next(l.split("=", 1)[1] for l in creds.splitlines() if l.startswith("password="))


def api(method, path, body=None, token=None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Authorization", "token " + token)
    req.add_header("Accept", "application/vnd.github+json")
    data = json.dumps(body).encode() if body is not None else None
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, data=data, timeout=60) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:300]


def git(*args, text=True):
    return subprocess.run(["git", *args], capture_output=True, text=text, cwd=str(ROOT))


def main():
    token = gcm_token()
    status, ref = api("GET", f"/repos/{REPO}/git/ref/heads/main", token=token)
    if status != 200:
        print("[err] no remote main:", ref)
        sys.exit(1)
    head = ref["object"]["sha"]
    status, hc = api("GET", f"/repos/{REPO}/git/commits/{head}", token=token)
    base_tree = hc["tree"]["sha"]
    print("[remote]", head[:12], "base-tree", base_tree[:12])

    # 只推本地相对远端 tree 的差异文件（远端 sha 不可用时退化为全量）
    files = git("ls-files").stdout.splitlines()
    tree = []
    for i, rel in enumerate(files):
        p = ROOT / rel
        data = p.read_bytes()
        status, blob = api("POST", f"/repos/{REPO}/git/blobs", {
            "content": base64.b64encode(data).decode("ascii"), "encoding": "base64"}, token=token)
        if status != 201:
            print("[blob-fail]", rel, status, blob)
            sys.exit(1)
        tree.append({"path": rel.replace("\\", "/"), "mode": "100644",
                     "type": "blob", "sha": blob["sha"]})
        if (i + 1) % 20 == 0:
            print(f"  blobs {i+1}/{len(files)}")

    status, tres = api("POST", f"/repos/{REPO}/git/trees", {"base_tree": base_tree, "tree": tree}, token=token)
    if status != 201:
        print("[tree-fail]", status, tres)
        sys.exit(1)

    msg = sys.argv[1] if len(sys.argv) > 1 else "ArKon update"
    status, commit = api("POST", f"/repos/{REPO}/git/commits", {
        "message": msg, "tree": tres["sha"], "parents": [head]}, token=token)
    if status != 201:
        print("[commit-fail]", status, commit)
        sys.exit(1)

    status, _ = api("PATCH", f"/repos/{REPO}/git/refs/heads/main",
                    {"sha": commit["sha"], "force": True}, token=token)
    print("[pushed]", commit["sha"][:12], "->", "ok" if status == 200 else "FAILED")
    if status == 200:
        print("remote main updated. 网络恢复后请执行: git fetch origin && git reset --soft origin/main")


if __name__ == "__main__":
    main()
