// The ticket travels over stdin, never as a URL parameter or process argument.
export function connectPrompt(origin, {code, sha256}, mode, target) {
  if (!/^https:\/\/[a-z0-9.:[\]-]+$/i.test(origin) ||
      !/^[a-f0-9]{64}$/.test(sha256) || !/^[A-Za-z0-9_-]{43}$/.test(code) ||
      !['certificate', 'api-key'].includes(mode) || !['agents', 'claude'].includes(target)) {
    throw new Error('请通过 HTTPS 重新生成接入指令')
  }
  return `请在本机终端执行以下命令，安装 App2Docker CLI 和 app2docker-build Skill。仅验证连接并列出可用流水线，不执行构建、推送或部署。不要复述接入码、读取或输出凭证。完成后告诉我连接结果和专用 CLI 路径。
\`\`\`sh
python3 -I - <<'APP2DOCKER'
import hashlib, pathlib, runpy, tempfile, urllib.request
server = '${origin}'
with urllib.request.urlopen(server + '/api/ai-connect/cli.pyz', timeout=30) as r:
    data = r.read()
if hashlib.sha256(data).hexdigest() != '${sha256}':
    raise SystemExit('安装包校验失败，请重新生成接入指令')
with tempfile.TemporaryDirectory() as tmp:
    path = pathlib.Path(tmp) / 'cli.pyz'
    path.write_bytes(data)
    runpy.run_path(str(path))['install'](path, server, '${code}', '${mode}', '${target}')
APP2DOCKER
\`\`\``
}
