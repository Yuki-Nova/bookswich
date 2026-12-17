"""API 路由。"""
import hmac
import json
import logging
import re
import shutil
import threading
import time
from datetime import date
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from urllib.parse import quote

from ..config import settings
from ..db import get_conn
from ..services.auth import (
    clear_login_fails,
    has_auth_configured,
    is_login_blocked,
    record_login_fail,
    session_token,
)
from ..services.mineru_client import MineruParser, QuotaManager

logger = logging.getLogger(__name__)

router = APIRouter()

# 上传大小上限（流式检查，超限删文件报 413）
MAX_UPLOAD_MB = 200
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024


class LoginBody(BaseModel):
    password: str


ALLOWED_MEDIA_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}


@router.get("/auth/status")
def auth_status():
    """返回当前服务是否启用了访问鉴权（供前端决定是否跳过登录框）。"""
    return {
        "auth_required": has_auth_configured(),
        "password_configured": bool(settings.web_password),
    }


@router.post("/auth/login")
def web_login(request: Request, body: LoginBody, response: Response):
    """B5-A 网页登录：校验密码签发会话 token 并下发 HttpOnly cookie。

    仅当配置了 web_password 时有效；密码正确返回 {token} 并设置 cookie。
    未配置 web_password 时始终 401；单 IP 连续失败达上限返回 429。
    """
    client_ip = request.client.host if request.client else "unknown"
    if is_login_blocked(client_ip):
        raise HTTPException(429, "登录失败次数过多，请 15 分钟后再试")
    if not settings.web_password:
        raise HTTPException(401, "未配置 web_password，无登录")
    if not hmac.compare_digest(body.password, settings.web_password):
        record_login_fail(client_ip)
        raise HTTPException(401, "密码错误")

    clear_login_fails(client_ip)
    tok = session_token()
    response.set_cookie(
        key="bookswich_session",
        value=tok,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return {"token": tok}


def _safe_stem(name: str) -> str:
    """文件名 stem 安全化：取 basename、去扩展名、替换非法字符（<>:"/\\|?*）。

    同时杜绝 zip slip（../ 的 / 与 \\ 均被替换；路径仅保留最后一级）。
    注意不用 Path(name).stem：WindowsPath 会把 "a:xx.pdf" 当 drive 吞掉前缀。
    """
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    if "." in base:
        base = base.rsplit(".", 1)[0]
    stem = re.sub(r'[<>:"/\\|?*]', "_", base).strip(" ._")
    return stem or "unnamed"


def _safe_title(name: str) -> str:
    """教材标题安全化：去路径分隔符与 Windows 非法字符（保留点号），防标题拼路径穿越。"""
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    t = re.sub(r'[<>:"/\\|?*]', "_", base).strip(" ._")
    return t or "未命名"


@router.get("/health")
def health():
    return {"status": "ok", "data_dir": str(settings.data_dir)}


# ── 教材 ──────────────────────────────────────────────


class BookCreate(BaseModel):
    title: str
    author: str = ""
    edition: str = ""
    publisher: str = ""
    page_count: int = 0
    raw_path: str = ""


@router.post("/books")
def create_book(body: BookCreate):
    """注册教材。raw_path 为服务器本地 PDF 路径（仅限 data/raw/ 内，防任意文件读取/穿越）。"""
    raw_path = ""
    if body.raw_path:
        src = Path(body.raw_path)
        if not src.exists():
            raise HTTPException(400, f"raw_path 不存在: {src}")
        settings.ensure_dirs()
        # 仅允许注册 data/raw/ 内的文件（否则此端点可被用于读取服务器任意文件）
        if not src.resolve().is_relative_to(settings.raw_dir.resolve()):
            raise HTTPException(400, "raw_path 必须位于 data/raw/ 目录内")
        dest = settings.raw_dir / f"{_safe_stem(src.name)}{src.suffix}"
        if not dest.exists():
            shutil.copy2(src, dest)
        raw_path = str(dest)

    title = _safe_title(body.title)
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO books (title, author, edition, publisher, page_count, raw_path) "
            "VALUES (?,?,?,?,?,?)",
            (title, body.author, body.edition, body.publisher, body.page_count, raw_path),
        )
        book_id = cur.lastrowid
    return {"book_id": book_id}


