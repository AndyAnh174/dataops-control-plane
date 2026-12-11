# 17. Cài đặt từ image và gắn vào một dự án khác

Platform là một dịch vụ chạy từ image. Dự án muốn dùng (ví dụ web bán thuốc) **không sửa code
Platform**. Dự án chỉ cần bốn thứ:

1. một project và một agent token tạo trong console;
2. một file cấu hình kiểm thử dữ liệu (JSON) mô tả các cột của batch;
3. vài dòng trong pipeline CI gọi `dataops-cli`;
4. (tuỳ chọn) một model bất thường riêng và một job phục hồi.

```
 CI của dự án (Jenkins / GitLab / GitHub Actions)          DataOps Platform (image)
 ┌──────────────────────────────────────────┐   HTTPS   ┌──────────────────────────────┐
 │ dataops-cli event RUNNING                │ ────────► │ run, log, báo cáo chất lượng │
 │ dataops-cli profile batch.csv --config … │           │ model bất thường theo project│
 │ dataops-cli report dq.json --gate  ◄─────┼── exit 3 ─│ incident → RCA → policy      │
 │ dataops-cli event SUCCESS|FAILED         │           │ phục hồi: Jenkins / GitHub / │
 │ job phục hồi → dataops-cli verify        │ ◄──────── │ webhook có ký HMAC           │
 └──────────────────────────────────────────┘           └──────────────────────────────┘
```

## 17.1 Cài Platform

Cần Docker có compose v2 và khoảng 3 GB RAM (Elasticsearch dùng 1,25 GB). Chỉ cần hai file từ
repo, không cần mã nguồn:

```bash
mkdir dataops && cd dataops
curl -fsSLO https://raw.githubusercontent.com/AndyAnh174/dataops-control-plane/main/compose.release.yaml
curl -fsSL https://raw.githubusercontent.com/AndyAnh174/dataops-control-plane/main/.env.release.example -o .env
# sửa DATAOPS_POSTGRES_PASSWORD trong .env, rồi:
docker compose -f compose.release.yaml up -d
```

Mặc định chạy **offline**: RCA bằng bộ luật (`DATAOPS_LLM_PROVIDER=rules`), không dùng
embedding (`DATAOPS_EMBEDDING_PROVIDER=none`). Không cần LLM hay dịch vụ AI nào. Muốn dùng LLM thì
đổi biến trong `.env` (xem `docs/14-ai-providers.md`) hoặc bật Ollama đi kèm:
`docker compose -f compose.release.yaml --profile ollama up -d`.

Ghim phiên bản cho cài đặt lặp lại được: `DATAOPS_IMAGE=ghcr.io/andyanh174/dataops-control-plane:0.2.0`.

**Lần đầu mở console** (`http://localhost:8000`):

1. Tạo tài khoản owner (chỉ lần đầu, khi hệ thống chưa có ai).
2. **Add project**: chọn provider là CI của dự án (GitHub Actions, Jenkins hoặc GitLab CI) và
   repository dạng `owner/repo`, ví dụ Jenkins + `andyanh174/banthuoc-seo`. Trang **Agent setup**
   của project hiện sẵn đoạn Jenkinsfile hoặc `.gitlab-ci.yml` có đúng URL và repository.
3. Trong project, bấm **Create Agent token**. Token chỉ hiện **một lần**: lưu ngay vào credential
   store của CI (Jenkins Credentials, GitLab CI/CD variable dạng masked, GitHub secret).

Jenkins ở máy khác cần gọi tới được Platform: đặt `DATAOPS_BIND_ADDRESS=0.0.0.0` sau tường lửa,
hoặc đặt Platform sau reverse proxy HTTPS (khi đó `DATAOPS_PUBLIC_URL=https://…` và
`DATAOPS_WEB_SESSION_COOKIE_SECURE=true`).

## 17.2 `dataops-cli`: nối CI vào Platform

Một file Python duy nhất, chỉ dùng thư viện chuẩn, chạy trên Python 3.9 trở lên. Platform phát
đúng bản nó được build cùng:

```bash
curl -fsSL "$DATAOPS_URL/agent/dataops-cli.py" -o ops/dataops/dataops-cli.py
```

