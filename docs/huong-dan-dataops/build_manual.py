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
OUTPUT = REPO / "output/pdf/huong-dan-dataops-agent-control-plane.pdf"
ASSETS = HERE / "assets"
EXAMPLES = HERE / "examples"
PLANE_SHA = "1e1674614c878fc1f6e4e19ca6d1192dac663ddd"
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
c.setTitle("Hướng dẫn từng bước DataOps Agent và Control Plane")
c.setAuthor("AndyAnh174")
c.setSubject("Cài đặt, GitHub onboarding, log, RCA thủ công, policy và verification")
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
    c.drawRightString(W - M, H - 27, "06/11/2026 · snapshot main " + PLANE_SHA[:7])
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
    "Dùng DataOps từ đầu đến chạy AI thủ công",
    "Tài liệu thao tác cho chủ instance, người vận hành và người tích hợp GitHub Actions.",
    "SỔ TAY CÓ HÌNH ẢNH",
)
y = para("Hai sản phẩm, một luồng vận hành", M, y - 2, CW, size=18, bold=True) - 24
bw = (CW - 52) / 3
flow_box(M, y, bw, "Repository ứng dụng", "Source, dataops.yaml và GitHub workflow")
flow_box(M + bw + 26, y, bw, "DataOps Agent", "Chạy stage; gửi event, log và report")
flow_box(M + (bw + 26) * 2, y, bw, "Control Plane", "Web UI, incident, AI/RAG và recovery")
arrow(M + bw + 3, y - 31, M + bw + 23)
arrow(M + bw * 2 + 29, y - 31, M + bw * 2 + 49)
y -= 92
y = heading("AI đã chạy được chưa?", M, y, CW)
y = (
    para(
        "<b>Có đường gọi RCA thủ công trong code; chưa xác nhận model thật đang phục vụ.</b> "
        "Ngày 06/11/2026, kiểm tra /api/tags từ máy tác nghiệp bị timeout ở địa chỉ public "
        "(10 giây) và LAN (8 giây). Điều này chưa đủ để kết luận dịch vụ hỏng trên mọi đường mạng.",
        M,
        y,
        CW,
        size=11,
    )
    - 15
)
y = (
    para(
        "Luồng cần thực hiện: <b>run lỗi → collect-evidence → runbook/RAG → analyze → đọc RCA "
        "→ evaluate policy → phê duyệt → execute → verification</b>. Ingestion hiện chưa tự nối "
        "toàn bộ chuỗi này.",
        M,
        y,
        CW,
        size=10.7,
    )
    - 15
)
para(
    "<b>Phạm vi ảnh:</b> các màn Platform được chụp từ sandbox cùng code với main đã merge. "
    "Run, log và RCA là dữ liệu mẫu; LLM/embedding của sandbox là giả. Hai ảnh GitHub là form "
    "trống và một run lịch sử có thật. Không ảnh nào chứng minh Ollama đã phân tích thành công "
    "trong lần lập tài liệu này. Bản hiện tại dùng cho demo nhóm tin cậy; các lỗi phân quyền/"
    "production-readiness đã báo vẫn cần xử lý trước khi mở rộng sử dụng.",
    M,
    y,
    CW,
    size=9.5,
    color=MUTED,
)