def _detect_pages(pdf_path: str) -> int:
    """用 PyMuPDF 检测 PDF 页数。"""
    try:
        import fitz

        doc = fitz.open(pdf_path)
        n = doc.page_count
        doc.close()
        return n
    except Exception:
        return 0


@router.post("/books/upload")
def upload_book(file: UploadFile = File(...)):
    """上传 PDF（multipart），自动检测页数并注册教材。"""
    filename = file.filename or "unnamed.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(400, "仅支持 PDF 文件")
    settings.ensure_dirs()
    # 文件名安全化（防 zip slip / Windows 非法字符），时间戳前缀防重名
    safe_name = f"{_safe_stem(filename)}.pdf"
    dest = settings.raw_dir / f"{int(time.time())}_{safe_name}"

    # 流式落盘 + 大小上限（超限删文件报 413，不落假数据）
    size = 0
    try:
        with open(dest, "wb") as f:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, f"文件超过 {MAX_UPLOAD_MB}MB 上限")
                f.write(chunk)
    except HTTPException:
        dest.unlink(missing_ok=True)
        raise
    except OSError as exc:
        dest.unlink(missing_ok=True)
        raise HTTPException(400, f"文件写入失败: {exc}") from exc

    page_count = _detect_pages(str(dest))
    if page_count <= 0:
        # 页数检测失败（服务器缺 PyMuPDF 或文件损坏）→ 清理并明确报错，不落 0 页假数据
        dest.unlink(missing_ok=True)
        raise HTTPException(400, "无法读取 PDF 页数（服务器环境缺 PyMuPDF 或文件损坏）")
    title = _safe_stem(filename)
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO books (title, page_count, raw_path) VALUES (?,?,?)",
            (title, page_count, str(dest)),
        )
        book_id = cur.lastrowid
    return {"book_id": book_id, "title": title, "page_count": page_count, "raw_path": str(dest)}


@router.get("/books/{book_id}")
def get_book(book_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
    if not row:
        raise HTTPException(404, "book not found")
    d = dict(row)
    d["md_dir"] = str(settings.md_dir / f"b{book_id}_{row['title']}")
    return d


@router.get("/books")
def list_books():
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, title, author, edition, page_count, parse_status, "
            "parse_progress, quota_used, raw_path, created_at, parse_error "
            "FROM books ORDER BY id"
        ).fetchall()
    return {"books": [dict(r) for r in rows]}


@router.delete("/books/{book_id}")
def delete_book(book_id: int):
    """删除教材：移除服务器上全部相关遗留文件（raw PDF + md/ + build/）并删除 db 记录。

    返回删除的文件/目录清单（可安全重试——文件不存在时静默跳过）。
    """
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
        if not row:
            raise HTTPException(404, "book not found")
        if row["parse_status"] == "parsing":
            raise HTTPException(409, "解析进行中，无法删除")

    removed = {"raw": [], "md": [], "build": []}

    # 1) 原始 PDF（raw_path 可能是服务器任意路径，仅删除位于 data/raw/ 内的文件，防路径穿越）
    if row["raw_path"]:
        raw = Path(row["raw_path"])
        try:
            raw_rel = raw.resolve().relative_to(settings.raw_dir.resolve())
        except ValueError:
            raw_rel = None
        if raw_rel is not None and raw.exists():
            raw.unlink(missing_ok=True)
            removed["raw"].append(str(raw))

    # 2) 解析产物 data/md/b{id}_{title}/
    md_dir = (settings.md_dir / f"b{book_id}_{row['title']}").resolve()
    if md_dir.is_relative_to(settings.md_dir.resolve()) and md_dir.exists():
        shutil.rmtree(md_dir)
        removed["md"].append(str(md_dir))

    # 3) 结构重建产物 data/build/b{id}_{title}/
    build_dir = (settings.build_dir / f"b{book_id}_{row['title']}").resolve()
    if build_dir.is_relative_to(settings.build_dir.resolve()) and build_dir.exists():
        shutil.rmtree(build_dir)
        removed["build"].append(str(build_dir))

    # 4) db 记录
    with get_conn() as conn:
        conn.execute("DELETE FROM books WHERE id=?", (book_id,))

    # 5) best-effort 清理 OSS 孤儿图片（key 前缀 <书名>/images/，与导出 key 规则一致）
    oss_removed = 0
    if settings.oss_configured:
        try:
            from ..services import exporter
            from ..services.oss_images import OssImageUploader

            prefix = f"{exporter._sanitize_filename(row['title'])}/images/"
            oss_removed = OssImageUploader().delete_prefix(prefix)
        except Exception:
            # OSS 清理失败不阻塞删除主流程（可能无 List/Delete 权限、网络故障）
            logger.exception("OSS cleanup failed for book %s", book_id)

    return {
        "status": "ok",
        "book_id": book_id,
        "title": row["title"],
        "removed": removed,
        "oss_removed": oss_removed,
    }


