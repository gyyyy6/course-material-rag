"""检索质量与引用质量评测：对 eval/questions.jsonl 跑一遍，输出命中率、拒答、误拒与引用可点开率。

用法：
    python scripts/run_eval.py [--rebuild] [--min-hit3 0.8]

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
from app.rag import citation_audit, retriever  # noqa: E402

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
    parser.add_argument(
        "--min-hit3",
        type=float,
        default=0.80,
        help="Hit@3 下限，默认 0.80（对应 PRD §7 指标）。低于它才判失败，单题未命中只记录",
    )
    args = parser.parse_args()

    if args.rebuild or not list_documents(settings):
        n = rebuild()
        print(f"[build] 已重建索引，语料 {n} 篇 -> {settings.db_path}")

    cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]
    retrieval_cases = [c for c in cases if c.get("expect_title")]
    abstain_cases = [c for c in cases if c.get("should_abstain")]
    hit_at_1 = hit_at_3 = abstain_ok = 0
    misses: list[str] = []
    wrong_abstain: list[str] = []
    false_abstain: list[str] = []
    cite_ok = 0
    cite_bad: list[str] = []

    for case in cases:
        hits = retriever.search(case["question"], settings, top_k=3)
        titles = [h.title for h in hits]
        res = answerer.answer(case["question"], hits, settings)

        # PRD §7「引用可点开率 100%」：每条回答的引用都要能落回真实片段
        problems = citation_audit.audit(res.text, [c.as_dict() for c in res.citations], settings.db_path)
        if problems:
            cite_bad.append(f"引用不可点开  {case['question']}  {'；'.join(problems)}")
        else:
            cite_ok += 1

        expect = case.get("expect_title")
        if expect:
            if titles[:1] and expect in titles[0]:
                hit_at_1 += 1
            if any(expect in t for t in titles):
                hit_at_3 += 1
            else:
                misses.append(f"未命中  {case['question']}  期望《{expect}》 实际 {titles}")

            # PRD §7 还要求「相关问题拒答率 ≤ 10%」：能检索到的问题不能被拒答
            if res.abstained:
                false_abstain.append(f"误拒  {case['question']}  reason={res.reason}")
        if case.get("should_abstain"):
            if res.abstained:
                abstain_ok += 1
            else:
                top = hits[0].score if hits else 0
                wrong = titles[0] if titles else "-"
                wrong_abstain.append(f"未拒答  {case['question']}  top={top} 误中《{wrong}》")

    n_ret = len(retrieval_cases) or 1
    n_all = len(cases) or 1
    hit3_rate = hit_at_3 / n_ret
    false_rate = len(false_abstain) / n_ret
    print(
        f"\n检索题 {len(retrieval_cases)}   Hit@1 {hit_at_1 / n_ret:.0%}   Hit@3 {hit3_rate:.0%}"
        f"\n拒答题 {len(abstain_cases)}   拒答正确 {abstain_ok}/{len(abstain_cases)}"
        f"\n相关问题误拒 {len(false_abstain)}/{n_ret}（PRD 要求 ≤10%）"
        f"\n引用可点开率 {cite_ok}/{n_all}（PRD 要求 100%）"
    )
    if misses:
        print("\n未命中（软失败，只记录，不判失败）：")
        for f in misses:
            print("  -", f)
    if wrong_abstain or false_abstain or cite_bad:
        print("\n硬失败：")
        for f in wrong_abstain + false_abstain + cite_bad:
            print("  -", f)

    ok = hit3_rate >= args.min_hit3 and not wrong_abstain and false_rate <= 0.10 and not cite_bad
    if ok:
        print(
            f"\n通过：Hit@3 {hit3_rate:.0%} ≥ 下限 {args.min_hit3:.0%}，"
            f"拒答、误拒、引用可点开率均达标。"
        )
    else:
        print(f"\n未通过：Hit@3 {hit3_rate:.0%}，下限 {args.min_hit3:.0%}。")
    return 0 if ok else 1



if __name__ == "__main__":
    raise SystemExit(main())
