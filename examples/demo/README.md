# Demo local: 3 kịch bản lỗi của web bán thuốc

Chạy Platform từ image bằng `compose.release.yaml`, giả lập 4 build Jenkins của job import
catalogue và một job phục hồi nhận webhook có ký. Không cần Jenkins thật, không cần LLM.

| Build | Tình huống | Kết quả mong đợi |
|---|---|---|
| #100 | batch sạch | gate cho qua (mã 0), run SUCCESS |
| #101 | API nhà cung cấp timeout | RCA `SOURCE_TIMEOUT` → `RETRY` tự động → verify PASSED → Resolved |
| #102 | 15–35 % giá nhập theo nghìn đồng (mọi luật vẫn qua) | model bắt, gate mã 3 → `QUARANTINE` tự động → Resolved |
| #103 | smoke test sau deploy trả 502 | RCA `IMAGE_CRASH` → `ROLLBACK_IMAGE` chờ duyệt → duyệt trên console → Resolved |

## Các bước

1. Build image từ mã nguồn (hoặc dùng image đã publish):

   ```bash
   docker build -t dataops-control-plane:local .
   ```

2. Tạo thư mục chạy, ví dụ `demo/`, chép `compose.release.yaml` vào, và chép model của catalogue
   vào đúng tên project:

   ```bash
   mkdir -p demo/models
   cp compose.release.yaml demo/
   cp -r examples/models/banthuoc-catalog demo/models/jenkins__andyanh174__banthuoc-seo
   ```

3. `demo/.env` (tự sinh hai chuỗi ngẫu nhiên):

   ```
   DATAOPS_POSTGRES_PASSWORD=<chuỗi ngẫu nhiên>
   DATAOPS_IMAGE=dataops-control-plane:local
   DATAOPS_AUTOMATIC_RECOVERY_ENABLED=true
   DATAOPS_AUTOMATION_START_DELAY_SECONDS=5
   DATAOPS_RECOVERY_WEBHOOK_URL=http://host.docker.internal:9099/
   DATAOPS_RECOVERY_WEBHOOK_SECRET=<chuỗi ngẫu nhiên, từ 16 ký tự>
   ```

4. `docker compose -f compose.release.yaml up -d` trong `demo/`. Mở `http://localhost:8000`,
   tạo owner, **Add project** (Jenkins, `AndyAnh174/BanThuoc-SEO`), rồi **Create Agent token**.

5. Chạy demo từ thư mục gốc repo:

   ```bash
   DATAOPS_URL=http://localhost:8000 DATAOPS_TOKEN=<agent token> \
   DATAOPS_PROJECT_REF=AndyAnh174/BanThuoc-SEO \
   DATAOPS_RECOVERY_WEBHOOK_SECRET=<giống .env> \
   uv run python examples/demo/run_demo.py
   ```

   Khi script báo đang chờ, mở trang **Incidents**, vào incident của build #103, bấm
   **Approve plan** rồi **Execute recovery**. Script tự kết thúc khi cả 3 lần phục hồi đã báo
   verify.

Máy ít RAM thì đặt `OPENBLAS_NUM_THREADS=1` trước khi chạy. Nếu `event RUNNING` bị timeout, gate
sẽ giữ batch lại (mã 3): đó là hành vi an toàn có chủ ý, không phải lỗi của demo.

Kết quả đã chạy ngày 10/12/2026: 3/3 incident Resolved, 2 tự động, thời gian xử lý trung vị
0,3 phút. Model bắt batch #202 với robust z lớn nhất 61,9 (ngưỡng 3,15).