# ── 解析 ──────────────────────────────────────────────


@router.post("/books/{book_id}/parse")
def start_parse(book_id: int):
    """后台线程分批解析全书（MinerU）。返回 started 后由 GET /books/{id} 轮询进度。"""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
        if not row:
            raise HTTPException(404, "book not found")
        if not row["raw_path"] or not Path(row["raw_path"]).exists():
            raise HTTPException(400, "教材未关联有效 PDF（需先注册 raw_path）")
        if row["parse_status"] == "parsing":
            raise HTTPException(409, "解析已在进行中")
        cur = conn.execute(
            "UPDATE books SET parse_status='parsing', parse_progress='0/0', parse_error='' "
            "WHERE id=? AND parse_status != 'parsing'",
            (book_id,),
        )
        if cur.rowcount == 0:
            raise HTTPException(409, "解析已在进行中")

    parser = MineruParser()

    def _run():
        try:

            def _progress(done: int, total: int):
                with get_conn() as conn:
                    conn.execute(
                        "UPDATE books SET parse_status='parsing', parse_progress=? WHERE id=?",
                        (f"{done}/{total}", book_id),
                    )

            result = parser.parse_book(
                book_id=book_id,
                pdf_path=row["raw_path"],
                total_pages=row["page_count"],
                book_title=row["title"],
                progress_cb=_progress,
            )
            ok = not result["errors"]
            final_status = "parsed" if ok else "failed"
            # B2：解析失败写入可读原因（前端/用户能定位问题，而非静默 failed）
            parse_error = ""
            if result["errors"]:
                parse_error = "；".join(result["errors"][:5])
                if len(result["errors"]) > 5:
                    parse_error += f" …（共 {len(result['errors'])} 条）"

            # 解析成功后自动跑结构重建（生成 structure.json，chapters/按章导出依赖它）
            if ok:
                try:
                    from ..services import structure

                    structure.run(book_id, row["title"])
                    final_status = "structure_ok"
                    logger.info(
                        "structure rebuilt ok book=%s title=%r", book_id, row["title"]
                    )
                except Exception:
                    # 重建失败不致命：保持 parsed，可后续手动重跑 structure.run
                    logger.exception("structure.run failed for book %s", book_id)

            logger.info(
                "parse flow ended book=%s title=%r status=%s progress=%s errors=%d",
                book_id, row["title"], final_status,
                f"{len(result['batch_files'])}/{result['batches_total']}",
                len(result["errors"]),
            )

            with get_conn() as conn:
                conn.execute(
                    "UPDATE books SET parse_status=?, parse_progress=?, quota_used=?, "
                    "parse_error=? WHERE id=?",
                    (
                        final_status,
                        f"{len(result['batch_files'])}/{result['batches_total']}",
                        result["pages_used"],
                        parse_error,
                        book_id,
                    ),
                )
        except Exception:
            logger.exception("parse thread crashed for book %s", book_id)
            try:
                with get_conn() as conn:
                    conn.execute(
                        "UPDATE books SET parse_status='failed', parse_error='解析线程崩溃，详见服务端日志' "
                        "WHERE id=?",
                        (book_id,),
                    )
            except Exception:
                logger.exception("failed to mark book %s as failed", book_id)

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return {"status": "started", "book_id": book_id}


