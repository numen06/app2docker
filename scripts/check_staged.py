"""Check the index for local artifacts and literal credentials. Never print values."""
import os
import re
import subprocess
import sys

PRIVATE_PATH = re.compile(
    r"^(?:(?:frontend/)?dist/|frontend-assets[./]|frontend/public/fonts/misans/(?:.*\.woff2|MiSans\.min\.css)$|"
    r"scripts/(?:[^/]+-data\.json$|android_[^/]+/|ci-images/|nuc_.*\.py$|"
    r".*android.*signer.*\.py$|get_agent_token\.py$)|deployment\.conf$|config\.yml$|"
    r"data/(?:config\.yml$|logs/)|\.cursor/plans/|\.codex-attachments/)"
    r"|(?:^|/)\.env(?:$|\.(?!example$))|\.(?:p12|pfx|jks|keystore|pem|key)$", re.I
)
SECRET = re.compile(
    rb"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|\bptr_[a-zA-Z0-9+/=_-]{24,}"
    rb"|(?:^|[\s{,;])[\"'$]?(?:[\w-]*token|pass(?:word|wd)?|[\w-]*api[_-]?key|secret)"
    rb"[\"']?\s*[:=]\s*[\"'](?![$<{])[^\s\"']{6,}[\"']"
    rb"|^\s*(?:password|api_key|token|secret):\s+[a-z0-9+./_-]{6,}\s*$", re.I
)


def git(*args):
    return subprocess.check_output(["git", *args])


def main():
    failed = False
    paths = git("diff", "--cached", "--name-only", "--diff-filter=ACMRT", "-z")
    for path in filter(None, paths.split(b"\0")):
        name = os.fsdecode(path)
        if PRIVATE_PATH.search(name):
            print(f"Local-only file: {name!r}", file=sys.stderr)
            failed = True
            continue
        patch = git("--literal-pathspecs", "diff", "--cached", "--no-color",
                    "--no-ext-diff", "--no-textconv", "-U0", "--", name)
        number = None
        for line in patch.split(b"\n"):
            hunk = re.match(rb"^@@ -[0-9,]+ \+(\d+)", line)
            if hunk:
                number = int(hunk[1])
            elif number is not None and line.startswith(b"+"):
                if SECRET.search(line[1:]):
                    print(f"Possible credential: {name!r} line {number}", file=sys.stderr)
                    failed = True
                number += 1
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
