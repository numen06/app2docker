"""File builds with declared outputs or optional matrix expansion on authorized native workers. No commands run on the server."""
import hashlib
import json
import re

from backend.ci_workflow import check, fields, safe_path


def path(value):
    check(isinstance(value, str) and value == safe_path(value) and not value.endswith("/"),
          "产物需要规范的工作区相对路径")
    return value


def targets(build):
    if "outputs" in build:
        return build["outputs"]
    return build["strategy"]["matrix"]["include"]


def declarations(build):
    """Public shape used by previews, immutable run evidence and manifests."""
    return {"outputs" if "outputs" in build else "matrix": targets(build)}


def filenames(rows):
    return [name for row in rows for name in [row["file"], *row.get("companions", [])]]


def validate_targets(rows):
    check(isinstance(rows, list) and 1 <= len(rows) <= 16, "需要 1 至 16 个产物")
    seen = set()
    for row in rows:
        fields(row, "platform file format companions")
        label = row.get("platform")
        check(isinstance(label, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", label)
              and label not in seen, "平台标识无效或重复")
        seen.add(label)
        check(isinstance(row.get("file"), str), "缺少产物主文件")
        check(row.get("format", "file") in ("file", "elf-arm", "elf-arm64", "elf-amd64",
              "macho-arm64", "macho-amd64", "pe-amd64"), "不支持的二进制格式")
        extra = row.get("companions", [])
        check(isinstance(extra, list) and len(extra) <= 32, "每个目标最多 32 个配套文件")
    paths = set()
    for name in ["SHA256SUMS", "build.txt", "manifest.json", *filenames(rows)]:
        path(name)
        check(not any(name == p or name.startswith(p + "/") or p.startswith(name + "/") for p in paths),
              "产物路径重复、冲突或保留")
        paths.add(name)


def validate(build):
    fields(build, "name version_file directory source_paths setup prepare outputs strategy run")
    check(("outputs" in build) != ("strategy" in build), "请选择一次构建的 outputs 或逐项执行的 strategy")
    if "name" in build:
        check(isinstance(build["name"], str) and 0 < len(build["name"].strip()) <= 80, "构建名称无效")
    if "strategy" in build:
        fields(build["strategy"], "matrix")
        fields(build["strategy"].get("matrix"), "include")
        check("include" in build["strategy"]["matrix"], "请声明矩阵目标")
    validate_targets(targets(build))
    if "version_file" in build:
        path(build["version_file"])
    folder = build.get("directory")
    check(isinstance(folder, str), "缺少产物目录")
    path(folder.replace("{version}", "v"))
    sources = build.get("source_paths", [])
    check(isinstance(sources, list) and len(sources) <= 32, "无效的源码路径列表")
    for name in sources:
        path(name)
    steps = build.get("prepare", [])
    check(isinstance(steps, list) and len(steps) <= 16, "最多 16 个准备步骤")
    for step in steps:
        fields(step, "name run")
        check(isinstance(step.get("name"), str) and 0 < len(step["name"]) <= 100, "准备步骤缺少名称")
    check(isinstance(build.get("setup", ""), str), "setup 必须是脚本")
    for item in [*steps, build]:
        check(isinstance(item.get("run"), str) and item["run"].strip(), "缺少 run 命令")
    return build


def fingerprint(build):
    return hashlib.sha256(json.dumps(validate(build), sort_keys=True).encode()).hexdigest()


def verify_binary(file, fmt):
    if fmt == "file":
        return
    with file.open("rb") as src:
        header = src.read(64)
        if fmt.startswith("elf-"):
            bits, machine = {"elf-arm": (1, 40), "elf-arm64": (2, 183), "elf-amd64": (2, 62)}[fmt]
            ok = header[:6] == b"\x7fELF" + bytes([bits, 1]) and int.from_bytes(header[18:20], "little") == machine
        elif fmt.startswith("macho-"):
            cpu = {"macho-arm64": 0x0100000c, "macho-amd64": 0x01000007}[fmt]
            ok = header[:4] == b"\xcf\xfa\xed\xfe" and int.from_bytes(header[4:8], "little") == cpu
        else:
            src.seek(int.from_bytes(header[60:64], "little"))
            ok = fmt == "pe-amd64" and header[:2] == b"MZ" and src.read(6) == b"PE\0\0\x64\x86"
        check(ok, f"{file.name} 与目标格式 {fmt} 不符")


def build_steps(build):
    """Lower a validated build to one job. All uploads run inside the source job."""
    steps = [dict(name="检出源码", uses="actions/checkout@v4")]
    steps.extend(dict(step) for step in build.get("prepare", []))
    single = "outputs" in build
    if single:
        steps.append(dict(name=build.get("name", "文件构建"), run=build["run"], kind="build"))
    for row in targets(build):
        platform = row["platform"]
        if not single:
            steps.append(dict(name="编译 · " + platform, kind="build", platform=platform,
                              run=build["run"], env=dict(MATRIX_PLATFORM=platform, MATRIX_FILE=row["file"])))
        steps.append({"name": "收集 · " + platform, "uses": "actions/upload-artifact@v4",
                      "with": {"name": platform, "path": row["file"]}})
    return steps
