"""contracts 应用的 management 命令包入口。

为什么存在：同上——Django 在该包被导入时才扫描同目录下的模块，
本目录当前只有 `seed_demo_litigation`（诉讼线演示预置数据）。
边界：只做包声明，不聚合导入命令，避免导入即触发各命令模块级的模型 import。
"""
