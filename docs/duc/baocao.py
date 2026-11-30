#!/usr/bin/env python3
"""Ghép, xuất PDF, kiểm tra barem và đóng gói báo cáo thu hoạch (INT-06).

    python docs/duc/baocao.py build                    # out/BaoCao_ThuHoach.{md,html,pdf}
    python docs/duc/baocao.py check --captures DIR     # kiểm tra theo barem Doc_1
    python docs/duc/baocao.py pack  --captures DIR --group 5 --names "Ho Ten 1" "Ho Ten 2" ...

File gốc là BaoCao_ThuHoach.md. Mỗi dòng
    <!-- include ../son/SCH-06_Benchmark_Report.md from="### 4.1." to="## 5." level=3 -->
được thay bằng đoạn của file đó, từ dòng bắt đầu bằng `from` đến trước dòng bắt đầu bằng `to`
(bỏ `to` thì lấy đến hết file; `skip=N` bỏ N dòng đầu đoạn). `level` là cấp tiêu đề mới của tiêu đề đầu tiên trong đoạn;
các tiêu đề sau dịch theo cùng mức. Link tới file trong repo được đổi thành link GitHub; ảnh
được nhúng thẳng vào HTML/PDF.

Cần: pip install markdown; Microsoft Edge hoặc Google Chrome/Chromium để in PDF
(hoặc đặt biến môi trường BROWSER). Công thức và sơ đồ mermaid được vẽ bằng KaTeX/mermaid
tải từ CDN, nên lúc build cần mạng.
"""

import argparse
import base64
import html
import mimetypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import zipfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
MASTER = HERE / "BaoCao_ThuHoach.md"
OUT = HERE / "out"
NAME = "BaoCao_ThuHoach"
GITHUB = "https://github.com/Horuzyn/Croc_Team-2/blob/{ref}/{path}"
CAPTURES = ("lab_croc_lan.pcapng", "lab_croc_relay.pcapng")
QUESTIONS = [f"C{bai}.{cau}" for bai in range(1, 5) for cau in range(1, 4)]

INCLUDE = re.compile(r"^<!--\s*include\s+(\S+)(.*?)-->$")
OPTION = re.compile(r'(\w+)=(?:"([^"]*)"|(\S+))')
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
HEADING = re.compile(r"^(#{1,6})(\s.*)$")
LINK = re.compile(r"(!?)\[((?:[^\[\]]|\[[^\]]*\])*)\]\(([^)\s]+)\)")
INLINE_CODE = re.compile(r"(`+)(.+?)\1")
MATH = re.compile(r"(?<![\\\w$])\$(?=\S)([^$\n]*?\S)\$(?![\w$])")
PLACEHOLDER = re.compile(r"\[(?:ĐIỀN|CHƯA DÁN)[^\]]*\]")
QUESTION = re.compile(r"\bC([1-4])\.([1-3])\b")
EVIDENCE = re.compile(r"!\[|<img\b|^\s*(`{3,}|~{3,})\s*mermaid", re.M)


class ReportError(Exception):
    pass


def code_mask(lines):
    """True cho dòng nằm trong khối code (kể cả dòng mở/đóng khối)."""
    mask, fence = [], None
    for line in lines:
        stripped = line.strip()
        if fence:
            mask.append(True)
            if set(stripped) == {fence[0]} and len(stripped) >= len(fence):
                fence = None
            continue
        match = FENCE.match(line)
        if match:
            fence = match.group(1)
        mask.append(bool(match))
    return mask


def outside_code(text, fn):
    """Áp fn lên phần văn bản ngoài `inline code` của một dòng."""
    parts, last = [], 0
    for match in INLINE_CODE.finditer(text):
        parts.append(fn(text[last : match.start()]))
        parts.append(match.group(0))
        last = match.end()
    parts.append(fn(text[last:]))
    return "".join(parts)


def repo_path(path):
    try:
        return path.resolve().relative_to(REPO).as_posix()
    except ValueError:
        raise ReportError(f"link ra ngoài repo: {path}") from None