Nên **commit file này vào repo dự án** để build không phụ thuộc mạng; tải lại khi nâng cấp
Platform.

| Lệnh | Việc làm | Mã thoát |
|---|---|---|
| `event RUNNING\|SUCCESS\|FAILED\|CANCELED [--stage S]` | báo trạng thái build | luôn 0 |
| `logs FILE --stage S` | gắn 500 dòng log cuối vào run | luôn 0 |
| `profile CSV --config JSON --out dq.json` | kiểm thử tĩnh + profile số của batch | 1 nếu có kiểm thử FAIL |
| `report dq.json [--gate]` | gửi báo cáo, nhận phán quyết của model | 3 nếu batch bất thường **hoặc** không chấm được |
| `verify --status PASSED\|FAILED` | job phục hồi báo kết quả kiểm tra lại | 1 nếu không gửi được |

Platform sập hay mạng lỗi thì `event` và `logs` chỉ cảnh báo, **không làm hỏng build**. Riêng
`report --gate` thì giữ batch lại (mã 3), vì không ai xác nhận được batch là bình thường.

Biến môi trường:

| Biến | Ý nghĩa |
|---|---|
| `DATAOPS_URL` | địa chỉ Platform |
| `DATAOPS_TOKEN` | agent token của project (secret) |
| `DATAOPS_PROVIDER` | giống provider đã đăng ký: `jenkins`, `gitlab`, `github`… |
| `DATAOPS_PROJECT_REF` | repository đã đăng ký, ví dụ `andyanh174/banthuoc-seo` |

Định danh run (số build, commit, nhánh) được đọc tự động từ Jenkins (`JOB_NAME`,
`BUILD_NUMBER`, `GIT_COMMIT`, `BRANCH_NAME`), GitLab (`CI_*`) hoặc GitHub Actions (`GITHUB_*`).
Có thể ghi đè bằng `DATAOPS_RUN_ID`, `DATAOPS_COMMIT`, `DATAOPS_BRANCH`.

### Jenkins (declarative)

```groovy
pipeline {
  agent any
  environment {
    DATAOPS_URL = 'http://dataops.internal:8000'
    DATAOPS_PROVIDER = 'jenkins'
    DATAOPS_PROJECT_REF = 'andyanh174/banthuoc-seo'
    DATAOPS_TOKEN = credentials('dataops-token')      // Secret text
  }
  stages {
    stage('Start') { steps { sh 'python3 ops/dataops/dataops-cli.py event RUNNING' } }
    stage('Data tests') {
      steps {
        sh '''
          python3 ops/dataops/dataops-cli.py profile "$BATCH_CSV" \
            --config ops/dataops/catalog.json --out dq.json
          python3 ops/dataops/dataops-cli.py report dq.json --gate
        '''
      }
    }
    stage('Import') { steps { sh './import-batch.sh "$BATCH_CSV"' } }
  }
  post {
    success { sh 'python3 ops/dataops/dataops-cli.py event SUCCESS' }
    failure {
      sh 'python3 ops/dataops/dataops-cli.py logs build.log --stage data-tests || true'
      sh 'python3 ops/dataops/dataops-cli.py event FAILED --stage data-tests'
    }
  }
}
```

### GitLab CI

```yaml
data-tests:
  image: python:3.12-slim
  variables:
    DATAOPS_PROVIDER: gitlab
    DATAOPS_PROJECT_REF: $CI_PROJECT_PATH
    # DATAOPS_URL, DATAOPS_TOKEN: CI/CD variables (token masked + protected)
  script:
    - python3 ops/dataops/dataops-cli.py event RUNNING
    - python3 ops/dataops/dataops-cli.py profile data/batch.csv --config ops/dataops/batch.json --out dq.json
    - python3 ops/dataops/dataops-cli.py report dq.json --gate
  after_script:
    - STATUS=$([ "$CI_JOB_STATUS" = success ] && echo SUCCESS || echo FAILED)
    - python3 ops/dataops/dataops-cli.py event "$STATUS" --stage data-tests
```

### GitHub Actions

