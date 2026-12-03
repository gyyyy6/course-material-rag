# 空文件名清洗后仍返回空格，兜底没生效

- 日期：2026-12-03 / 记录人：曾理 / 模块：M1 解析

## 提示词或上下文

要求「清洗上传文件名，防路径穿越，空名兜底为 unnamed」。**没有说明「全是空格的字符串」算不算空。**

## AI 给的

```python
base = Path(name.replace("\\", "/")).name
cleaned = "".join(ch for ch in base if ch.isprintable() and ch not in '<>:"|?*')
return (cleaned or "unnamed")[:MAX_NAME_LEN]
```

## 实际跑出来的

```
FAILED tests/test_ingest.py::test_safe_filename_blocks_traversal
assert '   ' == 'unnamed'
```

## 人怎么判断它错了

`"   "` 是真值（truthy），`or` 短路不会触发，所以兜底分支形同虚设。
影响虽小（只是标题为空白），但它说明 AI 的「兜底」是按常见输入写的，没有覆盖「看似非空其实无意义」的边界。
恰是评分细则里「无边界处理」的反面案例，所以按 bug 修。

## 怎么改的

清洗后先 `strip()` 再判空：

```python
cleaned = "".join(...).strip()
return (cleaned or "unnamed")[:MAX_NAME_LEN]
```

## 复测

```
$ python -m pytest tests/test_ingest.py -k safe_filename
1 passed
```

完整测试 `26 passed`。
