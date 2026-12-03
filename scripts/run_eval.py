"""检索质量评测：对 eval/questions.jsonl 跑一遍，输出命中率与拒答准确率。

用法：
    python scripts/run_eval.py [--rebuild]

默认复用 data/cmr.sqlite3；--rebuild 会先清库再用 eval/corpus/ 重建，
保证任何人跑出来的基线数字一致。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import settings  # noqa: E402
from app.db import init_db  # noqa: E402
from app.ingest.indexer import ingest_file, list_documents  # noqa: E402
from app.rag import answer as answerer  # noqa: E402
from app.rag import retriever  # noqa: E402

CORPUS = ROOT / "eval" / "corpus"
CASES = ROOT / "eval" / "questions.jsonl"


def rebuild() -> int:
    if settings.db_path.exists():
        settings.db_path.unlink()
    init_db(settings.db_path)
    count = 0
    for path in sorted(CORPUS.glob("*")):
        if path.suffix.lower() not in {".md", ".txt", ".pdf", ".docx"}:
            continue
        ingest_file(path.name, path.read_bytes(), settings, course=path.stem.split("-")[0])
        count += 1
    return count


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rebuild", action="store_true", help="清库并用 eval/corpus 重建")
    args = parser.parse_args()

    if args.rebuild or not list_documents(settings):
        n = rebuild()
        print(f"[build] 已重建索引，语料 {n} 篇 -> {settings.db_path}")

    cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]
    retrieval_cases = [c for c in cases if c.get("expect_title")]
    abstain_cases = [c for c in cases if c.get("should_abstain")]
    hit_at_1 = hit_at_3 = abstain_ok = 0
    failures: list[str] = []

    for case in cases:
        hits = retriever.search(case["question"], settings, top_k=3)
        titles = [h.title for h in hits]
        expect = case.get("expect_title")
        if expect:
            if titles[:1] and expect in titles[0]:
                hit_at_1 += 1
            if any(expect in t for t in titles):
                hit_at_3 += 1
            else:
                failures.append(f"未命中  {case['question']}  期望《{expect}》 实际 {titles}")
        if case.get("should_abstain"):
            res = answerer.answer(case["question"], hits, settings)
            if res.abstained:
                abstain_ok += 1
            else:
                top = hits[0].score if hits else 0
                wrong = titles[0] if titles else "-"
                failures.append(f"未拒答  {case['question']}  top={top} 误中《{wrong}》")

    n_ret = len(retrieval_cases) or 1
    print(
        f"\n检索题 {len(retrieval_cases)}   Hit@1 {hit_at_1 / n_ret:.0%}   Hit@3 {hit_at_3 / n_ret:.0%}"
        f"\n拒答题 {len(abstain_cases)}   拒答正确 {abstain_ok}/{len(abstain_cases)}"
    )
    if failures:
        print("\n失败用例：")
        for f in failures:
            print("  -", f)
    else:
        print("\n全部通过。")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