def rewrite_links(line, source, ref, problems):
    """Ảnh: đường dẫn tương đối tới out/. Link khác trong repo: link GitHub."""

    def one(match):
        bang, text, target = match.groups()
        if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.I):
            return match.group(0)
        path_part, _, anchor = target.partition("#")
        if not path_part:
            if source == MASTER:
                return match.group(0)
            path = source
        else:
            path = (source.parent / path_part).resolve()
            if not path.exists():
                problems.append(f"{repo_path(source)}: link hỏng {target}")
                return match.group(0)
        if bang:
            new = Path(os.path.relpath(path, OUT)).as_posix()
        else:
            new = GITHUB.format(ref=ref, path=repo_path(path))
            if anchor:
                new += "#" + anchor
        return f"{bang}[{text}]({new})"

    spans = [match.span() for match in INLINE_CODE.finditer(line)]

    def unless_code(match):
        # Link có thể chứa `code` trong tên; chỉ bỏ qua link bắt đầu bên trong `code`.
        if any(start < match.start() < end for start, end in spans):
            return match.group(0)
        return one(match)

    return LINK.sub(unless_code, line)


def find_line(lines, mask, prefix, start, source):
    for index in range(start, len(lines)):
        if not mask[index] and lines[index].strip().startswith(prefix):
            return index
    raise ReportError(f"{repo_path(source)}: không thấy dòng bắt đầu bằng {prefix!r}")


def include(source, options, ref, problems):
    if not source.exists():
        raise ReportError(f"không có file {source}")
    lines = source.read_text(encoding="utf-8").splitlines()
    mask = code_mask(lines)
    start = find_line(lines, mask, options["from"], 0, source)
    end = len(lines)
    if "to" in options:
        end = find_line(lines, mask, options["to"], start + 1, source)
    part = list(zip(lines[start:end], mask[start:end]))[int(options.get("skip", 0)) :]
    while part and (not part[0][0].strip() or part[0][0].strip() == "---"):
        part.pop(0)
    while part and (not part[-1][0].strip() or part[-1][0].strip() == "---"):
        part.pop()

    shift = None
    result = []
    for line, code in part:
        if not code:
            heading = HEADING.match(line)
            if heading and "level" in options:
                if shift is None:
                    shift = int(options["level"]) - len(heading.group(1))
                level = min(6, max(1, len(heading.group(1)) + shift))
                line = "#" * level + heading.group(2)
            line = rewrite_links(line, source, ref, problems)
        result.append(line)
    return result


def assemble(ref="main"):
    """Trả về (các dòng Markdown đã ghép, danh sách link hỏng)."""
    problems = []
    lines = MASTER.read_text(encoding="utf-8").splitlines()
    mask = code_mask(lines)
    result = []
    for line, code in zip(lines, mask):
        match = None if code else INCLUDE.match(line.strip())
        if not match:
            result.append(line if code else rewrite_links(line, MASTER, ref, problems))
            continue
        options = {key: quoted or bare for key, quoted, bare in OPTION.findall(match.group(2))}
        if "from" not in options:
            raise ReportError(f"thiếu from=: {line.strip()}")
        result.extend(include((HERE / match.group(1)).resolve(), options, ref, problems))
    return result, problems


# ---------- HTML / PDF ----------