# 02
y = page(
    "Bản đồ thao tác và các loại quyền",
    "Đi lần lượt từ hạ tầng, kết nối repo đến phân tích và phục hồi.",
)
y = table(
    [
        ["Giai đoạn", "Trang", "Kết quả cần thấy"],
        [
            "Cài Platform và cấu hình AI",
            "3-4",
            "API/Web chạy; database/log store healthy; kiểm tra model riêng",
        ],
        [
            "Owner, project, token, GitHub Secrets",
            "5-9",
            "Project đúng owner/repository; CI dùng project token",
        ],
        [
            "Workflow, run thành công và ca lỗi",
            "10-14",
            "Có run/log; run lỗi tạo incident; dừng stage phía sau lỗi",
        ],
        ["Gọi AI bằng PowerShell", "15-18", "Evidence đủ; RCA VALIDATED và citation kiểm tra được"],
        ["Policy, recovery, verification", "19-20", "Chỉ RESOLVED sau callback PASSED hợp lệ"],
        [
            "Xử lý lỗi, endpoint public, checklist",
            "21-23",
            "Biết dừng ở bước nào và cần lưu bằng chứng gì",
        ],
    ],
    [190, 50, CW - 240],
    M,
    y,
    size=8.8,
)
table(
    [
        ["Loại quyền", "Nơi sử dụng", "Giới hạn"],
        [
            "OWNER / OPERATOR session",
            "Web hoặc /auth/login",
            "Gọi evidence, analyze và recovery theo role",
        ],
        [
            "Project integration token",
            "GitHub Secrets: DATAOPS_TOKEN",
            "CI gửi run/log/report; không gọi operator actions",
        ],
        [
            "Instance / provider credential",
            "Runtime của Platform",
            "Instance token có quyền rộng tương thích cũ; GitHub read/write token phục vụ chiều Platform gọi GitHub",
        ],
    ],
    [170, 215, CW - 385],
    M,
    y,
    size=8.5,
)

# 03
y = page(
    "01 / Khởi động Control Plane",
    "Ví dụ cho instance mới, PowerShell 7 và Docker Desktop. Khi khởi động lại instance đã có dữ liệu, dùng lại secret cũ.",
)
y = code(
    f"""git clone https://github.com/AndyAnh174/dataops-control-plane.git dataops-lab
cd dataops-lab
git checkout {PLANE_SHA}
$env:DATAOPS_POSTGRES_PASSWORD = Read-Host "Database password" -MaskInput
$env:DATAOPS_AGENT_TOKEN = Read-Host "Instance operator token" -MaskInput
$env:DATAOPS_PUBLIC_URL = "http://localhost:8000"
$env:DATAOPS_WEB_SESSION_COOKIE_SECURE = "false"
docker compose config --quiet
docker compose up -d --build
docker compose ps""",
    M,
    y,
    CW,
    size=9.2,
)
y = table(
    [
        ["Thành phần", "Địa chỉ local", "Kiểm tra"],
        [
            "Platform Web/API",
            "http://localhost:8000/setup",
            "Lần đầu tạo owner; lần sau dùng /login",
        ],
        [
            "Health",
            "http://localhost:8000/health",
            "200 chỉ xác nhận app trả lời, chưa chứng minh AI/dependency hoạt động",
        ],
        [
            "Elasticsearch / Kibana",
            "localhost:9201 / localhost:5602",
            "Dùng nội bộ/local; Compose có volume cho dữ liệu",
        ],
    ],
    [160, 215, CW - 375],
    M,
    y,
    size=9,
)
para(
    "Compose khởi động API/Web, PostgreSQL, Elasticsearch và Kibana; Ollama là dịch vụ cấu hình "
    "riêng. Merge Git không tự cập nhật server public. Với instance hiện có, rollout đúng image "
    "theo quy trình backup/upgrade của môi trường.",
    M,
    y,
    CW,
    size=9.6,
    color=MUTED,
)

