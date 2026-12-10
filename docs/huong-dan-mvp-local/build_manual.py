"""Build the illustrated Vietnamese manual from local screenshots."""

from __future__ import annotations

import html
import json
from pathlib import Path

from PIL import Image as PILImage
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, Table, TableStyle

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
OUTPUT = REPO / "output/pdf/huong-dan-mvp-local-openai-voyage.pdf"
ASSETS = HERE / "assets"
EXAMPLES = HERE / "examples"
PLANE_SHA = "6690cd238cd447ecc29c0787015af5db05f00ce9"
AGENT_SHA = "c1570c5c1d6d3f9e754541c41885dd6ef127f83c"
W, H = landscape(A4)
M = 36
CW = W - M * 2
INK = colors.HexColor("#202a3b")
MUTED = colors.HexColor("#5d697c")
BLUE = colors.HexColor("#3558d4")
LINE = colors.HexColor("#dfe5ed")
PALE = colors.HexColor("#f4f6fa")
for name, filename in (
    ("Body", "arial.ttf"),
    ("BodyBold", "arialbd.ttf"),
    ("BodyItalic", "ariali.ttf"),
    ("Code", "consola.ttf"),
):
    pdfmetrics.registerFont(TTFont(name, "C:/Windows/Fonts/" + filename))
pdfmetrics.registerFontFamily("Body", normal="Body", bold="BodyBold", italic="BodyItalic")
OUTPUT.parent.mkdir(parents=True, exist_ok=True)
c = canvas.Canvas(str(OUTPUT), pagesize=(W, H), pageCompression=1)
c.setTitle("Demo MVP local - OpenAI GPT-6 Luna và Voyage")
c.setAuthor("AndyAnh174")
c.setSubject("Demo local: owner, project, Agent, log, OpenAI RCA và Voyage RAG")
c.setViewerPreference("DisplayDocTitle", "true")
page_number = 0
used_images = []


def para(text, x, top, width, size=10.4, leading=None, color=INK, bold=False):
    style = ParagraphStyle(
        "manual",
        fontName="BodyBold" if bold else "Body",
        fontSize=size,
        leading=leading or size * 1.45,
        textColor=color,
        alignment=TA_LEFT,
    )
    p = Paragraph(text, style)
    _, height = p.wrap(width, 1000)
    if top - height < 34:
        raise ValueError(f"Text overflow page {page_number}: {text[:65]}")
    p.drawOn(c, x, top - height)
    return top - height


def page(title, intro="", section="HƯỚNG DẪN THAO TÁC"):
    global page_number
    if page_number:
        c.showPage()
    page_number += 1
    c.bookmarkPage(f"p{page_number}")
    c.addOutlineEntry(title, f"p{page_number}", level=0)
    c.setFillColor(BLUE)
    c.rect(M, H - 27, 18, 3, fill=1, stroke=0)
    c.setFont("BodyBold", 8)
    c.drawString(M + 26, H - 27, "DATAOPS / " + section)
    c.setFont("Body", 8)
    c.setFillColor(MUTED)
    c.drawRightString(W - M, H - 27, "06/11/2026 · source cloud " + PLANE_SHA[:7])
    c.setFillColor(INK)
    c.setFont("BodyBold", 22)
    c.drawString(M, H - 62, title)
    y = H - 78
    if intro:
        y = para(intro, M, y, CW, size=10.2, color=MUTED) - 12
    c.setStrokeColor(LINE)
    c.line(M, 30, W - M, 30)
    c.setFont("Body", 7.5)
    c.setFillColor(MUTED)
    c.drawString(
        M, 16, "DataOps Agent + Control Plane | Ảnh demo được ghi rõ; không chứa khóa thật"
    )
    c.drawRightString(W - M, 16, str(page_number))
    return y


def heading(text, x, y, width):
    return para(text, x, y, width, size=12, bold=True) - 9


def bullets(items, x, y, width, size=10.4):
    for number, text in enumerate(items, 1):
        y = para(f"<b>{number}.</b> {text}", x, y, width, size=size) - 9
    return y


