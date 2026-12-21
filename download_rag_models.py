"""只在显式运行时下载固定版本；推理和评测过程均离线。"""
import argparse
import hashlib
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request, urlopen
from src.knowledge.model_files import MODELS, local_dir


def download_ranges(url, partial, size):
    """大文件按区间并行续传，核对响应区间后顺序写入。中断后仍可从已完成的字节恢复。"""
    block = 8 * 1024 * 1024
    start = partial.stat().st_size if partial.exists() else 0
    if start >= size:
        return

    def read(offset):
        end = min(size, offset + block) - 1
        for attempt in range(5):
            try:
                request = Request(url, headers={"Range": f"bytes={offset}-{end}"})
                with urlopen(request, timeout=80) as response:
                    if response.headers.get("Content-Range") != f"bytes {offset}-{end}/{size}":
                        raise ValueError("服务器未按请求区间返回数据")
                    data = response.read(end - offset + 1)
                    if len(data) != end - offset + 1:
                        raise IOError("数据块不完整")
                    return data
            except OSError:
                if attempt == 4:
                    raise
                time.sleep(2 ** attempt)

    with ThreadPoolExecutor(max_workers=6) as workers, partial.open("ab") as f:
        for data in workers.map(read, range(start, size, block)):
            f.write(data)
            print("已下载字节", f.tell(), "/", size, flush=True)


def fetch(role: str, file: str) -> None:
    name, revision, hashes = MODELS[role]
    target = local_dir(role) / file
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        with target.open("rb") as h:
            if hashlib.file_digest(h, "sha256").hexdigest() == hashes[file]:
                return
        raise ValueError(f"{file} 校验失败，请检查已有模型")
    partial = target.with_suffix(target.suffix + ".part")
    url = f"https://huggingface.co/{name}/resolve/{revision}/{file}?download=true"
    if file.endswith(".onnx"):
        size = {"encoder": 569694530, "reranker": 279301077}[role]
        download_ranges(url, partial, size)
        with partial.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != hashes[file]:
                raise ValueError(f"{role} 权重校验失败，禁止加载")
        partial.replace(target)
        print(role, "SHA256 OK", flush=True)
        return
    for attempt in range(4):
        try:
            start = partial.stat().st_size if partial.exists() else 0
            req = Request(url, headers={"Range": f"bytes={start}-"} if start else {})
            with urlopen(req, timeout=60) as response:
                mode = "ab" if start and response.status == 206 else "wb"
                with partial.open(mode) as out:
                    while block := response.read(1024 * 1024):
                        out.write(block)
            with partial.open("rb") as h:
                if hashlib.file_digest(h, "sha256").hexdigest() != hashes[file]:
                    raise IOError("下载未完成或校验失败")
            partial.replace(target)
            print(role, file, target.stat().st_size, "SHA256 OK", flush=True)
            return
        except OSError as exc:
            print(role, file, type(exc).__name__, getattr(exc, "code", ""), flush=True)
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--rerank", action="store_true")
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=3) as pool:
        tasks = [pool.submit(fetch, role, f) for role in MODELS
                 if role == "encoder" or args.rerank for f in MODELS[role][2]]
        for task in tasks:
            task.result()