@router.post("/books/{book_id}/rebuild")
def rebuild_book(book_id: int):
    """手动重新执行结构重建（无需重跑 MinerU OCR，适用于 parsed/structure_ok 状态）。"""
    from ..services import structure

    with get_conn() as conn:
        row = conn.execute("SELECT id, title, parse_status FROM books WHERE id=?", (book_id,)).fetchone()
    if not row:
        raise HTTPException(404, "book not found")
    if row["parse_status"] == "parsing":
        raise HTTPException(409, "解析进行中，无法重建结构")
    try:
        res = structure.run(book_id, row["title"])
    except FileNotFoundError as exc:
        raise HTTPException(400, str(exc))
    with get_conn() as conn:
        conn.execute(
            "UPDATE books SET parse_status='structure_ok', parse_error='' WHERE id=?",
            (book_id,),
        )
    return {
        "status": "ok",
        "book_id": book_id,
        "chapters": res.get("chapter_count", len(res.get("chapters", []))),
    }


# ── 导出 ──────────────────────────────────────────────


@router.get("/books/{book_id}/chapters")
def list_chapters(book_id: int):
    """教材章节列表（结构重建产物）。未重建的书返回空列表（前端对每本书都会调用，400 会造成控制台报错噪音）。"""
    from ..services import exporter

    with get_conn() as conn:
        row = conn.execute("SELECT id, title FROM books WHERE id=?", (book_id,)).fetchone()
    if not row:
        raise HTTPException(404, "book not found")
    try:
        titles = exporter.chapter_titles(book_id, row["title"])
    except FileNotFoundError:
        # 未跑结构重建：章节尚未生成，返回空列表（200）而非 400
        return {"book_id": book_id, "chapters": []}
    return {"book_id": book_id, "chapters": [{"no": i + 1, "title": t} for i, t in enumerate(titles)]}


@router.get("/books/{book_id}/media/{file_path:path}")
def book_media(book_id: int, file_path: str):
    """md 目录内图片静态服务（并排预览 markdown 渲染用，仅允许白名单图片扩展名）。"""
    with get_conn() as conn:
        row = conn.execute("SELECT id, title FROM books WHERE id=?", (book_id,)).fetchone()
    if not row:
        raise HTTPException(404, "book not found")
    md_dir = settings.md_dir / f"b{book_id}_{row['title']}"
    target = (md_dir / file_path).resolve()
    if not target.is_relative_to(md_dir.resolve()):
        raise HTTPException(400, "非法路径")
    if target.suffix.lower() not in ALLOWED_MEDIA_EXTS:
        raise HTTPException(400, "仅允许访问图片资源")
    if not target.exists() or not target.is_file():
        raise HTTPException(404, "文件不存在")
    return FileResponse(target)


@router.api_route("/books/{book_id}/pdf", methods=["GET", "HEAD"])
def book_pdf(book_id: int):
    """返回原始 PDF（网页内嵌预览用）。inline 而非 attachment，浏览器/IDM 不再弹下载。

    HEAD 供前端探测可用性。仅允许读取 data/raw/ 内的 PDF，防路径穿越。
    """
    with get_conn() as conn:
        row = conn.execute("SELECT raw_path FROM books WHERE id=?", (book_id,)).fetchone()
    if not row:
        raise HTTPException(404, "book not found")
    raw_path = row["raw_path"] or ""
    if not raw_path:
        raise HTTPException(404, "该教材无原始 PDF 文件")
    pdf = Path(raw_path).resolve()
    if not pdf.is_relative_to(settings.raw_dir.resolve()):
        raise HTTPException(400, "非法 PDF 路径")
    if not pdf.exists() or not pdf.is_file() or pdf.suffix.lower() != ".pdf":
        raise HTTPException(404, "原始 PDF 文件不存在")
    return FileResponse(
        pdf,
        media_type="application/pdf",
        content_disposition_type="inline",
    )


@router.get("/books/{book_id}/compare")
def compare_report(book_id: int):
    """解析质检报告：结构统计 / 表格门禁原因分布 / 图片缺失 / 警告（2026-08-11 新增）。"""
    from ..services import compare

    with get_conn() as conn:
        row = conn.execute("SELECT id, title FROM books WHERE id=?", (book_id,)).fetchone()
    if not row:
        raise HTTPException(404, "book not found")
    try:
        return compare.build_compare_report(book_id, row["title"])
    except FileNotFoundError as exc:
        raise HTTPException(400, str(exc))


