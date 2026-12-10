# Đánh giá mức sẵn sàng MVP và production — 06/11/2026

## Kết luận

| Mức sử dụng | Đánh giá |
|---|---|
| Demo/onboarding GitHub, theo dõi run, log, report và incident | Có thể vận hành thử với một nhóm tin cậy, dữ liệu thử và quyền truy cập giới hạn |
| MVP đầy đủ: failure → evidence → RCA → policy → recovery → verification | Có các thành phần và test chức năng; chưa đủ bằng chứng nghiệm thu end-to-end trên release hiện tại theo Definition of Done |
| Production cho nhiều nhóm/workspace hoặc tự động phục hồi hệ thống thật | Chưa đạt; có lỗi phân quyền đã tái hiện và các khoảng trống vận hành cần xử lý |

Đây là đánh giá source, test và một số tín hiệu vận hành; không phải kết quả pentest
toàn diện hoặc kiểm thử tải production.

## Phiên bản và phạm vi kiểm tra

- GitHub `main` tại thời điểm kiểm tra: `ef29da627103b8dfd20e3c3d681b5751b7d07a3b`.
- Đã kiểm tra code tương ứng trong worktree `codex/decision-benchmark-20261106`
  (`ea98500`). Không có khác biệt với `origin/main` trong `src/`, `tests/`,
  `compose.yaml` và `Dockerfile`.
- Working tree người dùng ở `D:/HCMUTE/tieuluan` có HEAD `2333e24`, chậm hơn main
  10 commit và có thay đổi multi-provider chưa commit. Đã kiểm tra riêng, không reset,
  checkout đè, stash hoặc sửa các thay đổi đó.
- Không gọi LLM/embedding thật hoặc dispatch recovery lên hệ thống thật trong lần kiểm tra này.
- Probe phân quyền dùng SQLite trong bộ nhớ, log/knowledge giả và embedding giả; không đọc
  dữ liệu của workspace thật. Dữ liệu probe không được lưu vào database của Platform.

## Bằng chứng kiểm tra

| Kiểm tra | Kết quả |
|---|---|
| Test code tương ứng main | 121 passed, 2 skipped, 73,18 giây |
| Test working tree local | 141 passed, 2 skipped, 71,81 giây |
| Ruff check/format working tree local | Đạt; 109 file đã đúng định dạng |
| Elasticsearch integration local | Hai test được skip vì không cấu hình endpoint test; không dùng Elasticsearch của hnindex làm môi trường thử |
| CI đúng SHA main | quality, elasticsearch-integration, container, publish đều success; publish-dockerhub skipped |
| Public `/health` | HTTPS trả HTTP 200 với `{"status":"ok","service":"dataops-control-plane"}` |
| Inventory container qua SSH | Không thu được kết quả; kết nối thử đã được dừng. Chưa xác nhận image và trạng thái dependency đang chạy trên VPS |

CI: https://github.com/AndyAnh174/dataops-control-plane/actions/runs/42054714651

`/health` chỉ chứng minh API trả lời được. Nó không xác nhận database, Elasticsearch,
Ollama, model đã cấu hình hoặc luồng AI/recovery hoạt động.

## Phát hiện cần ưu tiên

### P1 — Knowledge API chưa áp dụng quyền workspace/project và role

`require_operator_principal` chấp nhận session của người dùng đã đăng nhập; việc kiểm tra
membership/role được để cho endpoint. Hai endpoint retrieval không thực hiện bước đó.
Client còn tự cung cấp `project_ref` trong request/filter.

Probe trên code tương ứng main, tài khoản VIEWER của workspace B:

- Tìm knowledge thuộc project của workspace A: HTTP 200, nhận 1 tài liệu giả của A.
- Ghi knowledge vào project A: HTTP 202.
- Không có membership trong A và không dùng instance token.

Tác động: đọc chéo knowledge và đưa nội dung không được phép vào nguồn RAG. Cần kiểm tra
quyền phía server cho cả đọc và ghi, giới hạn tập project được tìm, chặn VIEWER ghi và
bổ sung test nhiều workspace. Nên lưu scope bằng project/workspace ID ổn định thay vì
chỉ dựa vào tên repo do client truyền.

Nguồn: `src/dataops_control_plane/api/dependencies.py:234`,
`src/dataops_control_plane/api/routes/retrieval.py:30`,
`src/dataops_control_plane/api/routes/retrieval.py:56`.

### P1 — Run chưa gắn tenant bằng project ID

Project được phép trùng `(provider, project_ref)` giữa các workspace. PipelineRun lại
không có project/workspace ID. Hàm kiểm tra quyền tìm mọi Project cùng provider và repo,
rồi cho phép nếu người dùng thuộc một project khớp tên đó.

Probe trên dữ liệu giả:

- Người dùng B đọc run của A trước khi có project trùng tên: HTTP 404.
- Người dùng B có role OWNER trong workspace riêng, đăng ký cùng `example/private-a`
  thông qua service tạo project hiện có.
- Đọc lại chính run đó: HTTP 200, dù không được thêm vào workspace A.

Cần gắn PipelineRun với project ID từ integration token lúc ingestion, áp dụng tenant
scope xuyên suốt log/incident/evidence/recovery và có kế hoạch migrate run cũ. Chỉ tăng
kiểm tra tên repo ở một endpoint không giải quyết được mô hình sở hữu này.

Nguồn: `src/dataops_control_plane/domain/models.py`,
`src/dataops_control_plane/services/web_projects.py:75`,
`src/dataops_control_plane/services/web_projects.py:180`,
`src/dataops_control_plane/api/routes/web_ui.py:136`.

### P1 — Chưa đóng vòng nghiệm thu AI/recovery

