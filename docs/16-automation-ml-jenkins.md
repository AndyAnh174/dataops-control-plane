# 16. Tự động hóa khép kín, kiểm thử dữ liệu bằng ML và tích hợp Jenkins (12/2026)

Tài liệu này mô tả đợt thiết kế lại cho khớp tên đề tài **"Xây dựng nền tảng DataOps tự động
hóa tích hợp AI Agent cho kiểm thử, CI/CD và tự phục hồi pipeline dữ liệu"**. Nó cũng xử lý
các lỗi P1 trong [đánh giá 06/11](15-mvp-production-readiness-2026-11-06.md).

## 16.1 Vòng khép kín

```text
Kiểm thử fail (run FAILED)  ─┐
Mô hình bất thường chặn batch ─┴► Incident ─► AutomationJob (DB) ─► worker
   ─► EVIDENCE: metadata, log, báo cáo chất lượng dữ liệu, điểm bất thường, commit
   ─► INDEX: tóm tắt incident vào kho tri thức (lỗi không chặn RCA)
   ─► ANALYZE: Agentic Hybrid RAG (LangGraph), output có citation
   ─► POLICY: 3 mức
   ─► EXECUTE: provider executor (GitHub Actions / Jenkins)
   ─► provider chạy lại kiểm thử ─► verification callback ─► RESOLVED / ACTION_REQUIRED
```

- **Hàng đợi bền** `automation_jobs`: công việc nằm trong PostgreSQL và được nhận bằng lease 10 phút. Restart thì làm tiếp, chạy nhiều bản thì không xử lý trùng một incident (`services/incident_automation.py`).
- **Lỗi có trạng thái kết thúc:**
  - LLM, embedding hoặc kho tri thức không truy cập được: thử lại với backoff 30 s, 60 s…, hết lượt thì chuyển `ANALYSIS_FAILED`.
  - Output LLM sai schema hoặc citation: chuyển `ANALYSIS_FAILED` ngay, không để incident kẹt ở `ANALYZING`.
  - Thiếu bằng chứng: chuyển `ACTION_REQUIRED`.
- **Trễ khởi động** (`DATAOPS_AUTOMATION_START_DELAY_SECONDS`, mặc định 20 s) để log và báo cáo về kịp trước khi thu bằng chứng.
- **Người vận hành** có nút *Run analysis / Run now / Re-run* trên trang incident. Khi không bật worker, nút này chạy ngay trong request.

## 16.2 Policy 3 mức (`recovery-v2`)

| Mức | Hành động | Điều kiện | Cách chạy |
|---|---|---|---|
| 1 | RETRY | `SOURCE_TIMEOUT`, RCA hợp lệ, tin cậy ≥ 0,8 | Tự động, tối đa `DATAOPS_AUTOMATIC_RETRY_LIMIT` (2) lần mỗi commit |
| 2 | QUARANTINE | `SCHEMA_DRIFT`, `MISSING_VALUES`, `DATA_QUALITY_VALIDITY`, `VOLUME_ANOMALY` | Tự động: chỉ chặn batch khỏi production, có thể trả lại |
| 3 | ROLLBACK_IMAGE, CREATE_PR | mọi trường hợp | Bắt người duyệt |
| — | Các trường hợp khác | RCA chưa hợp lệ, tin cậy thấp, thiếu thông tin, tham số rollback không giới hạn | DENIED |

`DATAOPS_AUTOMATIC_RECOVERY_ENABLED=false` (mặc định) đưa mọi hành động về mức 3.

Rollback chỉ chấp nhận hai dạng tham số:
- image bất biến (`:sha-<40 hex>`) kèm revision đầy đủ;
- `{"strategy": "rollout_undo", "deployments": ["frontend"|"backend"]}`.

## 16.3 Phân quyền và migration (các lỗi P1 của bản đánh giá 06/11)

- `pipeline_runs.project_id` lấy từ token của project khi nhận event. Quyền truy cập run, incident, evidence và recovery đi qua project sở hữu run, không còn so tên repo.
- Mỗi repo chỉ đăng ký được ở một workspace trên mỗi provider. Xoá project thì run cũ bị tách ra và bị ẩn, project tạo lại sau đó không thừa hưởng lịch sử; event gửi lại mã run cũ (kể cả đúng `event_id`) bị từ chối với 409.
- API tri thức: người dùng web phải nêu đúng cặp (`provider`, `project_ref`) của một project mình thuộc về. Truy vấn và tài liệu được gắn phạm vi theo project đã xác thực, không theo giá trị gửi lên. VIEWER chỉ được đọc, OWNER/OPERATOR được ghi. Token cấp instance giữ quyền với runbook dùng chung.
- `domain/migrations.py`: migration có version (bảng `schema_migrations`), idempotent. Bước `0001` thêm cột và gắn run cũ vào project khi chỉ có đúng một project khớp.

## 16.4 Kiểm thử dữ liệu bằng ML

Chi tiết và số liệu: [benchmark/anomaly/README.md](../benchmark/anomaly/README.md). Train trên
Google Colab bằng `benchmark/anomaly/colab_train_anomaly.ipynb`.

