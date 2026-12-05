# pip-audit 在中文 Windows 下读不了 requirements.txt：按 GBK 解码 UTF-8 文件

- 日期：2026-12-04
- 记录人：胡亿臣（M4）
- 模块：依赖安全（`requirements.txt` / `docs/过程证据/05-测试/m4_test_依赖安全扫描.md`）

## 提示词或上下文

> 跑一遍依赖漏洞扫描，把输出贴进安全自查的证据里。

## AI 给的

```bash
python -m pip-audit -r requirements.txt
```

## 实际跑出来的

```
UnicodeDecodeError: 'gbk' codec can't decode byte 0x80 in position 116: illegal multibyte sequence
decoding with 'cp936' codec failed
```

调用栈停在 `pip_requirements_parser.py` 的 `auto_decode`。

## 人怎么判断它错了

不是依赖有问题，是工具读**文件**的方式有问题：`auto_decode` 用系统 ANSI 编码（cp936/GBK）解码，
而 `requirements.txt` 是 UTF-8、且第 7 行有中文注释 `# 开发与测试`。
`position 116` 正好落在"开"字上（UTF-8 为 `E5 BC 80`，第三字节 `0x80` 不是合法 GBK 起始字节）。

判断依据是位置对得上，不是"重跑一次就好了"——重跑还会卡在同一处。

## 怎么改的

不改文件编码，也不删注释，而是让解释器用 UTF-8 模式：

```powershell
$env:PYTHONUTF8='1'
python -m pip-audit -r requirements.txt
```

理由：CI 跑在 Ubuntu 上默认 UTF-8，本来就不会碰到；为了迁就本地 Windows 去改文件编码或删掉中文注释，
会让仓库和 CI 之间多出一处无谓的差异，下一个在 Linux 上跑的人反而要猜为什么注释被删了。

## 复测

```
No known vulnerabilities found
```

退出码 0。完整命令、环境与输出见 `docs/过程证据/05-测试/m4_test_依赖安全扫描.md`。