Không có sẵn runner? `compose.runner.yaml` chạy một self-hosted runner trong container cạnh Platform
(job dùng Docker riêng qua docker:dind, gọi Platform ở `http://platform:8000`); xem
`deploy/github-runner/README.md`.

```yaml
- name: Data tests
  env:
    DATAOPS_URL: ${{ vars.DATAOPS_URL }}
    DATAOPS_TOKEN: ${{ secrets.DATAOPS_TOKEN }}
    DATAOPS_PROVIDER: github
    DATAOPS_PROJECT_REF: ${{ github.repository }}
  run: |
    python3 ops/dataops/dataops-cli.py event RUNNING
    python3 ops/dataops/dataops-cli.py profile data/batch.csv --config ops/dataops/batch.json --out dq.json
    python3 ops/dataops/dataops-cli.py report dq.json --gate
- name: Report result
  if: always()
  env: { DATAOPS_URL: "${{ vars.DATAOPS_URL }}", DATAOPS_TOKEN: "${{ secrets.DATAOPS_TOKEN }}",
         DATAOPS_PROVIDER: github, DATAOPS_PROJECT_REF: "${{ github.repository }}" }
  run: python3 ops/dataops/dataops-cli.py event ${{ job.status == 'success' && 'SUCCESS' || 'FAILED' }}
```

## 17.3 File cấu hình kiểm thử dữ liệu

Mỗi loại batch (CSV) có một file JSON. Ví dụ đầy đủ cho catalogue của web bán thuốc:
`examples/banthuoc-catalog.json`.

```json
{
  "contract": {"name": "shop-catalog", "version": "1"},
  "encoding": "utf-8-sig",
  "required_columns": ["sku", "name", "price", "category"],
  "fields": {
    "sku":      {"column": "sku", "null_rate": true, "key": true},
    "price":    {"column": "price", "null_rate": true, "zero_rate": true,
                 "numeric": "log10", "stats": ["mean", "std", "p05", "p95"]},
    "stock":    {"columns": ["stock_hn", "stock_hcm"], "zero_rate": true, "numeric": "log1p"},
    "status":   {"column": "status", "value_rates": {"inactive": ["discontinued"]}},
    "category": {"column": "category", "allowed": ["drug", "supplement", "device"]}
  },
  "rules": {
    "min_rows": 100,
    "max_null_rate": {"sku": 0, "price": 0.10},
    "max_duplicate_rate": {"sku": 0.05},
    "max_zero_rate": {"price": 0.05}
  }
}
```

| Khoá trong `fields.<tên>` | Sinh ra đặc trưng | Dùng cho |
|---|---|---|
| `"null_rate": true` | `null_rate.<tên>` | tỉ lệ ô trống |
| `"key": true` | `duplicate_rate.<tên>` | khoá trùng |
| `"zero_rate": true` | `zero_rate.<tên>` | giá trị ≤ 0 |
| `"numeric": "log10" \| "log1p" \| "raw"` + `"stats"` | `<biến đổi>_<tên>.mean/std/p05/p95` | phân phối số; `log10` cho giá (bắt lỗi nhập sai đơn vị), `log1p` cho số lượng có thể bằng 0 |
| `"columns": [...]` | (cộng các cột dương) | tồn kho nhiều kho |
| `"value_rates": {"x": [...]}` | `rate.x` | tỉ lệ một trạng thái |
| `"allowed": [...]` | `unknown_rate.<tên>`, `entropy.<tên>` | danh mục lạ, phân bố danh mục bị lệch |

`rules` là các kiểm thử tĩnh: thiếu cột, ít dòng, vượt ngưỡng null/trùng/0. Vi phạm thì
`profile` thoát mã 1. Các lỗi "lặng" (vẫn qua hết luật nhưng sai, ví dụ giá nhập theo nghìn đồng)
do model bất thường bắt (mục 17.4).

## 17.4 Model bất thường riêng cho dự án

Chưa có model thì Platform chỉ dùng kiểm thử tĩnh và `report --gate` luôn cho qua. Có model thì
mọi báo cáo của project được chấm điểm. Batch bất thường mở incident `anomaly:` và gate trả mã 3.

Platform tìm model trong thư mục `models/` (gắn vào `/models`):