CSS = """
@page { size: A4; margin: 16mm 15mm 18mm;
  @bottom-right { content: counter(page) " / " counter(pages); font: 9pt "Segoe UI", sans-serif; color: #666; } }
@page :first { @bottom-right { content: none; } }
html { font: 10.5pt/1.5 "Segoe UI", "Noto Sans", "DejaVu Sans", Arial, sans-serif; color: #1d1d1b; }
body { margin: 0; }
h1 { font-size: 19pt; break-before: page; border-bottom: 2px solid #2a78d6; padding-bottom: 4px; margin-top: 0; }
h2 { font-size: 14.5pt; margin-top: 1.4em; color: #18427a; }
h3 { font-size: 12.5pt; margin-top: 1.2em; }
h4 { font-size: 11pt; } h5, h6 { font-size: 10.5pt; }
h1, h2, h3, h4, h5, h6 { break-after: avoid; }
p, li { orphans: 3; widows: 3; }
a { color: #1f5fb4; text-decoration: none; word-break: break-word; }
code { font: 9pt Consolas, "DejaVu Sans Mono", monospace; background: #f3f2ee; padding: 0 2px; border-radius: 2px; }
pre { background: #f6f5f1; border: 1px solid #e2e0d8; padding: 7px 9px; white-space: pre-wrap; word-break: break-all; font-size: 8.5pt; }
pre code { background: none; padding: 0; }
pre.mermaid { background: none; border: 0; text-align: center; break-inside: avoid; }
table { border-collapse: collapse; width: 100%; margin: 0.6em 0; font-size: 8.8pt; break-inside: auto; }
th, td { border: 1px solid #d4d2c8; padding: 3px 5px; vertical-align: top; }
th { background: #eeede7; }
tr { break-inside: avoid; }
img { max-width: 100%; max-height: 235mm; display: block; margin: 0.6em auto; break-inside: avoid; }
blockquote { margin: 0.6em 0; padding: 2px 10px; border-left: 3px solid #c3c2b7; color: #444; }
.cover { min-height: 250mm; display: flex; flex-direction: column; justify-content: center; }
.cover-school { color: #555; margin: 0; }
.cover-title { font-size: 30pt; font-weight: 700; color: #18427a; margin: 0.4em 0 0.1em; }
.cover-subtitle { font-size: 13pt; margin: 0 0 2.2em; }
.cover table { font-size: 10pt; }
.toc ul { list-style: none; padding-left: 1.2em; } .toc > ul { padding-left: 0; }
.toc li { margin: 2px 0; }
.placeholder { background: #ffe08a; }
"""

PAGE = """<!DOCTYPE html>
<html lang="vi"><head><meta charset="utf-8"><title>{title}</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css">
<style>{css}</style></head>
<body>{body}
<script src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/contrib/auto-render.min.js"></script>
<script>
try {{ renderMathInElement(document.body, {{delimiters: [
  {{left: "$$", right: "$$", display: true}}, {{left: "$", right: "$", display: false}}], throwOnError: false}}); }}
catch (e) {{ console.log("katex: " + e); }}
</script>
<script type="module">
try {{
  const {{ default: mermaid }} = await import("https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs");
  mermaid.initialize({{ startOnLoad: false, theme: "neutral", securityLevel: "strict" }});
  await mermaid.run({{ querySelector: "pre.mermaid" }});
}} catch (e) {{ console.log("mermaid: " + e); }}
</script>
</body></html>
"""


def protect_math(lines):
    """Thay $...$ ngoài code bằng mã giữ chỗ để Markdown không sửa ký tự bên trong."""
    stash = []

    def keep(match):
        stash.append(match.group(0))
        return f"zzmath{len(stash) - 1}zz"

    mask = code_mask(lines)
    out = [line if code else outside_code(line, lambda p: MATH.sub(keep, p)) for line, code in zip(lines, mask)]
    return out, stash


def embed_images(body):
    def one(match):
        src = html.unescape(match.group(2))
        if re.match(r"^(data|https?):", src):
            return match.group(0)
        path = (OUT / src).resolve()
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        data = base64.b64encode(path.read_bytes()).decode("ascii")
        return f'{match.group(1)}data:{mime};base64,{data}{match.group(3)}'

    return re.sub(r'(<img\b[^>]*?\bsrc=")([^"]+)(")', one, body)


def to_html(lines):
    try:
        import markdown
        from markdown.extensions.toc import slugify_unicode
    except ImportError:
        raise ReportError("thiếu thư viện markdown: python -m pip install markdown") from None
    lines, stash = protect_math(lines)
    converter = markdown.Markdown(
        extensions=["tables", "fenced_code", "toc", "md_in_html", "sane_lists"],
        extension_configs={"toc": {"toc_depth": "1-2", "slugify": slugify_unicode}},
    )
    body = converter.convert("\n".join(lines))
    # Mục lục không liệt kê chính nó.
    toc = re.sub(r'<li><a href="#[^"]*">Mục lục</a></li>', "", converter.toc, count=1)
    body = body.replace("<!-- toc -->", toc)
    body = re.sub(
        r'<pre><code class="language-mermaid">(.*?)</code></pre>',
        r'<pre class="mermaid">\1</pre>', body, flags=re.S,
    )  # fmt: skip
    body = re.sub(r"zzmath(\d+)zz", lambda m: html.escape(stash[int(m.group(1))]), body)
    body = PLACEHOLDER.sub(lambda m: f'<span class="placeholder">{m.group(0)}</span>', body)
    return PAGE.format(title=NAME, css=CSS, body=embed_images(body))