@router.get("/books/{book_id}/compare/chapter/{chapter_no}")
def chapter_diff(book_id: int, chapter_no: int, as_format: str = Query("diff", alias="as")):
    """按章对比：as=diff（默认，raw vs rebuilt 行级 diff）/ as=markdown（rebuilt 原文）。"""
    from ..services import compare

    with get_conn() as conn:
        row = conn.execute("SELECT id, title FROM books WHERE id=?", (book_id,)).fetchone()
    if not row:
        raise HTTPException(404, "book not found")
    try:
        if as_format == "markdown":
            return compare.chapter_markdown(book_id, row["title"], chapter_no)
        return compare.build_chapter_diff_v2(book_id, row["title"], chapter_no)
    except FileNotFoundError as exc:
        raise HTTPException(400, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/books/{book_id}/export")
def export_markdown(
    book_id: int,
    format: str = "rebuilt",
    chapter: int | None = None,
    images: str = "local",
):
    """下载教材 Markdown：format=rebuilt（结构重建后，默认）| raw（MinerU 原始合并）；
    chapter 指定时只导出该章（仅 rebuilt 支持；raw / obsidian 传 chapter 均 400）。
    images=local（默认，图片打进 zip）| oss（图片传 OSS，md 引用改公网 URL）。"""
    from ..services import exporter

    with get_conn() as conn:
        row = conn.execute("SELECT id, title FROM books WHERE id=?", (book_id,)).fetchone()
    if not row:
        raise HTTPException(404, "book not found")
    if format not in ("rebuilt", "raw", "obsidian"):
        raise HTTPException(400, "format 参数必须是 rebuilt / raw / obsidian")
    if images not in ("local", "oss"):
        raise HTTPException(400, "images 参数必须是 local / oss")
    if images == "oss" and not settings.oss_configured:
        raise HTTPException(
            400, "未配置 OSS（backend/.env 缺少 OSS_ACCESS_KEY_ID / OSS_ACCESS_KEY_SECRET）"
        )
    try:
        if format == "obsidian":
            if chapter is not None:
                # 与 raw 分支对齐：obsidian 是整书按章拆分导出（MOC + 每章一目录），
                # 不支持再按单章筛选，静默忽略参数会让调用方误以为生效。
                raise HTTPException(400, "obsidian 格式为整书导出，不支持按章（chapter 参数）")
            zip_bytes = exporter.export_obsidian_zip(book_id, row["title"], image_mode=images)
            stem = row["title"]
            filename = f"{stem}-Obsidian.zip"
            headers = {
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
                "Cache-Control": "no-store, no-cache, must-revalidate",
                "Pragma": "no-cache",
            }
            return Response(
                content=zip_bytes, media_type="application/zip", headers=headers
            )
        if format == "rebuilt":
            text = exporter.export_rebuilt(book_id, row["title"], chapter=chapter)
        else:
            if chapter is not None:
                raise HTTPException(400, "raw 格式不支持按章导出")
            text = exporter.export_raw(book_id, row["title"])
        # 文件名安全化：旧库记录 title 可能含非法字符（新上传已在上传时 sanitize）
        stem = _safe_stem(f"{row['title']}{f'-第{chapter}章' if chapter else ''}")
        # 打包 zip（md + images/ 子目录，图片相对引用可用），解压即 Obsidian/Typora 可读
        zip_bytes = exporter.export_zip(book_id, row["title"], text, f"{stem}.md", image_mode=images)
    except FileNotFoundError as exc:
        logger.warning("export fail book=%s format=%s chapter=%s: %s", book_id, format, chapter, exc)
        raise HTTPException(400, str(exc))
    except ValueError as exc:
        logger.warning("export fail book=%s format=%s chapter=%s: %s", book_id, format, chapter, exc)
        raise HTTPException(400, str(exc))
    except RuntimeError as exc:
        logger.error("export oss fail book=%s format=%s chapter=%s: %s", book_id, format, chapter, exc)
        raise HTTPException(502, str(exc))
    filename = f"{stem}.zip"
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
        "Cache-Control": "no-store, no-cache, must-revalidate",
        "Pragma": "no-cache",
    }
    return Response(
        content=zip_bytes, media_type="application/zip", headers=headers
    )


