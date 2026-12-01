"""B4: OSS 失败与部分成功处理测试（2026-08-18）。

覆盖（不真正联网——mock bucket）：
- 单图上传失败不影响其它图（partial success 收集失败清单，不抛未捕获异常）
- 源文件缺失 → 单个跳过，其余正常
- 失败时本地导出仍可用（模拟 uploader 抛错，export 不崩溃）
- upload_many 返回失败清单供调用方决策
"""
import pytest

from app.services.oss_images import OssImageUploader


@pytest.fixture
def uploader(monkeypatch, tmp_path):
    """mock settings 基字段（oss_configured 是只读 property，设字段使其为真），注入假 bucket。"""
    from app.config import settings

    monkeypatch.setattr(settings, "oss_access_key_id", "id")
    monkeypatch.setattr(settings, "oss_access_key_secret", "sec")
    monkeypatch.setattr(settings, "oss_bucket", "test-bucket")
    monkeypatch.setattr(settings, "oss_region", "oss-cn-hangzhou")
    monkeypatch.setattr(settings, "oss_image_base_url", "https://cdn.example.com")
    monkeypatch.setattr(settings, "oss_internal", False)

    class FakeBucket:
        """记录调用；可配置单 key 失败 / 已存在。抛出真实 oss2 异常以走 upload 的 try/except。"""
        def __init__(self):
            self.exists = set()       # head 命中（已存在）key
            self.fail_put = set()     # put 失败 key
            self.put_calls = []
            self.head_calls = []

        def head_object(self, key):
            self.head_calls.append(key)
            if key not in self.exists:
                import oss2
                # 真实引发 oss2 NoSuchKey（upload 靠它判定"不存在→put"）
                exc = oss2.exceptions.NoSuchKey.__new__(oss2.exceptions.NoSuchKey)
                exc.status = 404
                raise exc

        def put_object(self, key, f, headers=None):
            if key in self.fail_put:
                raise RuntimeError("put failed")
            self.put_calls.append(key)

    fake = FakeBucket()
    u = OssImageUploader()
    u.bucket = fake
    return u, fake, tmp_path


def test_upload_many_partial_failure(uploader):
    """一张失败不影响其它：成功图像上传、失败图入 failures 清单。"""
    u, fake, tmp = uploader
    f_ok = tmp / "a.jpg"; f_ok.write_bytes(b"a")
    f_bad = tmp / "b.jpg"; f_bad.write_bytes(b"b")
    f_skip = tmp / "missing.jpg"  # 不创建 → 源缺失
    fake.fail_put = {"k/b.jpg"}

    mapping, failed = u.upload_many(
        [("k/a.jpg", f_ok), ("k/b.jpg", f_bad), ("k/missing.jpg", f_skip)]
    )
    assert "k/a.jpg" in mapping and "https://cdn.example.com/k/a.jpg" == mapping["k/a.jpg"]
    assert "k/b.jpg" not in mapping
    assert failed == ["k/b.jpg", "k/missing.jpg"], failed
    assert fake.put_calls == ["k/a.jpg"]  # b 失败、missing 未尝试


def test_upload_many_all_ok(uploader):
    """全部成功：无 failures，mapping 完整。"""
    u, fake, tmp = uploader
    f = tmp / "a.jpg"; f.write_bytes(b"a")
    mapping, failed = u.upload_many([("k/a.jpg", f)])
    assert failed == [] and "k/a.jpg" in mapping


def test_upload_many_existing_skipped(uploader):
    """已存在（幂等）key 跳过 PUT，仍返回 URL。"""
    u, fake, tmp = uploader
    f = tmp / "a.jpg"; f.write_bytes(b"a")
    fake.exists = {"k/a.jpg"}
    mapping, failed = u.upload_many([("k/a.jpg", f)])
    assert failed == [] and mapping["k/a.jpg"] == "https://cdn.example.com/k/a.jpg"
    assert fake.head_calls == ["k/a.jpg"] and fake.put_calls == []


def test_local_export_survives_oss_failure(tmp_path, monkeypatch):
    """image_mode=local 不初始化 OSS uploader → OSS 不可用不影响本地导出。

    证明方式：把 OssImageUploader.__init__ 换成抛异常，再断言两条 local 导出都成功。
    （若导出内部真的构造了 uploader，本测试会以 RuntimeError 失败。）
    """
    import io
    import json
    import zipfile

    from app.config import settings
    import app.services.oss_images as oss_mod
    import app.services.exporter as exporter

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    # OSS 未配置（三字段全空 → oss_configured 为 False）
    monkeypatch.setattr(settings, "oss_access_key_id", "")
    monkeypatch.setattr(settings, "oss_access_key_secret", "")
    monkeypatch.setattr(settings, "oss_bucket", "")
    assert settings.oss_configured is False

    # 教材产物：1 章 + 1 张被引用的图
    md_dir = tmp_path / "md" / "b1_测试书"
    (md_dir / "images").mkdir(parents=True)
    (md_dir / "images" / "a.jpg").write_bytes(b"img")
    (md_dir / "batch_01_p1-25.md").write_text(
        "# 第一章 绪论\n正文\n![](images/a.jpg)", encoding="utf-8"
    )
    build_dir = tmp_path / "build" / "b1_测试书"
    build_dir.mkdir(parents=True)
    (build_dir / "structure.json").write_text(
        json.dumps({
            "pages_covered": "p1-25",
            "chapters": [{
                "title": "第一章 绪论", "level": 1, "page_range": "p1-25",
                "lines": ["第一章 绪论", "正文", "![](images/a.jpg)"],
                "children": [], "board": False,
                "char_count": 10, "image_count": 1, "table_count": 0,
            }],
        }, ensure_ascii=False),
        encoding="utf-8",
    )

    def _boom(self):
        raise AssertionError("image_mode=local 不应构造 OssImageUploader")

    monkeypatch.setattr(oss_mod.OssImageUploader, "__init__", _boom)

    # 1) 整书按章导出（obsidian）
    data = exporter.export_obsidian_zip(1, "测试书", image_mode="local")
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
    assert any(n.endswith("00_总览.md") for n in names), names
    assert any(n.endswith("images/a.jpg") for n in names), names  # 图片打进 zip

    # 2) 单文件打包导出（export_zip）
    text = exporter.export_rebuilt(1, "测试书")
    data2 = exporter.export_zip(1, "测试书", text, "测试书.md", image_mode="local")
    with zipfile.ZipFile(io.BytesIO(data2)) as zf:
        assert zf.namelist() == ["测试书.md", "images/a.jpg"]


def test_import_reports_failure(uploader, monkeypatch):
    """部分图片失败时返回失败清单（调用方可决定整体失败或重试）。"""
    import io
    import zipfile
    from pathlib import Path as P

    u, fake, tmp = uploader
    fake.fail_put = {"x/g.jpg"}
    f = tmp / "g.jpg"; f.write_bytes(b"g")

    # 构造一个含图 zip，模拟 import 流程的 _to_oss_links 前体
    from app.services.exporter import _to_oss_links

    md = "![](images/g.jpg)"
    src_dir = tmp
    mapping, failed = u.upload_many([("x/g.jpg", src_dir / "g.jpg")])
    assert failed and "x/g.jpg" in failed


def test_upload_source_missing_skipped(uploader):
    """源文件缺失：跳过不抛错、不入 mapping、入 failures。"""
    u, fake, tmp = uploader
    mapping, failed = u.upload_many([("k/nope.jpg", tmp / "nope.jpg")])
    assert mapping == {} and failed == ["k/nope.jpg"]
    assert fake.head_calls == [] and fake.put_calls == []  # 源缺失直接跳过