def code(text, x, y, width, size=8.5, label=None):
    lines = text.strip("\n").splitlines()
    leading = size * 1.4
    padding = 12
    if label:
        y = para(html.escape(label), x, y, width, size=9.3, bold=True) - 6
    for line in lines:
        if pdfmetrics.stringWidth(line, "Code", size) > width - padding * 2 + 1:
            raise ValueError(f"Code too wide page {page_number}: {line}")
    height = len(lines) * leading + padding * 2
    if y - height < 37:
        raise ValueError(f"Code too tall page {page_number}")
    c.setFillColor(PALE)
    c.setStrokeColor(LINE)
    c.roundRect(x, y - height, width, height, 6, fill=1, stroke=1)
    t = c.beginText(x + padding, y - padding - size)
    t.setFont("Code", size)
    t.setFillColor(INK)
    t.setLeading(leading)
    for line in lines:
        t.textLine(line)
    c.drawText(t)
    return y - height - 12


def table(rows, widths, x, y, size=9.2):
    style = ParagraphStyle(
        "cell", fontName="Body", fontSize=size, leading=size * 1.4, textColor=INK
    )
    content = [[Paragraph(str(value), style) for value in row] for row in rows]
    t = Table(content, colWidths=widths, hAlign="LEFT")
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), PALE),
                ("LINEBELOW", (0, 0), (-1, 0), 0.7, LINE),
                ("LINEBELOW", (0, 1), (-1, -1), 0.35, LINE),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    _, height = t.wrap(sum(widths), 1000)
    if y - height < 36:
        raise ValueError(f"Table too tall page {page_number}")
    t.drawOn(c, x, y - height)
    return y - height - 14


def screenshot(title, intro, image_name, caption):
    y = page(title, intro)
    path = ASSETS / image_name
    with PILImage.open(path) as im:
        iw, ih = im.size
    scale = min(CW / iw, (y - 62) / ih)
    width, height = iw * scale, ih * scale
    x = (W - width) / 2
    c.setStrokeColor(LINE)
    c.rect(x, y - height, width, height, stroke=1, fill=0)
    c.drawImage(str(path), x, y - height, width=width, height=height)
    para(caption, M, y - height - 7, CW, size=7.8, color=MUTED)
    used_images.append(image_name)


def flow_box(x, y, width, title, subtitle):
    c.setFillColor(colors.white)
    c.setStrokeColor(LINE)
    c.roundRect(x, y - 62, width, 62, 7, fill=1, stroke=1)
    para(title, x + 12, y - 12, width - 24, size=11, bold=True)
    para(subtitle, x + 12, y - 32, width - 24, size=8.4, color=MUTED)


def arrow(x1, y, x2):
    c.setStrokeColor(BLUE)
    c.setFillColor(BLUE)
    c.setLineWidth(1.2)
    c.line(x1, y, x2 - 4, y)
    p = c.beginPath()
    p.moveTo(x2, y)
    p.lineTo(x2 - 6, y + 3)
    p.lineTo(x2 - 6, y - 3)
    p.close()
    c.drawPath(p, fill=1, stroke=0)


# 01
y = page(
    "Demo MVP trên máy tính: OpenAI + Voyage",
    "Bản hướng dẫn local cho buổi demo với thầy. Không dùng VPS, public domain hoặc tunnel.",
    "MVP LOCAL / 3 TERMINAL",
)
y = para("Chạy đúng hai sản phẩm, bằng dữ liệu demo", M, y, CW, size=17, bold=True) - 22
bw = (CW - 52) / 3
flow_box(M, y, bw, "Agent thật / Node 22+", "Portable mode, provider=local, 2 scenario")
flow_box(M + bw + 26, y, bw, "Control Plane trên PC", "FastAPI + SQLite ổ D + Elasticsearch local")
flow_box(M + (bw + 26) * 2, y, bw, "Cloud AI", "GPT-6 Luna + Voyage voyage-4-lite / 1024")
arrow(M + bw + 3, y - 31, M + bw + 23)
arrow(M + bw * 2 + 29, y - 31, M + bw * 2 + 49)
y -= 88
y = bullets(
    [
        "<b>Terminal 1:</b> nhập hai khóa bằng prompt ẩn và mở Platform ở 127.0.0.1:8000.",
        "<b>Chrome:</b> tạo owner, project Local demo và project token.",
        "<b>Terminal 2:</b> Agent kiểm tra dữ liệu thật của fixture, upload report/log và tạo run/incident.",
        "<b>Terminal 3:</b> dùng tài khoản operator để collect evidence, nạp runbook, gọi AI và evaluate policy.",
    ],
    M,
    y,
    CW,
    size=10.4,
)
para(
    "<b>Phạm vi kiểm chứng:</b> 147 test đạt, gồm Agent bundle thật qua API/auth/SQLite/report/incident. "
    "Chưa nhập khóa và chưa xác nhận OpenAI/Voyage live. Ảnh UI dùng snapshot kiểm thử với Agent/Core "
    "thật, backend log trong ảnh là bộ nhớ; không có báo cáo AI giả thành công. Bản chạy thật của "
    "launcher dùng Elasticsearch local và hai API cloud.",
    M,
    y,
    CW,
    size=9.5,
    color=MUTED,
)