Ingestion hiện tạo incident khi FAILED, không tự điều phối collect-evidence/analyze.
Các API và UI recovery tồn tại, nhưng phần lớn bằng chứng test recovery là executor giả.
Definition of Done còn yêu cầu ít nhất 5 scenario lặp lại được, demo retry/quarantine/
rollback và có bảng baseline/metrics.

Báo cáo vận hành tháng 09 ghi nhận cả Gemma và Qwen bị HTTP 422 ở RCA. Đây là bằng chứng
lịch sử, không phải phép thử model thật ngày 06/11. Chưa có bằng chứng mới trong lần
kiểm tra này xác nhận đã giải quyết được RCA đầy đủ và verification trên release hiện tại.
Benchmark Decision mới đo phân loại proxy và không thay thế nghiệm thu RCA/recovery.

Handler analyze vẫn trả 422 khi output/schema/citation không hợp lệ mà không ghi trạng
thái lỗi phân tích; incident đã ANALYZING có thể tiếp tục hiển thị trạng thái đó. Cần
trạng thái kết thúc rõ ràng, lỗi được lưu an toàn, giới hạn đồng thời/thời gian và cơ chế
khôi phục công việc dang dở sau restart. Sau đó chạy lại các scenario thực.

Nguồn: `src/dataops_control_plane/services/pipeline_events.py:76`,
`src/dataops_control_plane/api/routes/incidents.py:227`,
`src/dataops_control_plane/api/routes/incidents.py:257`,
`docs/07-mvp-roadmap-and-evaluation.md`,
`docs/13-deployment-evaluation-2026-09-15.md`.

### P1 trước production — Migration và phục hồi dữ liệu

Startup dùng `SQLModel.metadata.create_all`; chưa thấy migration có version trong repo.
Lệnh này tạo bảng thiếu, không cung cấp quy trình nâng cấp schema đang tồn tại. Có volume,
tài liệu backup và bản backup lịch sử, nhưng chưa có bằng chứng restore drill trên release
hiện tại hoặc mục tiêu RPO/RTO được kiểm chứng.

Cần migration/upgrade có kiểm thử và thử restore PostgreSQL cùng dữ liệu Elasticsearch
cần giữ trong môi trường tách biệt; pin image bất biến và ghi rõ cách rollback khi schema đổi.

Nguồn: `src/dataops_control_plane/main.py:82`, `docs/08-deployment-and-operations.md`.

### P2 — Readiness, khả năng chịu tải và quan sát

- `/health` trả hằng số, chưa có readiness kiểm tra dependency.
- Chưa thấy rate limit cho login/ingestion trong app hoặc cấu hình Nginx được lưu trong repo.
- Danh sách incident/project run tải `.all()` trước khi trả hoặc lọc; chưa có phân trang.
- Chưa có kết quả load/soak test, mục tiêu latency/throughput và alert được nghiệm thu.
- Demo Compose đang tắt Elasticsearch Security; loopback binding giảm exposure trực tiếp,
  nhưng cần quyết định và kiểm chứng cấu hình mạng/auth/TLS cho môi trường production.

Nguồn: `src/dataops_control_plane/main.py:124`,
`src/dataops_control_plane/api/routes/web_auth.py:79`,
`src/dataops_control_plane/api/routes/incidents.py:71`,
`src/dataops_control_plane/api/routes/web_ui.py:166`,
`deploy/demo-vps/compose.yaml:74`, `deploy/demo-vps/nginx.conf`.

## Thứ tự để nghiệm thu

1. Sửa hai lỗi phân quyền; test VIEWER/OPERATOR/OWNER với hai workspace, repo trùng tên,
   token bị revoke và project được xóa/tạo lại.
2. Chọn một phiên bản source chính thức, xử lý chênh lệch local/main, build image bất biến
   và triển khai staging tương ứng.
3. Hoàn thiện trạng thái lỗi và điều phối phân tích; chạy ít nhất 5 fault scenario theo DoD,
   lưu kết quả RCA/action/verification thật và baseline.
4. Bổ sung migration, thử backup/restore và rollback trong môi trường riêng.
5. Đo tải, thêm readiness/alert/rate limit và xác minh cấu hình truy cập production.

GitHub là provider MVP hiện có; provider thứ hai cần cho tuyên bố hỗ trợ đa nền tảng đã
được chứng minh. Kubernetes, Redis hoặc một hàng đợi cụ thể không tự động là điều kiện
bắt buộc: lựa chọn triển khai phải giải quyết được độ bền công việc, giới hạn tải và mục
tiêu vận hành đã xác định.


## Cập nhật 10/12/2026

Xem [16-automation-ml-jenkins.md](16-automation-ml-jenkins.md).

| Phát hiện | Trạng thái |
|---|---|
| P1 Knowledge API chưa áp dụng quyền | Đã sửa: bắt buộc `project_ref` thuộc project của người dùng, VIEWER chỉ đọc; có test nhiều workspace |
| P1 Run chưa gắn tenant bằng project ID | Đã sửa: `pipeline_runs.project_id` từ token, mỗi repo một workspace, xoá project thì tách run; có test repo trùng tên và xoá/tạo lại |
| P1 Chưa đóng vòng AI/recovery | Đã tự động hóa vòng điều phối và có trạng thái lỗi kết thúc. **Vẫn còn** nghiệm thu với LLM thật và 5–6 kịch bản theo DoD |
| P1 Migration | Đã thêm migration có version (`schema_migrations`). **Vẫn còn** diễn tập backup/restore |
| P2 Readiness, rate limit, phân trang, load test | Chưa làm (trang Incidents giới hạn 500 dòng) |
