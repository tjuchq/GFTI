"""GFTI 推送器：用 GitHub Git Data API 比对工作区与线上并推送（本地没有 .git 也能用）

用法（由项目根目录的 一键推送GitHub.bat 调用）：
    python scripts/push_api.py [项目路径] --status      # 只查：线上 tree vs 本地文件 + 待推送清单
    python scripts/push_api.py [项目路径] --align       # 上传并推送，推完再拉一次 ref 复核

由来：GFTI-main 是解压出来的工作目录，没有 .git（本机 git 直连 github.com 也不通），
所以不复用 押韵/三百首 那套「git 对象」版脚本，改为直接扫工作区文件：
  1. 给每个文件算 git blob 散列（sha1("blob <字节数>\\0" + 内容)），与线上 tree 比对；
  2. 原样字节与 LF 归一化字节**两种散列都试**——线上多数文件存 LF、本机是 CRLF，
     命中任一种即视为未改动，避免把整个仓库当作「全改」；
  3. 只上传真正变化的文件（新增 / 修改），路径不在本地即删除；
  4. 按目录自底向上建树，生成 commit 并移动 main 分支；
  5. 推完重新 GET ref 核对 tree，一致才报 OK。
排除目录与 .gitignore 一致：node_modules、test-results、playwright-report、
dist-pages、__pycache__ 等。

--status 退出码：0 = 与线上一致；2 = 有待推送改动；1 = 出错。
"""
import subprocess, json, base64, sys, os, tempfile, time, hashlib


def _init_console():
    """把 stdout 固定成控制台代码页，避免 python 用 UTF-8 输出、cmd 按 GBK 显示成乱码"""
    try:
        import ctypes
        cp = ctypes.windll.kernel32.GetConsoleOutputCP()
    except Exception:
        cp = 0
    enc = 'utf-8' if cp == 65001 else 'gbk'
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding=enc, errors='replace')
        except Exception:
            pass


_init_console()

FLAGS = [a for a in sys.argv[1:] if a.startswith('--')]
ARGS = [a for a in sys.argv[1:] if not a.startswith('--')]
ROOT = ARGS[0] if ARGS else os.environ.get('GFTI_ROOT', r'D:\本科文件\新资料\GFTI\GFTI-main')
API = "https://api.github.com"
REPO = "tjuchq/GFTI"
BRANCH = "main"
NO_PROMPT = ["-c", "credential.interactive=false"]

# 与 .gitignore 对齐：本地依赖、测试产物、发布产物、编辑器/系统杂物
SKIP_DIRS = {'.git', 'node_modules', 'test-results', 'playwright-report', 'dist-pages',
             '__pycache__', '.vscode', '.idea', '.venv', 'venv'}
SKIP_FILES = {'issue-tracker.local.md', '.DS_Store', 'Thumbs.db', 'desktop.ini', '*.tmp'}


def cred():
    """读 GitHub 凭据：先 git credential-manager get（立即返回），再回落 credential fill。"""
    for args in (["git", "credential-manager", "get"],
                 ["git"] + NO_PROMPT + ["credential", "fill"]):
        try:
            r = subprocess.run(args,
                               input="protocol=https\nhost=github.com\n\n",
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", cwd=ROOT, timeout=25)
        except Exception:
            continue
        for line in r.stdout.splitlines():
            if line.startswith("password="):
                return line[9:]
    raise SystemExit("读不到 GitHub 凭据（凭据管理器里没有 github.com 条目？）")


_TOK = None


def token():
    global _TOK
    if _TOK is None:
        _TOK = cred()
    return _TOK


def call(method, path, body=None):
    args = ["curl", "-sS", "-X", method, API + path,
            "-H", "Authorization: Bearer " + token(),
            "-H", "Accept: application/vnd.github+json",
            "-H", "User-Agent: wb-push",
            "-H", "Content-Type: application/json",
            "--max-time", "90",
            "-w", "\n%{http_code}"]
    tmpname = None
    if body is not None:
        fd, tmpname = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(body, f)
        args += ["--data-binary", "@" + tmpname]
    try:
        out = subprocess.run(args, capture_output=True, text=True,
                             encoding="utf-8", errors="replace").stdout
    finally:
        if tmpname and os.path.exists(tmpname):
            os.unlink(tmpname)
    if "\n" not in out:
        raise SystemExit("curl 异常输出：" + out[:200])
    payload, code = out.rsplit("\n", 1)
    if not code.startswith("2"):
        raise SystemExit("%s %s -> HTTP %s\n%s" % (method, path, code, payload[:400]))
    return json.loads(payload) if payload.strip() else {}


def call_retry(method, path, body=None, tries=5):
    """代理偶发 502/500，重试即可"""
    last = None
    for i in range(tries):
        try:
            return call(method, path, body)
        except SystemExit as e:
            last = e
            if "HTTP 5" not in str(e) and "HTTP 4" not in str(e):
                raise
            time.sleep(1.5 * (i + 1))
    raise last


def remote_state():
    ref = call("GET", "/repos/%s/git/ref/heads/%s" % (REPO, BRANCH))
    sha = ref["object"]["sha"]
    commit = call("GET", "/repos/%s/git/commits/%s" % (REPO, sha))
    msg = (commit.get("message") or "").splitlines()
    return sha, commit["tree"]["sha"], (msg[0] if msg else "")


def remote_blobs(tree):
    """线上 tree 的全部 blob：path -> (sha, mode)"""
    out = {}
    page = call("GET", "/repos/%s/git/trees/%s?recursive=1" % (REPO, tree))
    for e in page.get("tree", []):
        if e["type"] == "blob":
            out[e["path"]] = (e["sha"], e.get("mode", "100644"))
    return out


def blob_sha(data):
    h = hashlib.sha1()
    h.update(b"blob %d\0" % len(data))
    h.update(data)
    return h.hexdigest()


def is_text(data):
    return b"\0" not in data[:8192]


def scan_local():
    """扫描工作区：path -> bytes（跳过 .gitignore 已忽略的目录/文件）"""
    out = {}
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fn in sorted(filenames):
            if fn in SKIP_FILES or fn.endswith('.tmp'):
                continue
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, ROOT).replace(os.sep, '/')
            with open(full, 'rb') as f:
                out[rel] = f.read()
    return out