# 04
y = page(
    "02 / Cấu hình AI và kiểm tra kết nối",
    "Ví dụ thử Ollama. Qwen là cấu hình để thử lại, không phải kết luận đã đạt RCA production.",
)
col = (CW - 22) / 2
xr = M + col + 22
yl = heading("Đặt trước khi tạo lại service API", M, y, col)
yl = code(
    """$env:DATAOPS_LLM_PROVIDER = "ollama"
$env:DATAOPS_LLM_URL = "http://host.docker.internal:11434"
$env:DATAOPS_LLM_MODEL = "qwen3.5:4b"
$env:DATAOPS_EMBEDDING_PROVIDER = "ollama"
$env:DATAOPS_EMBEDDING_URL = "http://host.docker.internal:11434"
$env:DATAOPS_EMBEDDING_MODEL = "bge-m3:567m"
$env:DATAOPS_EMBEDDING_DIMENSIONS = "1024"
docker compose up -d --no-deps api""",
    M,
    yl,
    col,
    size=7.8,
)
yl = (
    para(
        "Nếu Ollama nằm trên máy khác, đổi <b>cả hai URL</b> thành địa chỉ truy cập được từ container. "
        "Máy LAN đã dùng trong dự án: 192.168.1.80:11434. localhost trong container không phải máy "
        "chủ Ollama.",
        M,
        yl,
        col,
        size=9.5,
    )
    - 12
)
para(
    "Nếu thiếu model, vào máy chạy Ollama rồi pull lần lượt đúng tag trong cấu hình. Main mặc "
    "định dùng gemma4:e2b; muốn thử Qwen phải đặt model rõ ràng.",
    M,
    yl,
    col,
    size=9.5,
)
yr = heading("Một request từ chính container API", xr, y, col)
yr = code(
    """@'
import os, json, urllib.request
url = os.environ["DATAOPS_LLM_URL"] + "/api/tags"
with urllib.request.urlopen(url, timeout=10) as r:
    print([m["name"] for m in json.load(r)["models"]])
'@ | docker compose exec -T api python -""",
    xr,
    yr,
    col,
    size=8,
)
yr = (
    para(
        "Phải thấy đúng tên model. Nếu hai URL khác nhau, lặp lại với DATAOPS_EMBEDDING_URL. "
        "Có tag chưa chứng minh RCA vượt schema/citation validation. Khi thử VPS chỉ gửi một "
        "yêu cầu phân tích mỗi lần.",
        xr,
        yr,
        col,
        size=9.5,
    )
    - 12
)
table(
    [
        ["Provider trên main", "Cấu hình riêng"],
        [
            "LLM: Ollama, OpenAI, Gemini, DeepSeek",
            "URL/model/key phù hợp từng client; không chỉ đổi provider",
        ],
        ["Embedding: Ollama hoặc Gemini", "Gemini có model/dimension/key riêng"],
    ],
    [col * 0.52, col * 0.48],
    xr,
    yr,
    size=8.3,
)

# 05
screenshot(
    "03 / Tạo owner lần đầu",
    "Mở /setup, nhập email, mật khẩu từ 12 ký tự và tên workspace; bấm Create owner. Sau bootstrap dùng /login.",
    "01-owner-setup.jpg",
    "Ảnh sandbox: tài khoản ví dụ, mật khẩu đã che. Không có public signup; OWNER quản lý thành viên.",
)

# 06
screenshot(
    "04 / Thêm repository vào workspace",
    "Projects → Add project. Điền Name, GitHub Actions, owner/repository và default branch; bấm Create project.",
    "03-create-project.jpg",
    "Repository phải khớp GITHUB_REPOSITORY của repo ứng dụng; không nhập nguyên URL https://github.com/...",
)

# 07
screenshot(
    "05 / Tạo project token cho Agent",
    "Bấm Create Agent token, copy secret một lần rồi mở Tokens để xem prefix, trạng thái và hạn sử dụng.",
    "06-agent-tokens.jpg",
    "Ảnh chỉ có prefix. Lưu secret đầy đủ vào DATAOPS_TOKEN của repo; không dùng instance token thay project token.",
)

# 08
screenshot(
    "06 / Thêm GitHub Actions Secrets",
    "Repo → Settings → Secrets and variables → Actions → New repository secret. Tạo DATAOPS_URL và DATAOPS_TOKEN.",
    "12-github-secret-form.jpg",
    "Name=DATAOPS_URL, Secret=HTTPS endpoint; lặp lại với Name=DATAOPS_TOKEN, Secret=project token. Bấm Add secret cho mỗi mục. Ảnh là form trống, chưa lưu.",
)

# 09
screenshot(
    "07 / Lấy cấu hình trong Agent setup",
    "Bấm Agent setup. Copy workflow vào .github/workflows/dataops.yml và config vào dataops.yaml ở gốc repo.",
    "05-agent-setup.jpg",
    "127.0.0.1:8017 trong ảnh chỉ thuộc sandbox. GitHub-hosted runner không gọi được localhost của máy bạn.",
)

