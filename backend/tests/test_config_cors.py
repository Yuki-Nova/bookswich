"""CORS 允许来源可配置（2026-12-01）：Settings.cors_origins + main.py 读取。

- 默认值 = 旧硬编码的两个前端 dev server 来源（行为不变）
- 自定义列表生效（环境变量逗号分隔 / JSON 数组均可）
- app.main 的 CORSMiddleware 确实取自 settings，而非写死
"""
import importlib


DEFAULT_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]


def _middleware_origins(app):
    for m in app.user_middleware:
        if m.cls.__name__ == "CORSMiddleware":
            return m.kwargs["allow_origins"]
    raise AssertionError("未找到 CORSMiddleware")


def test_cors_default_matches_old_hardcode():
    """默认来源与旧硬编码完全一致（不改公开行为）。"""
    from app.config import Settings

    s = Settings(_env_file=None, cors_origins=None)
    assert s.cors_origins == DEFAULT_ORIGINS

    from app.main import app

    assert _middleware_origins(app) == DEFAULT_ORIGINS


def test_cors_env_comma_separated():
    """环境变量逗号分隔的自定义来源被解析为列表。"""
    from app.config import Settings

    s = Settings(
        _env_file=None, cors_origins="https://a.example.com, https://b.example.com"
    )
    assert s.cors_origins == ["https://a.example.com", "https://b.example.com"]


def test_cors_env_json_array():
    """环境变量 JSON 数组形式同样支持（pydantic 列表字段的默认形态）。"""
    from app.config import Settings

    s = Settings(_env_file=None, cors_origins='["https://c.example.com"]')
    assert s.cors_origins == ["https://c.example.com"]


def test_cors_empty_falls_back_to_defaults():
    """空值回退默认（与 config.py 其它字段的空值策略一致）。"""
    from app.config import Settings

    assert Settings(_env_file=None, cors_origins="").cors_origins == DEFAULT_ORIGINS


def test_main_reads_custom_origins(monkeypatch):
    """自定义来源列表生效：main.py 的 CORS 中间件 + 真实预检响应都按配置放行。"""
    import app.main as main_mod
    from app.config import settings
    from fastapi.testclient import TestClient

    original = list(settings.cors_origins)
    monkeypatch.setattr(settings, "cors_origins", ["https://custom.example.com"])
    try:
        reloaded = importlib.reload(main_mod)
        assert _middleware_origins(reloaded.app) == ["https://custom.example.com"]

        c = TestClient(reloaded.app)
        ok = c.options(
            "/api/health",
            headers={
                "Origin": "https://custom.example.com",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert ok.headers.get("access-control-allow-origin") == "https://custom.example.com"

        bad = c.options(
            "/api/health",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert bad.headers.get("access-control-allow-origin") is None
    finally:
        # 显式恢复后再 reload，避免模块留在自定义来源状态污染后续测试
        monkeypatch.setattr(settings, "cors_origins", original)
        importlib.reload(main_mod)