```
models/
  jenkins__andyanh174__banthuoc-seo/   model.joblib + model-card.json  (provider__owner__repo, chữ thường)
  default/                             model cho các project còn lại (tuỳ chọn)
```

**Train từ lịch sử mà Platform đã lưu.** Mỗi lần CI gửi `report`, Platform giữ lại profile. Khi đã
có từ 30 batch bình thường trở lên (run thành công, không có incident), chạy:

```bash
docker compose -f compose.release.yaml run --rm --user root -v ./models:/out platform \
  python -m dataops_control_plane.anomaly_cli train \
  --provider jenkins --project-ref andyanh174/banthuoc-seo --out /out
docker compose -f compose.release.yaml restart platform
```

Từ 60 batch trở lên, ¼ batch mới nhất được giữ lại để hiệu chỉnh ngưỡng (ngân sách báo động giả
mặc định 2 %, đổi bằng `--fpr-budget`). Muốn train trên Colab thì xuất dữ liệu bằng lệnh
`anomaly_cli export` rồi dùng `benchmark/anomaly/colab_train_anomaly.ipynb`.

File `model.joblib` là pickle, nạp nó là chạy code. Chỉ đặt vào `models/` model do chính bạn train.
Platform kiểm tra checksum trong `model-card.json` trước khi nạp.

## 17.5 Phục hồi

Incident đi qua RCA và policy 3 mức (`docs/16-automation-ml-jenkins.md`). Mặc định
`DATAOPS_AUTOMATIC_RECOVERY_ENABLED=false`: mọi hành động chờ người duyệt trong console. Khi được
duyệt (hoặc tự động), Platform gọi executor theo provider của run:

| Provider | Executor | Cấu hình |
|---|---|---|
| `jenkins` | build job `dataops-recovery` với tham số | `DATAOPS_JENKINS_URL/USER/API_TOKEN` |
| `github` | `workflow_dispatch` của `dataops-recovery.yml` | `DATAOPS_GITHUB_RECOVERY_TOKEN` |
| còn lại (GitLab, script…) | `POST` JSON có ký HMAC tới webhook | `DATAOPS_RECOVERY_WEBHOOK_URL/SECRET` |

Tham số gửi cho job phục hồi: `RECOVERY_ACTION` (`RETRY`, `QUARANTINE`, `ROLLBACK_IMAGE`),
`INCIDENT_ID`, `ATTEMPT_ID`, `IDEMPOTENCY_KEY`, `EXTERNAL_REFERENCE`, `PROJECT_REF`, `BRANCH`,
`SOURCE_RUN`, `FAILED_STAGE`, `PARAMETERS_JSON`. Webhook gửi các trường tương ứng ở dạng chữ
thường trong thân JSON, kèm header:

```
X-DataOps-Timestamp: <unix giây>
X-DataOps-Signature: sha256=<hex HMAC-SHA256(secret, "<timestamp>.<body>")>
```

Bên nhận phải kiểm tra chữ ký và từ chối timestamp cũ (ví dụ quá 5 phút). Job phục hồi làm xong
thì chạy lại kiểm thử, rồi báo kết quả với cùng các biến trên trong môi trường:

```bash
python3 ops/dataops/dataops-cli.py verify --status PASSED   # hoặc FAILED
```

`PASSED` đưa incident về `RESOLVED`. `FAILED` đưa incident về `ACTION_REQUIRED` để người xử lý.
Ví dụ job Jenkins hoàn chỉnh (retry, cách ly batch, quay về bản blue/green trước) nằm trong nhánh
`feat/dataops-integration` của repo web bán thuốc, file `ops/dataops/Jenkinsfile.dataops-recovery`.

## 17.6 Kiểm tra nhanh sau khi cài

```bash
curl -fsS http://localhost:8000/health
curl -fsS http://localhost:8000/agent/dataops-cli.py | python3 - --version
```

Sau lần `report` đầu tiên, dòng `dataops: anomaly verdict null` nghĩa là project chưa có model.
Nếu có thư mục model mà không nạp được, log của Platform có cảnh báo `Anomaly models not loaded`
hoặc `Skipping anomaly model`.
