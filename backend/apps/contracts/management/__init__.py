"""contracts 应用的 management 包入口。

为什么存在：Django 只在这两个包存在时才会把 `apps/contracts/management/commands/*.py`
注册成 `manage.py <命令名>`；缺一层 `__init__.py` 命令会被静默忽略（报 Unknown command）。
边界：不在这里做任何副作用（不 import 模型、不连库），保证 `manage.py --help` 轻量可跑。
"""