# 10
y = page(
    "08 / Hai file tối thiểu để chạy Agent",
    "Smoke test chỉ in thông báo, chưa build/deploy ứng dụng. Khi tích hợp thật, thay bằng lệnh test/build/data-quality của repo.",
)
code(
    (EXAMPLES / "dataops-workflow.yml").read_text(),
    M,
    y,
    col,
    size=8.1,
    label=".github/workflows/dataops.yml",
)
yr = code((EXAMPLES / "dataops.yaml").read_text(), xr, y, col, size=9, label="dataops.yaml")
yr = bullets(
    [
        "GitHub cung cấp Node 24 cho Action. Lệnh stage vẫn cần toolchain riêng; ví dụ đã cài Python 3.11.",
        "Agent tự nhận repo, commit, branch, run ID và attempt.",
        "Các stage chạy tuần tự; exit code khác 0 dừng pipeline và được gửi về Platform.",
        "Nếu có report, thêm reports.data_quality trỏ tới JSON đúng contract của Platform.",
    ],
    xr,
    yr,
    col,
    size=9.3,
)
para(
    "Agent v0 đối chiếu tại commit "
    + AGENT_SHA
    + ". Khi phát hành ổn định, có thể pin Action bằng "
    "commit này thay cho tag major.",
    xr,
    yr,
    col,
    size=8.5,
    color=MUTED,
)

# 11
screenshot(
    "09 / Chạy pipeline thành công đầu tiên",
    "Commit hai file và push lên nhánh workflow nhận; mở GitHub Actions. Vào project → Pipeline runs và chọn run Success.",
    "07-pipeline-runs.jpg",
    "Ảnh Platform dùng run mẫu 3001/3002. Lần chạy thật cần thấy run, commit, branch và log đúng repo; ảnh không phải run mới từ GitHub.",
)

# 12
y = page(
    "10 / Tạo một ca lỗi có kiểm soát",
    "Chỉ làm trong repo/nhánh demo. Mục tiêu là kiểm tra Agent gửi lỗi và Platform tạo incident.",
)
y = bullets(
    [
        "Sau khi smoke test thành công trên main, tạo nhánh demo/dataops-failure.",
        "Thay dataops.yaml bằng ví dụ bên dưới; commit và push. Workflow mẫu nhận demo/**.",
        "Actions phải thất bại tại data-quality. Stage phía sau không được chạy.",
        "Trong Platform, kiểm tra Failed + incident liên kết. Lưu run URL, commit và incident UUID.",
    ],
    M,
    y,
    CW,
)
y = code((EXAMPLES / "dataops-failure.yaml").read_text(), M, y, CW, size=9.3)
para(
    "Exception này là tín hiệu demo, không phải phép kiểm tra dữ liệu thật. Để đánh giá AI/RCA, "
    "cần report/log của sự cố có nguyên nhân và hành động chuẩn được xác nhận.",
    M,
    y,
    CW,
    size=10,
    color=MUTED,
)

# 13
screenshot(
    "Ví dụ / Run lỗi trên GitHub Actions",
    "Trong Actions, mở run rồi mở job lỗi để xem stage thất bại. Ảnh dưới là một lần chạy lịch sử của repo demo.",
    "11-github-failed-run.jpg",
    "Run thật #19 ngày 15/09/2026: data-quality thất bại. Ảnh lịch sử, không phải run được thực thi khi lập tài liệu.",
)

# 14
screenshot(
    "11 / Đọc log và lấy incident UUID",
    "Chọn run Failed → xem Failed stage → lọc Log level = Error. Bấm View incident; lấy UUID incident từ URL/trang chi tiết.",
    "08-run-error-log.jpg",
    "Ảnh dùng log mẫu. Web lọc trên tối đa 200 dòng đang tải; log production của ứng dụng cần nguồn thu riêng.",
)

