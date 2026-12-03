# Windows 下测试因为 sqlite 连接没关而 PermissionError

- 日期：2026-12-03 / 记录人：曾理 / 模块：M1 索引

## 提示词或上下文

让 AI 写 `init_db`：建表、幂等、测试里可以反复重建。附了 `SCHEMA` 和「每个测试用独立临时库」的要求。

## AI 给的

```python
def init_db(db_path):
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    with connect(db_path) as conn:
        conn.executescript(SCHEMA)
        conn.commit()
```

## 实际跑出来的

```
ERROR tests/test_rag.py::test_search_returns_citation_fields - PermissionError: [WinError 32]
  另一个程序正在使用此文件，进程无法访问
1 failed, 16 passed, 8 errors
```

失败点不在业务逻辑，而在测试夹具 `os.remove(settings.db_path)` —— 库文件被占用。

## 人怎么判断它错了

`with sqlite3.Connection` 在 Python 里是**事务上下文**，退出时提交或回滚，但**不关闭连接**。
这是 sqlite3 与文件对象语义不一致的经典坑：文件对象 `with` 会 close，连接不会。
Linux 上删掉正被打开的文件不报错，所以只有 Windows 才暴露——属于「换台机器就崩」的类型。

## 怎么改的

显式 `try/finally` 关闭：

```python
conn = connect(db_path)
try:
    conn.executescript(SCHEMA)
    conn.commit()
finally:
    conn.close()
```

没有改成 `with closing(connect(...))` 因为还要包一层事务语义，`try/finally` 更直白，
且与项目里 `db.session()` 的写法一致。

## 复测

`python -m pytest` → `25 passed`（补回归用例后 26 passed）。连续跑三次无残留锁。