def find_browser():
    names = [os.environ.get("BROWSER", "")]
    for base in (os.environ.get("PROGRAMFILES(X86)", ""), os.environ.get("PROGRAMFILES", "")):
        names += [
            os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
            os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"),
        ]
    names += [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "google-chrome", "chromium", "chromium-browser", "microsoft-edge",
    ]  # fmt: skip
    for name in names:
        if name and (Path(name).is_file() or shutil.which(name)):
            return shutil.which(name) or name
    raise ReportError("không thấy Edge/Chrome để in PDF; đặt biến BROWSER=<đường dẫn trình duyệt>")


def print_pdf(html_path, pdf_path):
    browser = find_browser()
    with tempfile.TemporaryDirectory() as profile:
        command = [
            browser, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
            f"--user-data-dir={profile}", "--no-pdf-header-footer", "--run-all-compositor-stages-before-draw",
            "--virtual-time-budget=30000", f"--print-to-pdf={pdf_path}", html_path.resolve().as_uri(),
        ]  # fmt: skip
        if pdf_path.exists():
            pdf_path.unlink()
        subprocess.run(command, check=False, capture_output=True, timeout=180)
    if not pdf_path.exists() or pdf_path.stat().st_size == 0:
        raise ReportError(f"trình duyệt không xuất được PDF ({browser})")


def build(args):
    lines, problems = assemble(args.ref)
    if problems:
        raise ReportError("link/ảnh hỏng:\n  " + "\n  ".join(problems))
    OUT.mkdir(exist_ok=True)
    md_path, html_path, pdf_path = (OUT / f"{NAME}.{ext}" for ext in ("md", "html", "pdf"))
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    html_path.write_text(to_html(lines), encoding="utf-8")
    print(md_path)
    print(html_path)
    if not args.no_pdf:
        print_pdf(html_path, pdf_path)
        print(pdf_path)
    return 0


# ---------- Kiểm tra barem ----------


def question_sections(lines):
    """{"C1.1": (bắt đầu, kết thúc, đầu bài)}: đoạn của từng câu và vị trí tiêu đề Bài chứa nó."""
    mask = code_mask(lines)
    starts, parents, parent = [], {}, 0
    for index, (line, code) in enumerate(zip(lines, mask)):
        if code:
            continue
        heading = HEADING.match(line)
        if heading and len(heading.group(1)) <= 2:
            starts.append((index, None))
            parent = index
            continue
        if heading or line.lstrip().startswith("**C"):
            found = QUESTION.search(line[:40])
            if found:
                starts.append((index, found.group(0)))
                parents.setdefault(found.group(0), parent)
    sections = {}
    for number, (index, question) in enumerate(starts):
        if question and question not in sections:
            end = starts[number + 1][0] if number + 1 < len(starts) else len(lines)
            sections[question] = (index, end, parents[question])
    return sections


def read_magic(path):
    with open(path, "rb") as stream:
        return stream.read(4)


def check_report(captures, pdf_needed=False, ref="main"):
    errors, warnings = [], []
    lines, problems = assemble(ref)
    errors += problems

    for number, line in enumerate(lines, 1):
        for match in PLACEHOLDER.finditer(line):
            errors.append(f"còn ô chưa điền (dòng {number} bản ghép): {match.group(0)[:90]}")

    sections = question_sections(lines)
    for question in QUESTIONS:
        if question not in sections:
            errors.append(f"{question}: không thấy câu trả lời")
            continue
        start, end, parent = sections[question]
        if EVIDENCE.search("\n".join(lines[start:end])):
            continue
        first = min(s for s, _, p in sections.values() if p == parent)
        if EVIDENCE.search("\n".join(lines[parent:first])):
            warnings.append(f"{question}: không có ảnh riêng, dựa vào ảnh chung ở đầu bài")
        else:
            errors.append(f"{question}: thiếu ảnh minh chứng (trừ 0,5 điểm)")

    if captures is None:
        errors.append("chưa chỉ thư mục Captures (--captures DIR) chứa 2 file pcapng (thiếu bị trừ 2,0 điểm)")
    else:
        for name in CAPTURES:
            path = Path(captures) / name
            if not path.is_file():
                errors.append(f"thiếu {path} (trừ 2,0 điểm)")
            elif read_magic(path) != b"\x0a\x0d\x0d\x0a":
                errors.append(f"{path} không phải định dạng pcapng (lưu lại bằng Wireshark dạng .pcapng)")

    pdf = OUT / f"{NAME}.pdf"
    if pdf_needed:
        if not pdf.is_file():
            errors.append(f"chưa có {pdf}: chạy lệnh build trước")
        elif pdf.stat().st_mtime < max(p.stat().st_mtime for p in report_sources()):
            errors.append(f"{pdf.name} cũ hơn file nguồn: chạy lại build")
    return errors, warnings