# 15
y = page(
    "12 / Kết nối API bằng tài khoản operator",
    "Dùng PowerShell 7. Giữ nguyên cửa sổ này để dùng lại session ở các trang tiếp theo.",
)
y = code(
    """$Base = "https://dataops-console.andyanh.id.vn"
$Credential = Get-Credential -Message "DataOps OWNER / OPERATOR"
$login = @{
  Uri = "$Base/api/v1/auth/login"
  Method = "Post"
  ContentType = "application/json"
  Body = @{
    email = $Credential.UserName
    password = $Credential.GetNetworkCredential().Password
  } | ConvertTo-Json
  SessionVariable = "DataOpsSession"
}
$null = Invoke-RestMethod @login
$login.Body = $null
$list = Invoke-RestMethod "$Base/api/v1/incidents" -WebSession $DataOpsSession
$list.items | Select-Object id, status
$IncidentId = "<incident-UUID-cua-ban>"
$Path = "$Base/api/v1/incidents/$IncidentId"
$incident = Invoke-RestMethod $Path -WebSession $DataOpsSession""",
    M,
    y,
    CW,
    size=9.1,
)
para(
    "Thay Base bằng instance của bạn. Dùng UUID incident, không dùng số run GitHub. "
    "Project token bị từ chối ở operator API; VIEWER không được vận hành phân tích/recovery.",
    M,
    y,
    CW,
    size=10,
    color=MUTED,
)

# 16
y = page(
    "13 / Thu evidence và nạp runbook",
    "Collect evidence trước analyze. Runbook phải đúng project, provider và failed stage của incident.",
)
yl = code(
    """$request = @{
  Uri = "$Path/collect-evidence"
  Method = "Post"
  WebSession = $DataOpsSession
  TimeoutSec = 120
}
$evidence = Invoke-RestMethod @request
$evidence
$request = @{
  Uri = "$Path/evidence"
  WebSession = $DataOpsSession
}
Invoke-RestMethod @request""",
    M,
    y,
    col,
    size=8.8,
)
yl = bullets(
    [
        "Cần PIPELINE_METADATA và ít nhất một diagnostic evidence: log, Data Quality report hoặc diff.",
        "Đọc evidence_count và warnings. Repo private cần GitHub Contents-read credential để lấy diff.",
        "index-knowledge bổ sung tri thức cho tương lai; chính incident hiện tại bị loại khỏi retrieval của nó.",
    ],
    M,
    yl,
    col,
    size=9.2,
)
yr = code(
    """$document = @{
  document_type = "RUNBOOK"
  title = "Data quality recovery"
  content = @"
Inspect failed checks and affected rows.
Quarantine only invalid rows; validate again.
Require operator approval before recovery.
Escalate when evidence is incomplete.
"@
  source_uri = "manual://runbooks/data-quality"
  project_ref = $incident.pipeline_run.project_ref
  provider = $incident.pipeline_run.provider
  incident_type = $incident.pipeline_run.failed_stage
  version = "guide-v1"
} | ConvertTo-Json
$request = @{
  Uri = "$Base/api/v1/retrieval/documents"
  Method = "Post"
  ContentType = "application/json"
  Body = $document
  WebSession = $DataOpsSession
  TimeoutSec = 120
}
Invoke-RestMethod @request""",
    xr,
    y,
    col,
    size=7.7,
)
para(
    "Dùng runbook do người vận hành kiểm duyệt. Không đưa credential hoặc chỉ dẫn lấy từ log "
    "vào runbook.",
    xr,
    yr,
    col,
    size=9.1,
    color=MUTED,
)

# 17
y = page(
    "14 / Gọi RCA và kiểm tra báo cáo",
    "Đây là bước gọi LLM thật trên instance đã cấu hình. Chỉ gửi một yêu cầu rồi đọc kết quả trước khi thử tiếp.",
)
yl = code(
    """$request = @{
  Uri = "$Path/analyze"
  Method = "Post"
  WebSession = $DataOpsSession
  TimeoutSec = 600
}
$analysis = Invoke-RestMethod @request
$analysis | ConvertTo-Json -Depth 20
$request = @{
  Uri = "$Path/rca"
  WebSession = $DataOpsSession
}
$report = Invoke-RestMethod @request
$report.analysis_status
$report.root_cause
$report.evidence
$report.recommended_action""",
    M,
    y,
    col,
    size=8.8,
)
para(
    "HTTP 202 kèm analysis_status=VALIDATED là mốc thành công của API. Kiểm tra thêm nguyên "
    "nhân có đúng log và citation có tồn tại. Timeout client không vượt qua timeout reverse proxy.",
    M,
    yl,
    col,
    size=9.5,
)
yr = heading("Đọc những trường nào?", xr, y, col)
yr = table(
    [
        ["Trường", "Ý nghĩa"],
        ["analysis_status", "Report đã vượt validation"],
        ["root_cause / evidence", "Nguyên nhân đề xuất và claim gắn citation"],
        ["knowledge_document_ids", "Tri thức nằm trong retrieval allowlist"],
        ["recommended_action", "Đề xuất, parameters và approval flag"],
        ["missing_information", "Thiếu gì; policy có thể từ chối phục hồi"],
        ["model_name / duration_ms", "Model thực tế và thời gian phân tích"],
    ],
    [140, col - 140],
    xr,
    yr,
    size=8.7,
)
para(
    "VALIDATED xác nhận cấu trúc và ID tham chiếu theo rule; không chứng minh kết luận đúng "
    "về vận hành. Benchmark Decision không tự thay model RCA hoặc bảo đảm RCA đạt.",
    xr,
    yr,
    col,
    size=9.4,
    color=MUTED,
)

