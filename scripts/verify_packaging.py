"""Run one isolated packaging smoke test on a Docker build node, without a live pipeline.

Use the App2Docker runtime as the harness. It needs a Docker CLI and socket.
Do not mount production data, credentials or a project checkout inside it.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import uuid


# Source files, commands, expected filenames in the uploaded directory.
CASES = {
    "vue": (
        {"index.html": '<main id="site"></main><script src="vue.js"></script>'
                       '<script>Vue.createApp({template:"<p>sample</p>"}).mount("#site")</script>',
         "compile.cjs": """const vm = require('node:vm')
const runtime = require('node:fs').readFileSync('vue.js', 'utf8')
const vue = vm.runInNewContext(runtime + ';Vue')
if (!vue.version.startsWith('3.') || !vue.compile('<p>sample</p>')) process.exit(1)
"""},
        "node compile.cjs && cp index.html vue.js out/",
        {"index.html", "vue.js"},
    ),
    "java": (
        {"Hello.java": 'class Hello { public static void main(String[] args) { System.out.println("ok"); } }'},
        'javac Hello.java && jar cfe out/app.jar Hello Hello.class && test "$(java -jar out/app.jar)" = ok',
        {"app.jar"},
    ),
    "python": (
        {"app/__main__.py": 'print("ok")\n'},
        'python -m zipapp app -o out/tool.pyz && test "$(python out/tool.pyz)" = ok',
        {"tool.pyz"},
    ),
    "go": (
        {"go.mod": "module example.com/sample\ngo 1.22\n",
         "main.go": 'package main\nimport "fmt"\nfunc main(){fmt.Println("ok")}\n'},
        'go test ./... && CGO_ENABLED=0 go build -o out/server . && test "$(out/server)" = ok',
        {"server"},
    ),
    "rust": (
        {"Cargo.toml": '[package]\nname="tool"\nversion="0.1.0"\nedition="2021"\n',
         "src/main.rs": 'fn main() { println!("ok"); }'},
        'cargo generate-lockfile --offline && cargo test --locked --offline && '
        'cargo build --release --locked --offline && cp target/release/tool out/ && test "$(out/tool)" = ok',
        {"tool"},
    ),
    "bin": (
        {"app.bin": bytes(range(256)) * 80},
        "cp app.bin out/ && cd out && sha256sum app.bin > SHA256SUMS && sha256sum -c SHA256SUMS",
        {"app.bin", "SHA256SUMS"},
    ),
    "zip": (
        {"dist/index.html": "<p>site</p>"},
        "python -m zipfile -c out/site.zip dist && python -m zipfile -t out/site.zip && "
        "python -m zipfile -e out/site.zip verify && cmp dist/index.html verify/dist/index.html",
        {"site.zip"},
    ),
    "esp32": (
        {"firmware.sh": """set -e
source "$IDF_PATH/export.sh"
cp -r "$IDF_PATH/examples/get-started/hello_world/." ./
idf.py -DIDF_TARGET=esp32 build
test -s build/hello_world.bin
cp build/*.bin out/
(cd out && sha256sum *.bin > SHA256SUMS && sha256sum -c SHA256SUMS)
"""},
        "bash firmware.sh",
        {"hello_world.bin", "SHA256SUMS"},
    ),
}


def make_workflow(case):
    return f"""on: workflow_dispatch
jobs:
  package:
    runs-on: offline
    steps:
      - uses: actions/checkout@v4
      - run: |
          mkdir -p out
          {CASES[case][1]}
      - uses: actions/upload-artifact@v4
        with:
          name: {case}
          path: out
"""


def make_snapshot(path, files):
    path.parent.mkdir(parents=True)
    with tarfile.open(path, "w") as archive:
        for name, content in files.items():
            data = content.encode() if isinstance(content, str) else content
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            entry.mtime = 1704067200  # Reproducible and within the ZIP date range.
            archive.addfile(entry, io.BytesIO(data))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(case, image, vue_runtime):
    from backend import ci_runner
    from backend.ci_workflow import compile_workflow
    from backend.file_artifacts import FileArtifacts

    image_id = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}}", image], text=True, timeout=30
    ).strip()
    os.environ["A2D_CI_IMAGES"] = json.dumps({"offline": image_id})
    path = ".github/workflows/package.yml"
    workflow = make_workflow(case)
    plan = compile_workflow(workflow, path, ci_runner.images(), "workflow_dispatch", "refs/heads/main")
    files, _, expected = CASES[case]
    files = {**files, path: workflow}
    if case == "vue":
        files["vue.js"] = vue_runtime.read_bytes()
    scope = ci_runner.scope("sample", case)
    snapshot = dict(source_id=uuid.uuid4().hex, ref="refs/heads/main", builder="isolated",
                    config_sha256=plan["sha256"], plan=plan)
    digest = make_snapshot(ci_runner.snapshot_path(scope, snapshot), files)
    # A synthetic reference for the local fixture, never a commit in a user's repository.
    snapshot.update(source_sha256=digest, commit=digest[:40])
    config = dict(ci=snapshot, team_id="sample", pipeline_id=case,
                  project_type=ci_runner.ACTIONS, workflow_path=path)
    store = FileArtifacts(scope / "artifacts")
    worker = ci_runner.Worker(str(uuid.uuid4()), config, print, scope)
    worker.trace.save = lambda: None  # Exercise step tracing without a task DB.
    worker.workflow(store)
    [manifest] = store.root.glob("*/manifest.json")
    record = store.verify(manifest.parent.name)
    if record["publishable"] or record["source_sha256"] != digest:
        raise RuntimeError("Unexpected artifact metadata")
    with tarfile.open(manifest.parent / (case + ".tar")) as archive:
        members = {m.name: m.size for m in archive}
        if not expected <= members.keys() or not all(members.values()):
            raise RuntimeError(f"Missing or empty output for {case}")
        if case == "bin" and archive.extractfile("app.bin").read() != files["app.bin"]:
            raise RuntimeError("BIN changed during transfer")
        if case == "esp32" and archive.extractfile("hello_world.bin").read(1) != b"\xe9":
            raise RuntimeError("Unexpected firmware image header")
        print("VERIFIED", case, members)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=CASES)
    parser.add_argument("--image", required=True, help="A trusted, preloaded toolchain image")
    parser.add_argument("--vue-runtime", type=Path, help="Project's vue.global.prod.js")
    args = parser.parse_args()
    if args.case == "vue" and not args.vue_runtime:
        parser.error("vue requires --vue-runtime")
    runtime = args.vue_runtime.resolve() if args.vue_runtime else None
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        run(args.case, args.image, runtime)


if __name__ == "__main__":
    main()
