"""仅提取文字。子进程从标准输入读原始文件，不接收应用的环境密钥。"""
import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

MAX_BYTES = 4 * 1024 * 1024
MAX_TEXT = 80000
EXTENSIONS = {'.md', '.markdown', '.txt', '.pdf', '.docx'}


class InvalidDocument(Exception):
    pass


def parts_text(parts):
    size = 0
    result = []
    for part in parts:
        if not part.strip():
            continue
        size += len(part) + (2 if result else 0)
        if size > MAX_TEXT:
            raise InvalidDocument('正文超过 8 万字，请拆成几份再添加。')
        result.append(part)
    return '\n\n'.join(result)


def word_paragraphs(data):
    from defusedxml import ElementTree

    with zipfile.ZipFile(io.BytesIO(data)) as doc:
        info = doc.getinfo('word/document.xml')
        if info.file_size > 8 * 1024 * 1024:
            raise InvalidDocument('文档内容太大，请拆分后再添加。')
        root = ElementTree.fromstring(doc.read(info), forbid_dtd=True)
    for paragraph in root.iterfind('.//{*}p'):
        yield ''.join(n.text or '' for n in paragraph.iterfind('.//{*}t'))


def extract(data: bytes, extension: str) -> str:
    if extension == '.pdf':
        from pypdf import PdfReader
        pdf = PdfReader(io.BytesIO(data))
        if pdf.is_encrypted:
            raise InvalidDocument('请先解除 PDF 的密码保护。')
        if len(pdf.pages) > 150:
            raise InvalidDocument('PDF 超过 150 页，请拆分后再添加。')
        text = parts_text(page.extract_text() for page in pdf.pages)
    elif extension == '.docx':
        text = parts_text(word_paragraphs(data))
    elif extension in ('.txt', '.md', '.markdown'):
        try:
            text = data.decode('utf-8-sig')
        except UnicodeDecodeError:
            raise InvalidDocument('请将文本另存为 UTF-8 后重试。') from None
    else:
        raise InvalidDocument('请选择 Markdown、TXT、PDF 或 DOCX 文件。')
    text = text.strip().replace('\r\n', '\n')
    if not text:
        raise InvalidDocument('没有读到文字。扫描件需要先转成文字。')
    if len(text) > MAX_TEXT:
        raise InvalidDocument('正文超过 8 万字，请拆成几份再添加。')
    if any(ord(c) < 32 and c not in '\t\n\r' for c in text):
        raise InvalidDocument('文件包含无法识别的内容，请另存为纯文本后重试。')
    return text


def parse(data: bytes, extension: str) -> str:
    if extension not in EXTENSIONS or not 0 < len(data) <= MAX_BYTES:
        raise InvalidDocument('请添加不超过 4 MB 的 Markdown、TXT、PDF 或 DOCX 文件。')
    if extension not in ('.pdf', '.docx'):
        return extract(data, extension)
    try:
        child = subprocess.run(
            [sys.executable, '-I', str(Path(__file__).resolve()), extension],
            env={k: os.environ[k] for k in ('SYSTEMROOT', 'WINDIR', 'LANG') if k in os.environ},
            input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            check=True, timeout=18)
        result = json.loads(child.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise InvalidDocument('文档过于复杂，请拆分或另存为文本后重试。') from None
    if 'error' in result:
        raise InvalidDocument(result['error'])
    return result['text']


if __name__ == '__main__':
    if sys.platform == 'linux':
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (384 * 1024**2, 384 * 1024**2))
        resource.setrlimit(resource.RLIMIT_CPU, (12, 12))
    try:
        output = {'text': extract(sys.stdin.buffer.read(MAX_BYTES), sys.argv[1])}
    except InvalidDocument as exc:
        output = {'error': str(exc)}
    except Exception:
        output = {'error': '无法读取文档，请确认格式正确且文件未损坏。'}
    print(json.dumps(output))