def classify(local, rmap):
    """逐文件判断：= 未改动 / M 修改 / A 新增 / D 线上有本地无"""
    rows = []
    for rel in sorted(local):
        data = local[rel]
        raw_sha = blob_sha(data)
        lf = data.replace(b"\r\n", b"\n") if is_text(data) else data
        lf_sha = blob_sha(lf)
        r = rmap.get(rel)
        if r and (r[0] == raw_sha or r[0] == lf_sha):
            rows.append(("=", rel, r[0], r[1]))
        elif r:
            rows.append(("M", rel, (data, lf), r[1]))
        else:
            rows.append(("A", rel, (data, lf), "100644"))
    for rel in sorted(set(rmap) - set(local)):
        rows.append(("D", rel, None, rmap[rel][1]))
    return rows


def changed_rows(rows):
    return [r for r in rows if r[0] != "="]


def remote_blob_crlf(sha):
    """线上该文件是否用 CRLF 保存（决定改它时按原风格上传，避免整文件换行变动）"""
    r = call("GET", "/repos/%s/git/blobs/%s" % (REPO, sha))
    raw = base64.b64decode(r.get("content", "") or "")
    return b"\r\n" in raw


def _make_tree(node):
    """node: 文件名 -> (mode, sha) 或 子目录 dict；返回 GitHub 上的 tree sha"""
    entries = []
    for name in sorted(node):
        val = node[name]
        if isinstance(val, dict):
            entries.append({"path": name, "mode": "040000", "type": "tree",
                            "sha": _make_tree(val)})
        else:
            mode, sha = val
            entries.append({"path": name, "mode": mode, "type": "blob", "sha": sha})
    res = call_retry("POST", "/repos/%s/git/trees" % REPO, {"tree": entries})
    return res["sha"]


def build_tree(file_entries):
    """file_entries: [(path, mode, sha)] -> 根 tree sha"""
    root = {}
    for path, mode, sha in file_entries:
        parts = path.split('/')
        node = root
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = (mode, sha)
    return _make_tree(root)


def show_status():
    local = scan_local()
    rsha, rtree, rmsg = remote_state()
    rmap = remote_blobs(rtree)
    rows = classify(local, rmap)
    ch = changed_rows(rows)
    print("线上 %s  tree %s  「%s」" % (rsha[:8], rtree[:8], rmsg[:40]))
    print("本地文件：%d 个（排除 node_modules 等）" % len(local))
    print("与线上内容：" + ("一致" if not ch else "有差异"))
    if ch:
        print("与线上不同的文件：")
        for st, rel, _, _ in ch:
            print("  %s %s" % (st, rel))
    return 0 if not ch else 2


def push():
    msg = os.environ.get('PUSH_MSG') or '一键同步'
    local = scan_local()
    rsha, rtree, rmsg = remote_state()
    rmap = remote_blobs(rtree)
    rows = classify(local, rmap)
    ch = changed_rows(rows)
    print("线上 %s  tree %s  「%s」" % (rsha[:8], rtree[:8], rmsg[:40]))
    print("本地文件：%d 个；待推送改动：%d 个" % (len(local), len(ch)))
    if not ch:
        print("内容完全一致，无需推送。")
        return 0

    entries = []
    upload = reuse = 0
    for st, rel, info, mode in rows:
        if st == "=":
            entries.append((rel, mode, info))
            reuse += 1
            continue
        if st == "D":
            print("  删除 %s" % rel)
            continue
        data, lf = info
        if not is_text(data):
            payload = data
        elif st == "M" and rel in rmap and remote_blob_crlf(rmap[rel][0]):
            payload = data                     # 线上本来就用 CRLF，保持原风格
        else:
            payload = lf                       # 新文件/线上用 LF：统一存 LF
        blob = call_retry("POST", "/repos/%s/git/blobs" % REPO, {
            "content": base64.b64encode(payload).decode(), "encoding": "base64"})
        entries.append((rel, mode, blob["sha"]))
        upload += 1
        print("  %s %-36s %7d B  %s" % ("新增" if st == "A" else "修改", rel,
                                        len(payload), blob["sha"][:8]))

    print("文件 %d 个：复用 %d，上传 %d" % (len(entries), reuse, upload))
    new_tree = build_tree(entries)
    print("新 tree %s" % new_tree[:8])

    body = {"message": msg, "tree": new_tree, "parents": [rsha]}
    commit = call_retry("POST", "/repos/%s/git/commits" % REPO, body)
    call_retry("PATCH", "/repos/%s/git/refs/heads/%s" % (REPO, BRANCH),
               {"sha": commit["sha"]})
    print("已推送 %s  「%s」" % (commit["sha"][:8], msg[:40]))

    rsha2, rtree2, _ = remote_state()
    print("复核：线上 %s  tree %s" % (rsha2[:8], rtree2[:8]))
    if rtree2 != new_tree:
        raise SystemExit("推送后复核失败：线上 tree %s 与新树 %s 不一致"
                         % (rtree2[:8], new_tree[:8]))
    print("[OK] 同步完成：线上 tree 与本地一致")
    return 0


if __name__ == "__main__":
    if '--status' in FLAGS:
        sys.exit(show_status())
    sys.exit(push())