# 18
screenshot(
    "15 / Xem RCA trên Web UI",
    "Quay lại incident và tải lại trang. Xem Root cause analysis, trạng thái Validated, nguyên nhân và recommended action.",
    "09-rca-example.jpg",
    "MINH HỌA: report DEMO ONLY sinh bởi client giả illustration-only-no-real-llm. Không phải kết quả Ollama thật.",
)

# 19
screenshot(
    "16 / Đánh giá policy và phê duyệt",
    "Bấm Evaluate policy và đọc action/risk/reasons. Chỉ Approve plan khi đã kiểm tra bằng chứng và có quyền OWNER/OPERATOR.",
    "10-recovery-policy.jpg",
    "Ảnh policy Pending trên dữ liệu giả. Không approve/execute recovery trên GitHub hoặc production khi lập tài liệu.",
)

# 20
y = page(
    "17 / Execute và verification",
    "Chỉ thực hiện sau khi repo có recovery workflow, credential phù hợp và phép kiểm tra sau phục hồi.",
)
yl = heading("Chiều Platform gọi GitHub", M, y, col)
yl = code(
    """DATAOPS_GITHUB_TOKEN=<Contents-read token>
DATAOPS_GITHUB_RECOVERY_TOKEN=<Actions-write token>
DATAOPS_GITHUB_RECOVERY_WORKFLOW=dataops-recovery.yml""",
    M,
    yl,
    col,
    size=8,
)
yl = bullets(
    [
        "Recovery workflow phải tồn tại trên default branch và khai báo đủ input adapter gửi.",
        "Executor hỗ trợ RETRY, QUARANTINE, ROLLBACK_IMAGE. CREATE_PR chưa có capability dispatch.",
        "Bấm Execute recovery một lần. Workflow và parameters phải phù hợp repo; không mang recovery demo vào production rồi chạy ngay.",
        "Workflow kiểm tra sau phục hồi và gửi callback có attempt ID, idempotency_key và external_reference khớp.",
    ],
    M,
    yl,
    col,
    size=9.2,
)
yr = table(
    [
        ["Trạng thái", "Có thể kết luận"],
        ["REQUIRE_APPROVAL / PENDING", "Đang chờ người vận hành"],
        ["DENIED", "Không thực thi; đọc decision_reasons"],
        ["DISPATCHED", "Đã gửi request; chưa xác minh thành công"],
        ["VERIFIED + RESOLVED", "Callback PASSED hợp lệ; có thể đóng incident"],
        ["FAILED / ACTION_REQUIRED", "Cần kiểm tra hoặc xử lý tiếp"],
    ],
    [145, col - 145],
    xr,
    y,
    size=8.7,
)
yr = (
    para(
        "Policy yêu cầu RCA VALIDATED, confidence từ 0.80, không còn missing_information. "
        "Mutating action đều cần approval. Rollback cần hai image immutable và revision đầy đủ.",
        xr,
        yr,
        col,
        size=9.2,
    )
    - 12
)
para(
    "GET $Path/recovery-audit ghi nhận plan, người duyệt, dispatch và verification. "
    "DISPATCHED không đồng nghĩa recovery thành công.",
    xr,
    yr,
    col,
    size=9.2,
)

