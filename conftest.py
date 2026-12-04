import os
import tempfile

# 必须在导入 app 之前设置：config 里的 settings 是模块级单例
_TMP = tempfile.mkdtemp(prefix="cmr-test-")
os.environ["CMR_DATA_DIR"] = _TMP
os.environ["CMR_DB_PATH"] = os.path.join(_TMP, "test.sqlite3")
os.environ["CMR_LLM_API_KEY"] = ""
# 不覆盖 CMR_ABSTAIN_THRESHOLD：测试必须跑在实际发布的默认阈值上，
# 否则阈值改了测试仍然绿，等于没测。

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import init_db  # noqa: E402
from app.main import app  # noqa: E402

SAMPLE_SE = """# 软件工程 课程说明

## 作业安排
本课程共安排三次作业，均需在课程平台提交 PDF 版本，逾期按天扣分。
第二次作业要求实现一个课程资料检索助手，提交内容包括全部源码、项目报告与演示材料。
第三次作业为小组答辩，每组 2 至 4 人，需现场演示并能回答任意模块的取舍问题。

## 评分标准
期末综合项目占总评 40 分，其中完成度与需求闭环 25 分，AI 辅助开发方法 20 分。
报告建议 15 至 25 页，必须附 AI 使用声明，写明哪些建议被拒绝以及原因。
"""

SAMPLE_DB = """# 数据库系统 实验一

## 实验目标
掌握 SQL 查询的基本写法，包括 SELECT、JOIN 与聚合函数。
实验需在课程平台提交 SQL 脚本与执行截图，截图必须包含执行结果。
"""


@pytest.fixture()
def client():
    if os.path.exists(settings.db_path):
        os.remove(settings.db_path)
    init_db(settings.db_path)
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def se_doc(client):
    res = client.post(
        "/api/documents",
        files={"file": ("软件工程课程说明.md", SAMPLE_SE.encode("utf-8"), "text/markdown")},
        data={"course": "软件工程"},
    )
    assert res.status_code == 201, res.text
    return res.json()


@pytest.fixture()
def two_docs(client, se_doc):
    res = client.post(
        "/api/documents",
        files={"file": ("数据库实验一.md", SAMPLE_DB.encode("utf-8"), "text/markdown")},
        data={"course": "数据库系统"},
    )
    assert res.status_code == 201, res.text
    return [se_doc, res.json()]
