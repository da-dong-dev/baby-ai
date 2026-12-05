"""全量/增量灌库（B4）。

和 `ingest_balanced.py` 的区别：

- 不按意图每类抽样，而是把 CSV 里**所有通过质量过滤的问答**灌进去；
- **批量 embedding**（Ollama `/api/embed` 的 `input` 列表）代替逐条请求；
- **checkpoint 断点续跑**：每批成功写一次 `/app/data/ingest_checkpoint.json`，
  中断后加 `--resume` 从下一行继续；
- **内容哈希 ID + upsert**：重复执行不会产生重复文档；
- 失败重试 2 次，仍失败的单条记进 `ingest_failed.jsonl`，不阻塞整批。

用法（服务器，ingest 容器内）：

    # 先跑 1000 条试水
    docker compose ... --profile ingest run --rm ingest \
      python scripts/ingest_full.py --limit 1000

    # 全量 + 断点续跑（后台）
    docker compose ... --profile ingest run --rm ingest \
      python scripts/ingest_full.py --resume

    # 只看筛选结果，不联网
    ... python scripts/ingest_full.py --dry-run --limit 200
"""
import argparse
import csv
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.rag.embedding import chroma_client

CSV_PATH = os.path.join(os.path.dirname(__file__), "儿科5-14000.csv")
COLLECTION = "rag_medical"
DEFAULT_CHECKPOINT = "/app/data/ingest_checkpoint.json"
DEFAULT_FAILED = "/app/data/ingest_failed.jsonl"
DEFAULT_SUMMARY = "/app/data/ingest_summary.json"

EXCLUDE_KEYWORDS = [
    "性功能", "阳痿", "早泄", "前列腺", "月经", "痛经",
    "更年期", "绝经", "乳腺增生", "宫颈", "卵巢",
    "成人", "老年", "中年", "抽烟", "饮酒", "开车", "上班", "上学",
    "高血压", "糖尿病", "冠心病", "痛风", "脑梗",
]


def is_valid(question: str, answer: str) -> bool:
    if len(question) < 10 or len(answer) < 20:
        return False
    combined = question + answer
    return not any(word in combined for word in EXCLUDE_KEYWORDS)


def doc_id(department: str, title: str, question: str) -> str:
    """与 ingest_balanced/topics 完全一致，保证重复执行 upsert 同一条。"""
    raw = f"{department}|{title}|{question}".encode("utf-8")
    return "med_" + hashlib.sha1(raw).hexdigest()[:16]


def build_text(department: str, title: str, question: str, answer: str) -> str:
    return f"【{department}】{title}\n问：{question[:500]}\n答：{answer[:800]}"


def _ollama_base() -> str:
    base = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    if not base.startswith("http"):
        port = os.getenv("OLLAMA_PORT", "11434")
        base = f"http://{base}:{port}"
    return base.rstrip("/")


def embed_batch(texts: list[str], retries: int = 2) -> list[list[float]]:
    """一次请求多条 embedding；失败重试，最后降级为逐条。"""
    model = os.getenv("OLLAMA_EMBED_MODEL", "bge-m3")
    timeout = float(os.getenv("EMBED_TIMEOUT", "120"))
    url = f"{_ollama_base()}/api/embed"
    last_error = None

    for attempt in range(retries + 1):
        try:
            response = requests.post(
                url,
                json={"model": model, "input": texts},
                timeout=timeout,
            )
            response.raise_for_status()
            embeddings = response.json().get("embeddings")
            if isinstance(embeddings, list) and len(embeddings) == len(texts):
                return embeddings
            raise ValueError(f"embedding 数量不匹配: {len(embeddings or [])}/{len(texts)}")
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt < retries:
                time.sleep(2 ** attempt)

    # 批量失败 → 逐条再试，避免整批卡死
    out: list[list[float]] = []
    for text in texts:
        for attempt in range(retries + 1):
            try:
                response = requests.post(
                    url,
                    json={"model": model, "input": [text]},
                    timeout=timeout,
                )
                response.raise_for_status()
                out.append(response.json()["embeddings"][0])
                break
            except Exception:  # noqa: BLE001
                if attempt == retries:
                    raise RuntimeError(f"单条 embedding 失败: {last_error}") from last_error
                time.sleep(2 ** attempt)
    return out


