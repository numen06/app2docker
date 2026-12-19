"""Entry point for the pinned CLI + Skill archive served by App2Docker."""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import urlsplit


def prepare_certificate(root, payload):
    # Prefer the installed dependency. Only install missing wheels into this profile.
    python = sys.executable
    probe = [python, "-I", "-c", "from cryptography.hazmat.primitives.asymmetric import ed25519"]
    if subprocess.run(probe, stderr=subprocess.DEVNULL).returncode:
        subprocess.run([python, "-I", "-m", "venv", str(root / "venv")], check=True)
        python = str(root / "venv/bin/python")
        subprocess.run([python, "-I", "-m", "pip", "--isolated", "install", "--quiet",
                        "--only-binary=:all:", "--index-url", "https://mirrors.aliyun.com/pypi/simple/",
                        "cryptography>=41"], check=True)
    # Generate locally. Only the public key is ever sent to the server.
    generate = """
import sys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization as s
key = Ed25519PrivateKey.generate()
with open(sys.argv[1], 'xb') as f:
    f.write(key.private_bytes(s.Encoding.PEM, s.PrivateFormat.OpenSSH, s.NoEncryption()))
print(key.public_key().public_bytes(s.Encoding.OpenSSH, s.PublicFormat.OpenSSH).decode())
"""
    payload["public_key"] = subprocess.check_output(
        [python, "-I", "-c", generate, str(root / "id_ed25519")], text=True).strip()
    return python


def exchange(server, payload):
    request = urllib.request.Request(server + "/api/ai-connect/exchange",
                                     data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"接入失败 HTTP {exc.code}。请检查团队权限和接入码有效期。") from None


def install(archive, server, code, mode, target):
    if os.name != "posix" or sys.version_info < (3, 9):
        raise SystemExit("需要 macOS 或 Linux 和 Python 3.9+")
    url = urlsplit(server)
    if url.scheme != "https" or not url.hostname or server != "https://" + url.netloc or url.username:
        raise SystemExit("需要 HTTPS 服务地址")
    if mode not in ("certificate", "api-key") or target not in ("agents", "claude"):
        raise SystemExit("不支持的认证方式或安装目录")
    os.umask(0o077)
    home = Path.home()
    skills = home / ("." + target) / "skills"
    base = home / ".local/share/app2docker-ai" / target
    skills.mkdir(parents=True, exist_ok=True)
    base.mkdir(parents=True, exist_ok=True)
    link = skills / "app2docker-build"
    if os.path.lexists(link) and not (link.is_symlink() and link.resolve().parent.parent == base):
        raise SystemExit(f"{link} 已存在。请先移走同名 Skill，未覆盖任何文件。")
    root = Path(tempfile.mkdtemp(prefix="profile-", dir=base))
    claimed = False
    try:
        payload = {"mode": mode, "code": code}
        python = prepare_certificate(root, payload) if mode == "certificate" else sys.executable
        launcher = root / "app2docker"
        skill = root / "app2docker-build"
        with zipfile.ZipFile(archive) as z:
            (root / "cli.py").write_bytes(z.read("cli.py"))
            for name in ("SKILL.md", "agents/openai.yaml", "references/cli.md"):
                path = skill / name
                path.parent.mkdir(parents=True, exist_ok=True)
                content = z.read(name).decode()
                if name == "SKILL.md":
                    content = content.replace("# App2Docker Build", "# App2Docker Build\n\n"
                        "This installation is already paired. For every app2docker command below, "
                        "use the executable `" + str(launcher) + "`. Do not read or print its credentials.", 1)
                path.write_text(content, encoding="utf-8")
        # Keep unrelated local profiles and inherited APP2DOCKER_* credentials out.
        launcher.write_text("#!/bin/sh\nexec " + shlex.quote(python) + " -I -c " +
                            shlex.quote("import os,runpy,sys\n"
                                        "for k in list(os.environ):\n"
                                        "    if k.startswith('APP2DOCKER_'): del os.environ[k]\n"
                                        f"os.environ['XDG_CONFIG_HOME']={str(root / 'config')!r}\n"
                                        f"runpy.run_path({str(root / 'cli.py')!r},run_name='__main__')") +
                            ' "$@"\n', encoding="utf-8")
        launcher.chmod(0o700)
        subprocess.run([launcher, "--help"], stdout=subprocess.DEVNULL, check=True)
        cfg = root / "config/app2docker"
        cfg.mkdir(parents=True)
        # XDG_CONFIG_HOME/app2docker/config.json is the normal CLI layout.
        response = exchange(server, payload)
        claimed = True
        config = dict(server=server, auth_mode=mode, team_id=response["team_id"])
        if mode == "certificate":
            config.update(private_key=str(root / "id_ed25519"), credential_id=response["credential_id"])
        else:
            config["api_key"] = response["api_key"]
        (cfg / "config.json").write_text(json.dumps(config), encoding="utf-8")
        with tempfile.TemporaryDirectory(dir=skills) as temp:
            pending = Path(temp) / "skill"
            pending.symlink_to(skill, target_is_directory=True)
            pending.replace(link)
        print(f"Skill 已接入。专用 CLI 位于 {launcher}。重新加载助手后可使用 app2docker-build。")
        subprocess.run([launcher, "doctor"], check=True)
        subprocess.run([launcher, "pipeline", "list"], check=True)
    except BaseException:
        if claimed:
            print(f"凭证已签发。请检查 {root} 或在 CLI 认证页撤销该凭证。", file=sys.stderr)
        else:
            shutil.rmtree(root)
        raise