# 21
y = page(
    "Xử lý lỗi / Dừng đúng bước",
    "Không retry mù hoặc tăng timeout/context để che lỗi schema. Ghi status, incident ID, model và thời điểm.",
)
table(
    [
        ["Triệu chứng", "Kiểm tra và xử lý"],
        [
            "Không thấy run/log",
            "Workflow có nhận nhánh đó không? Agent có chạy stage? URL có gọi được từ runner? Repo ref có khớp project?",
        ],
        [
            "401 / 403",
            "Kiểm tra session, role, token hết hạn/revoked/scope. Project token không được gọi operator API.",
        ],
        [
            "404",
            "Dùng đúng UUID và instance; project/incident có thuộc workspace của tài khoản không?",
        ],
        [
            "409 khi analyze",
            "Thiếu evidence. Collect lại và kiểm tra metadata + log/report/diff chẩn đoán.",
        ],
        [
            "422 khi analyze",
            "Output/schema/citation/knowledge ID không đạt. Không có RCA hợp lệ; kiểm tra model/prompt. Bản này có thể vẫn hiện ANALYZING.",
        ],
        [
            "503 / model not found / timeout",
            "Kiểm tra Elasticsearch, URL từ container và model tags. Thử tuần tự, không gửi đồng thời nhiều request lên VPS.",
        ],
        [
            "504 / client hết thời gian",
            "Kiểm tra timeout proxy/app. Đọc GET rca trước khi tạo thêm analyze nếu chưa biết request cũ đã xong chưa.",
        ],
        [
            "Policy DENIED",
            "RCA thiếu thông tin, confidence thấp, action không thực thi hoặc rollback parameters chưa đủ.",
        ],
        [
            "DISPATCHED mãi",
            "Kiểm tra job recovery và callback verification; dispatch chưa chứng minh thành công.",
        ],
    ],
    [180, CW - 180],
    M,
    y,
    size=9,
)

# 22
y = page(
    "Phụ lục / Cho GitHub runner gọi Platform",
    "Nếu đã có domain/VPS, dùng cấu hình instance đó. Các lệnh bên dưới là hướng dẫn, chưa được chạy lên server trong lần lập tài liệu.",
)
y = (
    para(
        "GitHub-hosted runner cần endpoint HTTPS truy cập được. Đặt DATAOPS_PUBLIC_URL bằng "
        "domain thật và DATAOPS_WEB_SESSION_COOKIE_SECURE=true; dùng cùng endpoint trong "
        "GitHub secret DATAOPS_URL. Nếu chỉ thử localhost, dùng runner tự host cùng mạng/máy.",
        M,
        y,
        CW,
        size=10.2,
    )
    - 12
)
y = heading("Instance demo đã có: cập nhật API, giữ dữ liệu và reverse proxy", M, y, CW)
y = (
    para(
        "Sau khi kiểm tra backup, sửa <b>services.api.image</b> trong compose.yaml thành image "
        "bất biến bên dưới. File deploy/demo-vps của snapshot vẫn pin image cũ; chỉ pull mà không "
        "đổi image sẽ không đưa giao diện mới lên server.",
        M,
        y,
        CW,
        size=9.5,
    )
    - 10
)
y = code(
    """# services.api.image trong compose.yaml:
# ghcr.io/andyanh174/dataops-control-plane:sha-1e1674614c878fc1f6e4e19ca6d1192dac663ddd

# Bash, tren server dang chay instance demo
cd /opt/dataops-demo/control-plane
dataops_compose() {
  docker compose --env-file control-plane.env --env-file .env "$@"
}
backup_file="backup-before-upgrade-$(date +%Y%m%dT%H%M%S).sql"
dataops_compose exec -T postgres pg_dump -U dataops -d dataops > "$backup_file"
dataops_compose config --quiet
dataops_compose pull api
dataops_compose up -d --no-deps --pull never api
dataops_compose ps api postgres elasticsearch
curl --fail https://dataops-console.andyanh.id.vn/health""",
    M,
    y,
    CW,
    size=8.6,
)
para(
    "Kiểm tra file backup và dừng nếu bất kỳ bước nào lỗi. Giữ nguyên runtime secrets/volumes; "
    "không xóa volume để nâng cấp. Với HTTPS đang hoạt động, không cần đổi các vhost Nginx "
    "khác. Rollback bằng image cũ; nếu schema thay đổi, cần kế hoạch restore tương ứng.",
    M,
    y,
    CW,
    size=9.1,
    color=MUTED,
)