# 02
y = page(
    "Chuẩn bị / Dùng các thành phần đã có",
    "Đường dẫn bên dưới khớp máy hiện tại; nếu chuyển máy thì thay bằng thư mục tương ứng.",
)
y = table(
    [
        ["Thành phần", "Trên máy hiện tại", "Mục đích"],
        [
            "Source đã bổ sung cloud/local",
            "D:/HCMUTE/openai-voyage-20261106",
            "Nhánh codex/openai-luna-voyage, source " + PLANE_SHA[:7],
        ],
        [
            "Python có dependencies",
            "D:/HCMUTE/tieuluan/.venv/Scripts/python.exe",
            "Dùng lại venv, không tải thêm package nặng",
        ],
        ["Node.js", "22.23.1", "Agent yêu cầu Node >=22; không cần npm install để chạy bundle"],
        [
            "Elasticsearch",
            "http://127.0.0.1:9200",
            "Service đã có trên Docker Desktop; DataOps dùng namespace riêng",
        ],
        [
            "SQLite và artifact",
            "D:/HCMUTE/dataops-demo-runtime",
            "Ngoài Git; giữ metadata và output của từng run",
        ],
        [
            "Khóa API",
            "OpenAI và Voyage",
            "Hai khóa riêng; không phải project token hoặc tài khoản Web",
        ],
    ],
    [175, 310, CW - 485],
    M,
    y,
    size=9,
)
y = (
    para(
        "Bật Docker Desktop và giữ Elasticsearch hiện có chạy. Bản demo không build Docker API, "
        "không chạy thêm PostgreSQL/Kibana và không tải Ollama. Tại thời điểm chuẩn bị, ổ C rất ít "
        "trống nên dữ liệu mới được đặt ở ổ D.",
        M,
        y,
        CW,
        size=10,
    )
    - 12
)
para(
    "Cần Internet để gọi OpenAI/Voyage. Việc đã cài adapter không tạo API key hoặc quyền truy cập "
    "model cho tài khoản. Launcher chỉ hỏi key trong Terminal; không gửi key vào chat hoặc commit "
    "vào repo.",
    M,
    y,
    CW,
    size=10,
    color=MUTED,
)

# 03
y = page(
    "1 / Terminal 1: khởi động Platform",
    "Mở PowerShell, chạy các dòng dưới đây. Khi hiện prompt, nhập khóa của OpenAI và Voyage; ký tự không hiển thị.",
)
y = code(
    r"""Set-Location "D:\HCMUTE\openai-voyage-20261106"
$Python = "D:\HCMUTE\tieuluan\.venv\Scripts\python.exe"
& $Python .\demo\local\runner.py start --verify-cloud""",
    M,
    y,
    CW,
    size=11,
)
y = bullets(
    [
        "--verify-cloud gửi tối đa hai request tổng hợp tuần tự: một embedding và một RCA JSON. Không gửi dữ liệu production.",
        "Chỉ khi output là live_passed mới xem hai provider đã đạt preflight. Nếu lỗi, đọc stage/http_status và sửa key/quota/model access.",
        "Sau đó mở Chrome: <b>http://127.0.0.1:8000/</b>. Giữ Terminal 1 mở trong suốt buổi demo.",
        "Nếu bỏ --verify-cloud, app mới chỉ được cấu hình, chưa chứng minh model thật hoạt động.",
    ],
    M,
    y,
    CW,
    size=10.7,
)
para(
    "API chỉ bind loopback. Hai key nằm trong môi trường process API; helper không lưu key vào "
    "file hoặc repo. Khi mở phiên mới cần nhập lại, trừ khi bạn đã đặt key trong môi trường "
    "process của mình.",
    M,
    y,
    CW,
    size=10,
    color=MUTED,
)

# 04
screenshot(
    "2 / Chrome: tạo owner lần đầu",
    "Mở /setup, đặt email, mật khẩu từ 12 ký tự và tên workspace. Những lần sau đăng nhập bằng /login.",
    "owner.jpg",
    "Ảnh minh họa giao diện setup; dùng tài khoản demo của riêng bạn. Không có public signup.",
)

