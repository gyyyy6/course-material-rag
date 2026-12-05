"""运行配置。

所有可变项都从环境变量读取，仓库内不保存任何密钥（见 .env.example）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# 拒答阈值：top1 综合得分低于该值即判定「资料不足」。
# 0.17 是在 28 题评测集（23 道检索题 + 5 条诱饵，7 篇语料）上标定的：
# 排除 1 道「top1 就是错文档」的题后，相关题最低 0.2002、诱饵题最高 0.1485，
# 中点 0.1744，取 0.17。区间宽度从 0.037 扩到 0.052（2026-12-05 标题进倒排后）。
# 语料扩充后必须重标，详见 docs/05-测试与安全计划.md 的基线节。
# 只在这里定义一次，load_settings 与 Settings 都引用它，避免两处字面量各改一半。
DEFAULT_ABSTAIN_THRESHOLD = 0.17


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    db_path: Path
    web_dir: Path
    # 切片参数
    chunk_size: int = 400
    chunk_overlap: int = 80
    # 检索参数
    top_k: int = 5
    candidate_k: int = 40
    # 拒答阈值：见文件顶部 DEFAULT_ABSTAIN_THRESHOLD 的标定说明
    abstain_threshold: float = DEFAULT_ABSTAIN_THRESHOLD
    # 单文件上限（字节）
    max_upload_bytes: int = 20 * 1024 * 1024
    # LLM（可选）：未配置时走抽取式回答，保证离线可复现
    llm_api_key: str = ""
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_model: str = "deepseek-chat"
    llm_timeout: float = 30.0

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_api_key)


def load_settings() -> Settings:
    data_dir = Path(os.getenv("CMR_DATA_DIR", BASE_DIR / "data"))
    db_path = Path(os.getenv("CMR_DB_PATH", data_dir / "cmr.sqlite3"))
    return Settings(
        data_dir=data_dir,
        db_path=db_path,
        web_dir=BASE_DIR / "web",
        chunk_size=_env_int("CMR_CHUNK_SIZE", 400),
        chunk_overlap=_env_int("CMR_CHUNK_OVERLAP", 80),
        top_k=_env_int("CMR_TOP_K", 5),
        candidate_k=_env_int("CMR_CANDIDATE_K", 40),
        abstain_threshold=_env_float("CMR_ABSTAIN_THRESHOLD", DEFAULT_ABSTAIN_THRESHOLD),
        max_upload_bytes=_env_int("CMR_MAX_UPLOAD_BYTES", 20 * 1024 * 1024),
        llm_api_key=os.getenv("CMR_LLM_API_KEY", ""),
        llm_base_url=os.getenv("CMR_LLM_BASE_URL", "https://api.deepseek.com/v1"),
        llm_model=os.getenv("CMR_LLM_MODEL", "deepseek-chat"),
        llm_timeout=_env_float("CMR_LLM_TIMEOUT", 30.0),
    )


settings = load_settings()