# 23
y = page(
    "Checklist demo và file kèm", "Kết thúc bằng bằng chứng thực nghiệm, không chỉ ảnh dashboard."
)
yl = bullets(
    [
        "Lưu commit/image SHA của Platform và commit/tag Agent.",
        "Một run SUCCESS: đúng repo/commit/branch/log, không tạo incident.",
        "Một run FAILED: đúng stage, có incident, dừng stage phía sau.",
        "Evidence có citation/checksum; runbook đúng project/provider/failed_stage.",
        "RCA thật: lưu model, HTTP status, duration, report và kiểm tra nội dung/citation.",
        "Recovery: lưu policy, người duyệt, workflow URL, callback và trạng thái cuối.",
        "Lưu lỗi 409/422/503 nếu gặp; không giả báo cáo thành công.",
    ],
    M,
    y,
    col,
    size=9.8,
)
para(
    "Khi lập tài liệu: script qua HTTP/session/graph trong sandbox đạt 2 evidence và RCA "
    "VALIDATED bằng client giả; request model thật = 0. Khả năng suy luận của Ollama vẫn "
    "cần kiểm tra khi đường mạng/model sẵn sàng.",
    M,
    yl,
    col,
    size=9.1,
    color=MUTED,
)
yr = heading("File có thể copy và chạy", xr, y, col)
yr = (
    para(
        "Trong <b>docs/huong-dan-dataops/examples/</b>: dataops.yaml, dataops-workflow.yml, "
        "dataops-failure.yaml và manual-rca.ps1.",
        xr,
        yr,
        col,
        size=9.7,
    )
    - 12
)
yr = code(
    """$rcaParameters = @{
  BaseUrl = "https://<domain-platform>"
  Step = "Analyze"
  IncidentId = "<incident-UUID>"
}
& ./manual-rca.ps1 @rcaParameters""",
    xr,
    yr,
    col,
    size=8.6,
)
yr = (
    para(
        "Step: List, Inspect, Evidence, Runbook, Analyze, Report, Audit. Script hỏi credential "
        "nếu chưa truyền; mỗi lần làm một thao tác, không tự dispatch recovery.",
        xr,
        yr,
        col,
        size=9.2,
    )
    - 12
)
yr = heading("Nguồn đối chiếu", xr, yr, col)
para(
    '<link href="https://github.com/AndyAnh174/dataops-control-plane/tree/'
    + PLANE_SHA
    + '">Control Plane: main 1e16746</link><br/>'
    '<link href="https://github.com/AndyAnh174/dataops-agent/tree/'
    + AGENT_SHA
    + '">Agent: v0 tại c1570c5</link><br/>'
    '<link href="https://github.com/AndyAnh174/dataops-demo-app/actions/runs/34997172237">'
    "GitHub run lịch sử #19 (Failure)</link><br/>"
    "Source: config.py, provider_factory.py, routes/incidents.py, dependencies.py, recovery_policy.py.",
    xr,
    yr,
    col,
    size=9.2,
    color=MUTED,
)

if page_number != 23:
    raise ValueError(f"Expected 23 pages, got {page_number}")
c.save()
(HERE / "manifest.json").write_text(
    json.dumps(
        {
            "date": "2026-11-06",
            "control_plane_sha": PLANE_SHA,
            "agent_sha": AGENT_SHA,
            "pdf": str(OUTPUT),
            "pages": page_number,
            "used_screenshots": used_images,
            "real_model_calls_during_authoring": 0,
            "ai_preflight": {"public_ollama": "timeout_10s", "lan_ollama": "timeout_8s"},
            "lab_verification": "HTTP session, evidence, runbook and analyze passed with fake LLM/embedding",
        },
        ensure_ascii=False,
        indent=2,
    ),
    encoding="utf-8",
)
print(
    json.dumps(
        {"pdf": str(OUTPUT), "pages": page_number, "screenshots": len(used_images)},
        ensure_ascii=False,
    )
)