# 05
screenshot(
    "3 / Tạo project với provider Local demo",
    "Projects → Add project. Name: Local MVP; Provider: Local demo; project reference: local/mvp-demo; default branch: main.",
    "project-local.jpg",
    "Bấm Create project. Provider local là portable mode của Agent, không giả mạo một GitHub Actions run.",
)

# 06
screenshot(
    "4 / Tạo project token cho Agent",
    "Trong project bấm Create Agent token, copy giá trị được hiển thị một lần. Trang Tokens chỉ hiển thị prefix và metadata.",
    "tokens.jpg",
    "Token này chỉ phục vụ Agent gửi run/log/report. Không nhập OpenAI/Voyage key vào đây; không dùng token này để gọi operator API.",
)

# 07
y = page(
    "5 / Terminal 2: chạy hai scenario",
    "Mở một Terminal mới; Terminal 1 vẫn chạy. Nhập project token vào prompt ẩn.",
)
y = code(
    r"""Set-Location "D:\HCMUTE\openai-voyage-20261106"
$Python = "D:\HCMUTE\tieuluan\.venv\Scripts\python.exe"
& $Python .\demo\local\runner.py agent --scenario both""",
    M,
    y,
    CW,
    size=11,
)
y = table(
    [
        ["Scenario", "Dữ liệu / kiểm tra", "Kết quả phải thấy"],
        [
            "success",
            "3 dòng, customer_id nguyên; amount trong 0..10000",
            "SUCCESS; report 2 check đạt; có trusted-output.json",
        ],
        [
            "failure",
            "customer_id=2 có amount=125000",
            "FAILED tại data-quality; report upload trước FAILED; không có trusted-output.json; tạo incident",
        ],
    ],
    [110, 325, CW - 435],
    M,
    y,
    size=10,
)
y = (
    para(
        "Helper tải Agent bundle đã pin commit và kiểm tra SHA-256; không cần npm install. "
        "Mỗi run có external ID và thư mục riêng. Publish ở đây là ghi file JSON local, không "
        "deploy ứng dụng production.",
        M,
        y,
        CW,
        size=10,
    )
    - 12
)
para(
    "Pipeline failure trả exit_code=1 đúng kỳ vọng; helper tổng thể trả 0 khi cả hai scenario diễn ra "
    "đúng. Cloud/admin key không được truyền cho stage. Workflow add-mask và integration token "
    "được che khỏi terminal local.",
    M,
    y,
    CW,
    size=10,
    color=MUTED,
)

# 08
screenshot(
    "6 / Chrome: đối chiếu hai pipeline run",
    "Mở project → Pipeline runs. Chọn Success để xem ca hợp lệ; chọn Failed và incident Open để xem ca lỗi.",
    "runs.jpg",
    "Ảnh từ Agent thật chạy trên fixture kiểm thử. ID guide-success/guide-failure chỉ minh họa; khi chạy helper bạn sẽ có ID local-* mới.",
)

# 09
screenshot(
    "7 / Đọc log và Data Quality failure",
    "Trong run lỗi, xem log và failed stage=data-quality. Có thể chọn Log level = Error để lọc các dòng lỗi amount vượt ngưỡng.",
    "logs.jpg",
    "Dữ liệu fixture có đúng 3 dòng; report có 2 check và 1 lỗi range. Ca lỗi dừng trước publish, không chỉ đổi một nhãn trạng thái.",
)

# 10
y = page(
    "8 / Terminal 3: gọi AI và RAG thủ công",
    "Mở Terminal mới. Nhập email/mật khẩu OWNER hoặc OPERATOR của instance local, không nhập API key hay project token ở bước này.",
)
y = code(
    r"""Set-Location "D:\HCMUTE\openai-voyage-20261106"
$Python = "D:\HCMUTE\tieuluan\.venv\Scripts\python.exe"
& $Python .\demo\local\runner.py analyze""",
    M,
    y,
    CW,
    size=11,
)
y = bullets(
    [
        "Helper chọn incident local/mvp-demo mới nhất; có thể truyền --incident-id để chọn cụ thể.",
        "Collect evidence từ metadata + log + Data Quality report; nạp runbook đúng project/provider/failed stage.",
        "Voyage tạo vector tài liệu và câu hỏi đúng input_type; GPT-6 Luna trả RCA strict JSON. Schema/citation/knowledge validation vẫn áp dụng.",
        "Helper evaluate policy rồi in URL incident. Không approve hoặc execute recovery tự động.",
    ],
    M,
    y,
    CW,
    size=10.4,
)
y = table(
    [
        ["Sau khi chạy thật đạt", "Cần kiểm tra"],
        ["analysis_status=VALIDATED", "Root cause phù hợp dữ liệu và citation có thật"],
        ["model=gpt-6-luna", "Embedding: voyage/voyage-4-lite"],
        [
            "REQUIRE_APPROVAL hoặc DENIED",
            "Đọc action, risk, decision reasons; không suy ra đã recovery thành công",
        ],
    ],
    [270, CW - 270],
    M,
    y,
    size=9.4,
)