def load_checkpoint(path: Path) -> dict:
    if not path.exists():
        return {"next_row": 0, "ingested": 0, "failed": 0}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {
            "next_row": int(data.get("next_row", 0)),
            "ingested": int(data.get("ingested", 0)),
            "failed": int(data.get("failed", 0)),
        }
    except Exception:
        return {"next_row": 0, "ingested": 0, "failed": 0}


def save_checkpoint(path: Path, state: dict) -> None:
    """原子写：进程被杀时不会留下半截 JSON。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def count_valid_total() -> int:
    total = 0
    with open(CSV_PATH, encoding="gb18030", errors="replace") as f:
        reader = csv.reader(f)
        next(reader, None)
        for row in reader:
            if len(row) >= 4 and is_valid(row[2], row[3]):
                total += 1
    return total


def main() -> None:
    parser = argparse.ArgumentParser(description="全量/增量灌库")
    parser.add_argument("--limit", type=int, default=0, help="最多处理多少条有效记录（0=全部）")
    parser.add_argument("--batch-size", type=int, default=16, help="每批 embedding/upsert 条数")
    parser.add_argument("--start-row", type=int, default=0, help="从 CSV 第几行开始（覆盖 checkpoint）")
    parser.add_argument("--checkpoint", default=DEFAULT_CHECKPOINT)
    parser.add_argument("--failed", default=DEFAULT_FAILED)
    parser.add_argument("--summary", default=DEFAULT_SUMMARY)
    parser.add_argument("--restart", action="store_true", help="忽略 checkpoint，从头开始")
    parser.add_argument("--resume", action="store_true", help="从 checkpoint 续跑（默认行为，显式保留）")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    checkpoint = Path(args.checkpoint)
    failed_path = Path(args.failed)
    summary_path = Path(args.summary)
    if args.restart:
        checkpoint.unlink(missing_ok=True)
        failed_path.unlink(missing_ok=True)
        summary_path.unlink(missing_ok=True)
    state = {"next_row": 0, "ingested": 0, "failed": 0} if args.restart else load_checkpoint(checkpoint)
    start_row = args.start_row or state["next_row"]

    total_valid = count_valid_total()
    print(f"CSV 有效记录: {total_valid}", flush=True)
    print(f"从 CSV 行 {start_row} 开始，checkpoint={checkpoint}", flush=True)

    collection = None
    if not args.dry_run:
        collection = chroma_client.get_or_create_collection(name=COLLECTION)

    batch: list[dict] = []
    processed_valid = 0
    started = time.time()
    consecutive_all_failed = 0

    def write_summary(final: bool = False) -> None:
        """每批更新汇总；进程被杀也能看到最新进度。"""
        if args.dry_run:
            return
        summary = {
            **state,
            "total_valid": total_valid,
            "processed_valid": processed_valid,
            "elapsed_sec": round(time.time() - started, 1),
            "failed_file": str(failed_path),
            "finished": final,
        }
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = summary_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, summary_path)

    def record_failure(item: dict, reason: str) -> None:
        state["failed"] += 1
        failed_path.parent.mkdir(parents=True, exist_ok=True)
        with failed_path.open("a", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {"id": item["id"], "reason": reason, "text": item["text"][:200]},
                    ensure_ascii=False,
                )
                + "\n"
            )

    def upsert_items(items: list[dict], embeddings: list[list[float]]) -> int:
        """批量 upsert；失败降级为逐条，逐条仍失败的记录后跳过。"""
        if not items:
            return 0
        try:
            collection.upsert(
                documents=[item["text"] for item in items],
                embeddings=embeddings,
                ids=[item["id"] for item in items],
                metadatas=[item["meta"] for item in items],
            )
            return len(items)
        except Exception as exc:  # noqa: BLE001
            print(f"⚠️ 批量 upsert 失败，逐条降级: {type(exc).__name__}: {exc}", flush=True)

        ok = 0
        for item, emb in zip(items, embeddings):
            try:
                collection.upsert(
                    documents=[item["text"]],
                    embeddings=[emb],
                    ids=[item["id"]],
                    metadatas=[item["meta"]],
                )
                ok += 1
            except Exception as exc:  # noqa: BLE001
                record_failure(item, f"upsert:{type(exc).__name__}: {exc}"[:200])
        return ok

    def flush() -> None:
        nonlocal batch, consecutive_all_failed
        if not batch:
            return
        texts = [item["text"] for item in batch]
        embeddings: list[list[float] | None] = []
        try:
            embeddings = list(embed_batch(texts))
        except Exception as exc:  # noqa: BLE001
            print(f"⚠️ 批次 embedding 失败，逐条降级: {type(exc).__name__}: {exc}", flush=True)
            embeddings = []
            for text in texts:
                try:
                    embeddings.append(embed_batch([text])[0])
                except Exception as one:  # noqa: BLE001
                    embeddings.append(None)
                    print(f"  单条 embedding 失败: {type(one).__name__}", flush=True)

        ok_items: list[dict] = []
        ok_embeddings: list[list[float]] = []
        for item, emb in zip(batch, embeddings):
            if emb is None:
                record_failure(item, "embed")
            else:
                ok_items.append(item)
                ok_embeddings.append(emb)

        ok = upsert_items(ok_items, ok_embeddings)
        state["ingested"] += ok

        if len(batch) > 0 and ok == 0:
            consecutive_all_failed += 1
            if consecutive_all_failed >= 3:
                save_checkpoint(checkpoint, state)
                write_summary()
                raise RuntimeError(
                    "连续 3 个批次全部失败，疑似 Chroma/Ollama 不可用；"
                    "已保存 checkpoint，修复后可用 --resume 继续"
                )
        else:
            consecutive_all_failed = 0
        batch = []

    with open(CSV_PATH, encoding="gb18030", errors="replace") as f:
        reader = csv.reader(f)
        next(reader, None)
        for row_index, row in enumerate(reader, start=1):
            if row_index <= start_row:
                continue
            if len(row) < 4:
                state["next_row"] = row_index
                continue
            department, title, question, answer = row[0], row[1], row[2], row[3]
            if not is_valid(question, answer):
                state["next_row"] = row_index
                continue

            batch.append(
                {
                    "id": doc_id(department, title, question),
                    "text": build_text(department, title, question, answer),
                    "meta": {
                        "source": "Chinese-medical-dialogue-data",
                        "department": department,
                        "title": title,
                        "type": "medical_qa",
                    },
                }
            )
            processed_valid += 1
            state["next_row"] = row_index

            if len(batch) >= args.batch_size:
                if not args.dry_run:
                    flush()
                else:
                    batch = []
                elapsed = time.time() - started
                rate = processed_valid / elapsed if elapsed else 0
                eta = (total_valid - processed_valid) / rate / 60 if rate else 0
                print(
                    f"进度 {processed_valid}/{total_valid}，成功 {state['ingested']}，"
                    f"失败 {state['failed']}，{rate:.1f} 条/秒，ETA {eta:.0f} 分钟",
                    flush=True,
                )
                if not args.dry_run:
                    save_checkpoint(checkpoint, state)
                    write_summary()

            if args.limit and processed_valid >= args.limit:
                break

        if batch and not args.dry_run:
            flush()
        if not args.dry_run:
            save_checkpoint(checkpoint, state)
            write_summary(final=True)

    elapsed = time.time() - started
    print(
        f"完成：成功 {state['ingested']}，失败 {state['failed']}，"
        f"耗时 {elapsed/60:.1f} 分钟，checkpoint={checkpoint}，"
        f"汇总={summary_path}",
        flush=True,
    )


if __name__ == "__main__":
    main()
