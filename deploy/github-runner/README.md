# GitHub Actions runner trong container

`compose.runner.yaml` chạy một self-hosted runner của GitHub Actions cạnh Platform, tất cả trong
Docker. Không cần cài runner, Python hay uv lên máy: workflow của repo chạy thật trên GitHub Actions
nhưng job thực thi trong container `github-runner`, gửi telemetry tới Platform qua mạng compose.

```
GitHub (push / Run workflow) ──► github-runner ──► platform:8000   (event, log, báo cáo, verify)
                                      │
                                      └──► runner-docker (docker:dind): build image, chạy app
                                               └──► http://localhost:8088 trên máy
```

## Cài đặt

1. Tải `compose.release.yaml`, `compose.runner.yaml` và `.env.release.example` (đổi tên thành `.env`),
   điền `DATAOPS_POSTGRES_PASSWORD` như hướng dẫn cài Platform.
2. Trên GitHub, mở repo → **Settings → Actions → Runners → New self-hosted runner**, copy token
   trong lệnh `./config.sh ... --token <TOKEN>`. Token hết hạn sau 1 giờ và chỉ cần cho lần đầu.
3. Thêm vào `.env`:

   ```
   DATAOPS_RUNNER_GITHUB_URL=https://github.com/<owner>/<repo>
   DATAOPS_RUNNER_TOKEN=<token ở bước 2>
   DATAOPS_RUNNER_LABELS=<nhãn mà runs-on của workflow yêu cầu>
   ```

4. Khởi động (lần đầu build image runner, mất vài phút):

   ```
   docker compose -f compose.release.yaml -f compose.runner.yaml up -d --build
   docker compose -f compose.release.yaml -f compose.runner.yaml logs -f github-runner
   ```

   Thấy `Listening for Jobs` là runner đã online; trên GitHub runner hiện trạng thái **Idle**.
   Sau đó có thể xoá `DATAOPS_RUNNER_TOKEN` khỏi `.env`: thông tin đăng ký được giữ trong volume
   `runner_state`.

5. Trong repo: **Settings → Secrets and variables → Actions**
   - Secret `DATAOPS_TOKEN`: Agent token của project trên console.
   - Variable `DATAOPS_URL` = `http://platform:8000` (tên service Platform trong mạng compose).

6. Để Platform tự chạy workflow phục hồi trên runner này, đặt `DATAOPS_GITHUB_RECOVERY_TOKEN` trong
   `.env` (fine-grained token, quyền **Actions: Read and write** trên repo) và
   `DATAOPS_AUTOMATIC_RECOVERY_ENABLED=true`, rồi chạy lại lệnh ở bước 4.

## Những điều cần biết

- Job dùng Docker của service `runner-docker` (docker:dind), không đụng Docker của máy. Image build
  ra và container job khởi động nằm trong đó; cổng 80 của nó mở ra máy ở
  `http://localhost:${DATAOPS_RUNNER_APP_PORT:-8088}` (chỉ trên 127.0.0.1).
- File mà job muốn bind-mount vào container phải nằm trong `$DATAOPS_CI_DIR` (`/opt/dataops-ci`):
  thư mục này được chia sẻ với `runner-docker` cùng đường dẫn. Workspace `_work` cũng vậy.
- Runner chỉ nằm chung mạng với `platform` (mạng `platform_api`) và Docker riêng của nó; job không
  kết nối được tới Postgres hay Elasticsearch của Platform.
- `runner-docker` chạy privileged và job làm được mọi thứ trong đó. Chỉ đăng ký runner cho repo mà
  bạn tin workflow của nó; đừng để workflow chạy theo pull request từ fork lạ.
- Đổi repo: xoá runner trên GitHub, `docker volume rm dataops_runner_state`, đặt URL và token mới.
- Gỡ: `docker compose -f compose.release.yaml -f compose.runner.yaml down`, rồi xoá runner trong
  Settings → Actions → Runners (runner không tự huỷ đăng ký khi container dừng).
- Build từ bản checkout thay vì từ GitHub: `DATAOPS_RUNNER_BUILD_CONTEXT=./deploy/github-runner`.