# 11
screenshot(
    "9 / Incident trước khi gọi AI",
    "Trước analyze, incident chưa có RCA là bình thường. Sau khi chạy Terminal 3 thành công, tải lại trang và đọc report/model/embedding.",
    "incident-before-ai.jpg",
    "Ảnh cố ý giữ trạng thái trước AI; không dùng báo cáo giả để tuyên bố OpenAI/Voyage đã hoạt động. Cần kiểm chứng bằng key thật trên máy bạn.",
)

# 12
y = page(
    "Kịch bản demo 5 phút và xử lý lỗi",
    "Dữ liệu 3 dòng chứng minh luồng vận hành; không thay thế benchmark chất lượng model trên log prod/dev/CI.",
)
col = (CW - 22) / 2
xr = M + col + 22
yl = bullets(
    [
        "Giới thiệu: Agent chạy stage; Control Plane theo dõi và phân tích sự cố.",
        "Cho thấy ca SUCCESS có report đạt và trusted-output.json.",
        "Cho thấy ca FAILED, report nêu customer_id=2 vượt range; publish bị chặn.",
        "Chạy analyze, mở RCA thật và chỉ ra model, embedding, citation và policy.",
        "Nêu giới hạn: chưa có local recovery executor; đây là demo một nhóm tin cậy, chưa phải production multi-tenant.",
    ],
    M,
    y,
    col,
    size=10,
)
para(
    "Kết thúc: Ctrl+C Terminal 1. Không cần stop Elasticsearch dùng chung. SQLite và artifacts "
    "ở dataops-demo-runtime được giữ; mở lại API bằng cùng launcher để xem lịch sử.",
    M,
    yl,
    col,
    size=9.6,
    color=MUTED,
)
yr = table(
    [
        ["Lỗi", "Cách kiểm tra"],
        ["ES connection refused", "Docker Desktop/Elasticsearch local ở 9200 có chạy không?"],
        [
            "401 / 403",
            "Phân biệt API key, project token và account operator; project ref/provider phải khớp",
        ],
        ["Cloud preflight thất bại", "Đọc stage/http_status; kiểm tra key, quota và model access"],
        [
            "409 / 422 / 503 RCA",
            "Thiếu evidence / output validation không đạt / provider hoặc store unavailable",
        ],
        [
            "Không có report",
            "Kiểm tra Terminal 1 và output Terminal 3; không giả trạng thái thành công",
        ],
    ],
    [125, col - 125],
    xr,
    y,
    size=9,
)
para(
    '<link href="https://github.com/AndyAnh174/dataops-control-plane/pull/7">Source / PR #7</link><br/>'
    '<link href="https://developers.openai.com/api/docs/models/gpt-6-luna">OpenAI GPT-6 Luna</link><br/>'
    '<link href="https://docs.voyageai.com/docs/embeddings">Voyage text embeddings</link><br/>'
    "CLI: demo/local/runner.py · Hướng dẫn: docs/18-local-mvp-demo.md.<br/>"
    "Trong lần chuẩn bị: 147 test đạt; CI quality, Elasticsearch và container đều đạt. "
    "Agent/API/SQLite/report/incident đã thử thật với fixture; "
    "OpenAI/Voyage live chưa xác nhận vì chưa nhập khóa.",
    xr,
    yr,
    col,
    size=9.2,
    color=MUTED,
)

if page_number != 12:
    raise ValueError("Expected 12 pages")
c.save()
(HERE / "manifest.json").write_text(
    json.dumps(
        {
            "date": "2026-11-06",
            "source_sha": PLANE_SHA,
            "pages": page_number,
            "screenshots": used_images,
            "cloud_live_verified": False,
            "real_agent_fixture_verified": True,
        },
        ensure_ascii=False,
        indent=2,
    ),
    encoding="utf-8",
)
print(json.dumps({"pdf": str(OUTPUT), "pages": page_number, "screenshots": len(used_images)}))
