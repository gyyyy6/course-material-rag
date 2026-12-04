# M4 依赖安全扫描（pip-audit）

- 日期：2026-12-04
- 执行人：胡亿臣（M4）
- 命令：`python -m pip_audit -r requirements.txt`
- 环境：Python 3.12（DSH 运行时），`PYTHONUTF8=1`
- 审计范围：`requirements.txt` 声明的 7 个直接依赖（5 个运行时 + `pytest`、`httpx` 两个开发测试用）
  及其传递依赖，不含本机全局环境

## 输出

No known vulnerabilities found

## 结论

无已知漏洞，退出码 0。审计对象是 `requirements.txt` 而非全局环境，与 CI 的安装集合一致。

## 踩坑记录

首次执行报 `UnicodeDecodeError: 'gbk' codec can't decode byte 0x80`——pip-audit 在中文 Windows 下
按系统 ANSI 编码读取 `requirements.txt`，而文件是 UTF-8 且含中文注释。修复方式不是改文件编码，
而是 `PYTHONUTF8=1` 强制 UTF-8 模式。CI 跑在 Ubuntu（默认 UTF-8），不会触发该问题。

## 复核（胡亿臣提交，曾理复现）

2026-12-04，在干净环境下 `unset PYTHONUTF8` 后重跑同一命令，报错原文一致：
`'gbk' codec can't decode byte 0x80 in position 116`。position 116 落在第 7 行注释
`# 开发与测试` 的「开」字上（UTF-8 编码 `E5 BC 80`，第三字节即 `0x80`），确认是编码问题而非依赖问题。