def report_sources():
    sources = {MASTER}
    for line in MASTER.read_text(encoding="utf-8").splitlines():
        match = INCLUDE.match(line.strip())
        if match:
            sources.add((HERE / match.group(1)).resolve())
    return sources


def print_result(errors, warnings):
    for message in errors:
        print(f"LỖI   {message}")
    for message in warnings:
        print(f"CHÚ Ý {message}")
    print("Tự kiểm bằng mắt: mọi ảnh terminal thấy rõ prompt username@hostname; log và pcapng do nhóm tự chạy.")
    print(f"{len(errors)} lỗi, {len(warnings)} chú ý.")


def check(args):
    errors, warnings = check_report(args.captures, ref=args.ref)
    print_result(errors, warnings)
    return 1 if errors else 0


# ---------- Đóng gói ----------


def ascii_name(name):
    name = name.replace("đ", "d").replace("Đ", "D")
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return "".join(word[:1].upper() + word[1:] for word in re.findall(r"[A-Za-z0-9]+", name))


def pack(args):
    errors, warnings = check_report(args.captures, pdf_needed=True, ref=args.ref)
    print_result(errors, warnings)
    if errors and not args.force:
        print("Chưa đóng gói. Sửa hết lỗi, hoặc thêm --force nếu chỉ muốn đóng thử.")
        return 1
    names = [ascii_name(name) for name in args.names]
    zip_path = Path(args.out or OUT) / f"LabNetwork_Nhom{args.group}_{'_'.join(names)}.zip"
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    members = {"BaoCao_ThuHoach.pdf": OUT / f"{NAME}.pdf"}
    for name in CAPTURES:
        members[f"Captures/{name}"] = Path(args.captures) / name
    members = {arc: path for arc, path in members.items() if path.is_file()}
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for arc, path in members.items():
            archive.write(path, arc)
    with zipfile.ZipFile(zip_path) as archive:
        if archive.testzip() is not None:
            raise ReportError(f"{zip_path} bị hỏng")
        for info in archive.infolist():
            print(f"  {info.filename}  {info.file_size:,} byte")
    print(zip_path)
    return 1 if errors else 0


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--ref", default="main", help="nhánh GitHub cho link tới mã nguồn (mặc định main)")
    commands = parser.add_subparsers(dest="command", required=True)
    build_parser = commands.add_parser("build", help="ghép Markdown, xuất HTML và PDF vào out/")
    build_parser.add_argument("--no-pdf", action="store_true", help="chỉ ghép Markdown và HTML")
    check_parser = commands.add_parser("check", help="kiểm tra theo barem Doc_1")
    check_parser.add_argument("--captures", help="thư mục chứa 2 file pcapng")
    pack_parser = commands.add_parser("pack", help="kiểm tra rồi nén file nộp")
    pack_parser.add_argument("--captures", required=True, help="thư mục chứa 2 file pcapng")
    pack_parser.add_argument("--group", required=True, help="số nhóm")
    pack_parser.add_argument("--names", nargs="+", required=True, help="họ tên các thành viên")
    pack_parser.add_argument("--out", help="thư mục ghi file zip (mặc định out/)")
    pack_parser.add_argument("--force", action="store_true", help="vẫn nén dù còn lỗi")
    args = parser.parse_args(argv)
    try:
        return {"build": build, "check": check, "pack": pack}[args.command](args)
    except ReportError as error:
        print(f"Lỗi: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