@router.post("/books/{book_id}/import-obsidian")
def import_obsidian(book_id: int):
    """按章拆分导入 Obsidian vault（需 .env 配置 OBSIDIAN_VAULT_DIR + OSS）。

    生成 <vault>/<obsidian_sub_dir>/<书名>/ 目录：00_总览.md + 各章 md。
    图片转 OSS 外链（OSS_BUCKET 配置的桶）：md 引用公网 URL，vault 只落文本，
    不写 images/ —— 多端同步（WebDAV/Syncthing）时 vault 体积最小化。
    """
    import io
    import zipfile

    from ..services import exporter

    if not settings.obsidian_vault_dir:
        raise HTTPException(400, "未配置 OBSIDIAN_VAULT_DIR（backend/.env）")
    if not settings.oss_configured:
        raise HTTPException(
            400, "未配置 OSS（backend/.env 缺少 OSS_ACCESS_KEY_ID / OSS_ACCESS_KEY_SECRET），图片转外链需要 OSS"
        )
    with get_conn() as conn:
        row = conn.execute("SELECT id, title FROM books WHERE id=?", (book_id,)).fetchone()
    if not row:
        raise HTTPException(404, "book not found")
    try:
        data = exporter.export_obsidian_zip(book_id, row["title"], image_mode="oss")
    except FileNotFoundError as exc:
        logger.warning("import-obsidian export fail book=%s: %s", book_id, exc)
        raise HTTPException(400, str(exc))
    except ValueError as exc:
        logger.warning("import-obsidian export fail book=%s: %s", book_id, exc)
        raise HTTPException(400, str(exc))
    except RuntimeError as exc:
        logger.error("import-obsidian oss fail book=%s: %s", book_id, exc)
        raise HTTPException(502, str(exc))

    target = settings.obsidian_vault_dir / settings.obsidian_sub_dir
    target.mkdir(parents=True, exist_ok=True)
    book_folder = exporter._sanitize_filename(row["title"])
    stale_dir = target / book_folder
    staging = target / f".staging_{book_id}_{int(time.time() * 1000)}"
    n_files = 0
    try:
        staging.mkdir(parents=True, exist_ok=True)
        staging_resolved = staging.resolve()
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for m in zf.infolist():
                dest = (staging / m.filename).resolve()
                if not dest.is_relative_to(staging_resolved):
                    raise HTTPException(400, f"非法路径: {m.filename}")
            zf.extractall(staging)
            n_files = len(zf.infolist())
        extracted_book = staging / book_folder
        if not extracted_book.exists():
            raise HTTPException(500, "导出 ZIP 缺少教材根目录")
        # 仅在临时解压完全成功后替换旧目录，防中途失败丢失已有 vault 笔记
        if stale_dir.exists():
            shutil.rmtree(stale_dir)
        shutil.move(str(extracted_book), str(stale_dir))
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    logger.info(
        "import-obsidian ok book=%s title=%r files=%d target=%s",
        book_id, row["title"], n_files, target,
    )
    return {"status": "ok", "target": str(target), "files": n_files}


# ── 配置 ──────────────────────────────────────────────


@router.get("/settings")
def settings_status():
    """前端需要的配置状态（Obsidian vault 是否已配置等）。"""
    return {
        "obsidian_vault_configured": bool(settings.obsidian_vault_dir),
        "obsidian_sub_dir": settings.obsidian_sub_dir,
    }


# ── 配额 ──────────────────────────────────────────────


@router.get("/quota")
def quota_status():
    q = QuotaManager()
    return {
        # 双维度（2026-08-10）：优先页数 + 文件数
        "daily_priority_pages": settings.daily_quota_pages,
        "priority_used": q.priority_used_today(),
        "priority_remaining": q.priority_remaining(),
        "priority_exhausted": q.priority_exhausted(),
        "daily_file_limit": settings.daily_file_limit,
        "files_used": q.files_used_today(),
        "files_remaining": q.files_remaining(),
        "date": date.today().isoformat(),
        "has_api_key": bool(settings.mineru_api_key),
        # 兼容旧字段（前端过渡期）
        "daily_limit": settings.daily_quota_pages,
        "used": q.priority_used_today(),
        "remaining": q.priority_remaining(),
    }