- **Đặc trưng:** profile số của batch, gồm 15 đặc trưng như số dòng, tỷ lệ null và trùng, phân phối log giá, tồn kho, entropy danh mục. Pipeline gửi profile trong báo cáo schema 1.1.
- **Mô hình kết hợp:** robust z theo đặc trưng (cũng là phần giải thích) và Isolation Forest. Ngưỡng hiệu chỉnh trên batch bình thường giữ riêng, ngân sách FPR 2 %.
- **Kết quả trên dữ liệu mô phỏng có seed:** mô hình kết hợp đạt recall 0,989 ở FPR 2,5 %. Luật cố định có recall 0 với lỗi âm thầm; z-score cổ điển đạt 0,821.
- **Nhận xét trung thực:** Isolation Forest đứng riêng chỉ đạt 0,525 vì lỗi mô phỏng là lệch đơn biến. Nó được giữ lại làm lưới an toàn cho lỗi đa biến và cần kiểm chứng trên dữ liệu thật.
- **Trong Platform:**
  - Mỗi báo cáo được chấm điểm; phản hồi trả về `anomaly` để pipeline chặn batch.
  - Batch bất thường mở incident `data_anomaly`.
  - Điểm số và các đặc trưng lệch nhiều nhất trở thành bằng chứng `ANOMALY_SCORE` cho RCA.
- **Nạp model an toàn:** file joblib là pickle, nên chỉ nạp từ đường dẫn do người vận hành cấu hình và phải khớp checksum ghi trong `model-card.json`.

## 16.5 Jenkins và banthuocsi.vn

- **Platform:**
  - Thêm `JenkinsRecoveryExecutor`: gọi `buildWithParameters` job `dataops-recovery` với tham số có giới hạn.
  - Thêm `RecoveryExecutorRegistry` để chọn executor theo provider của run.
  - Thêm hướng dẫn kết nối Jenkins trên Web UI.
  - Prompt RCA `rca-v2` mô tả định dạng tham số phục hồi theo từng provider; `rca-v3` thêm quy
    tắc chỉ ghi `missing_information` khi hành động đề xuất phụ thuộc vào thông tin đó (policy từ
    chối mọi kế hoạch còn thông tin thiếu).
- **Repo banthuocsi (`ops/dataops/`):**
  - `dataops_client.py`: báo cáo best effort, riêng cổng `--gate` và `verify` là strict.
  - `catalog_pipeline.py`: kiểm thử batch CSV.
  - Job `banthuoc-catalog-import`: giữ batch → kiểm thử luật → cổng mô hình → import → reindex.
  - Job `dataops-recovery`: tự kiểm tra lại tham số, sau đó gửi verification. Với Jenkins, `rollout_undo` nghĩa là quay về bản release trước bằng `server/ops/blue-green.py switch` (cơ chế blue/green có sẵn của banthuocsi).
  - `smoke_test.sh`: chỉ GET các trang công khai.
- **`Jenkinsfile` deploy:** chưa sửa. `ops/dataops/README.md` liệt kê các đoạn cần thêm (báo cáo DataOps, smoke test); áp khi có kế hoạch release, vì mọi thay đổi `Jenkinsfile` đều khiến build và deploy lại cả hai app.

## 16.6 Web UI

- **Trang incident:**
  - Tiến trình 5 bước, tự làm mới khi đang chạy.
  - Trạng thái job và nút chạy lại.
  - RCA có citation, thông tin bị thiếu, model, token, thời gian và đường đi của graph.
  - Điểm bất thường, danh sách bằng chứng mở rộng được.
  - Nút thao tác ẩn với VIEWER.
- **Trang run:** bảng kiểm thử dữ liệu, gồm cả dòng của mô hình bất thường.
- **Trang Incidents:** danh sách toàn workspace, cùng các chỉ số: đang mở, đã xử lý, xử lý không cần người, thời gian xử lý trung vị, số incident do mô hình phát hiện.
- **Token:** hiển thị lần dùng cuối và có nút thu hồi.

## 16.7 Kiểm chứng đã làm

- `pytest`: 176 passed, 2 skipped (2 test tích hợp Elasticsearch cần `DATAOPS_TEST_ELASTICSEARCH_URL`). `ruff check` và `ruff format --check` sạch.
- **Demo cục bộ** (RCA giả lập, model thật, client Jenkins thật):
  1. Batch giá sai đơn vị qua 6/6 luật.
  2. Cổng mô hình trả exit 3.
  3. Incident được mở và tự QUARANTINE.
  4. Callback verification PASSED đưa incident về `RESOLVED`.
- **Chưa kiểm chứng:**
  - Chạy trên Jenkins và K8s thật của banthuocsi.
  - RCA với LLM thật trên các kịch bản F01–F06.
  - Train lại mô hình trên lịch sử import thật.
  - Đo tải và readiness (mục P2 của bản đánh giá 06/11).

## 16.8 Cấu hình mới

```env
DATAOPS_AUTOMATION_WORKER_ENABLED=true
DATAOPS_AUTOMATION_START_DELAY_SECONDS=20
DATAOPS_AUTOMATION_MAX_ATTEMPTS=3
DATAOPS_AUTOMATIC_RECOVERY_ENABLED=true
DATAOPS_AUTOMATIC_RETRY_LIMIT=2
DATAOPS_ANOMALY_MODEL_PATH=/srv/dataops/anomaly-model
DATAOPS_JENKINS_URL=https://jenkins.example.com
DATAOPS_JENKINS_USER=dataops-recovery
DATAOPS_JENKINS_API_TOKEN=...
DATAOPS_JENKINS_RECOVERY_JOB=dataops-recovery
DATAOPS_RCA_PROMPT_VERSION=rca-v3
```
