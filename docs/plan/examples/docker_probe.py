"""默认只预览。--run 仅将固定算例交给本地预先准备的 Linux 镜像。"""
import argparse
import json
import re
import subprocess
from uuid import uuid4

TAG = "python:3.12-slim"
SAMPLE = b'{"amounts":[7,11]}'
# 固定的教学程序。模型不能提供此字符串、镜像名、挂载或启动选项。
PROGRAM = r"""
import json, os, sys
from pathlib import Path
values = json.load(sys.stdin)["amounts"]
scratch = Path("/work/check.txt")
scratch.write_text("ok", encoding="utf-8")
print(json.dumps({
    "sum": sum(values),
    "uid": os.getuid(),
    "read_only": bool(os.statvfs("/").f_flag & os.ST_RDONLY),
    "interfaces": sorted(os.listdir("/sys/class/net")),
    "scratch": scratch.read_text(encoding="utf-8")
}))
"""
EXPECTED = {"sum": 18, "uid": 65534, "read_only": True, "interfaces": ["lo"], "scratch": "ok"}


def create_args(name: str, image: str) -> list[str]:
    return [
        "docker", "container", "create", "--name", name, "--label", "agentguard.lesson=" + name,
        "--pull=never", "--interactive", "--network=none", "--read-only",
        "--tmpfs=/work:rw,noexec,nosuid,nodev,size=8m,mode=1777",
        "--cap-drop=ALL", "--security-opt=no-new-privileges=true", "--user=65534:65534",
        "--memory=128m", "--memory-swap=128m", "--cpus=0.5", "--pids-limit=32",
        "--log-driver=none", "--entrypoint=/usr/local/bin/python", image, "-I", "-B", "-c", PROGRAM,
    ]


def call(argv: list[str], data: bytes | None = None, timeout: float = 15) -> str:
    # 仅用于这个固定、输出很小的算例。产品版应并发限量读取两个输出流。
    done = subprocess.run(argv, input=data, capture_output=True, shell=False, timeout=timeout)
    if done.returncode:
        detail = done.stderr.decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"Docker exit {done.returncode}: {detail}")
    if done.stderr:
        print("Docker warning:", done.stderr.decode("utf-8", errors="replace")[:400])
    return done.stdout.decode("utf-8").strip()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="运行固定容器练习")
    args = parser.parse_args()
    if not args.run:
        print("PREVIEW ONLY. No Docker command was run.")
        print(json.dumps(create_args("ag-lesson-preview", "<local-image-id>"), indent=2))
        return

    image = call(["docker", "image", "inspect", "--format", "{{.Id}}", TAG])
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        raise RuntimeError("Unexpected local image ID")
    name = "ag-lesson-" + uuid4().hex
    print("image:", image, "container:", name, flush=True)
    # 若创建结果未知，请按输出的唯一名称与标签核对。绝不按通配符清理。
    cid = call(create_args(name, image))
    if not re.fullmatch(r"[a-f0-9]{64}", cid):
        raise RuntimeError(f"Check container creation status for {name}")
    try:
        output = call(
            ["docker", "container", "start", "--attach", "--interactive", cid],
            data=SAMPLE, timeout=20,
        )
        result = json.loads(output)
        if result != EXPECTED:
            raise RuntimeError(f"Unexpected result: {result}")
        print(json.dumps(result))
    finally:
        call(["docker", "container", "rm", "--force", cid])
        print("Removed", cid)


if __name__ == "__main__":
    main()
