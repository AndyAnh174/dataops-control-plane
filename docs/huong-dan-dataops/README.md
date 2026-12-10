# Hướng dẫn DataOps Agent và Control Plane

PDF: ../../output/pdf/huong-dan-dataops-agent-control-plane.pdf

Ngày đối chiếu: 06/11/2026, múi giờ Asia/Saigon.

- Control Plane: main 1e1674614c878fc1f6e4e19ca6d1192dac663ddd.
- Agent v0: c1570c5c1d6d3f9e754541c41885dd6ef127f83c.
- Tài liệu 23 trang, 10 hình từ Chrome, ví dụ YAML và PowerShell.
- Ảnh Platform dùng dữ liệu mẫu; RCA trong ảnh dùng client giả có nhãn DEMO ONLY.
- Kiểm tra đường gọi API/session/evidence/runbook/analyze trên sandbox thành công.
- Không có request model thật khi tạo tài liệu; kiểm tra GET /api/tags ở public/LAN
  lần lượt timeout 10 và 8 giây. Chưa xác nhận khả năng phục vụ RCA của Ollama thật.
- Không tạo/sửa GitHub Secret hoặc dispatch pipeline/recovery thật khi chụp ảnh.

## File mẫu

- examples/dataops.yaml: smoke test thành công.
- examples/dataops-failure.yaml: ca lỗi có kiểm soát, chỉ dùng repo/nhánh demo.
- examples/dataops-workflow.yml: lưu thành .github/workflows/dataops.yml.
- examples/manual-rca.ps1: mỗi lần chạy thực hiện một thao tác được chọn bằng Step.

manual-rca.ps1 dùng session OWNER/OPERATOR, không dùng project integration token.
Các Step: List, Inspect, Evidence, Runbook, Analyze, Report, Audit.
Script không tự execute recovery hoặc tự retry model.

## Dựng lại PDF

Cài reportlab, pillow và pypdf trong môi trường Python dành cho tài liệu.
build_manual.py dùng font Arial/Consolas trong C:/Windows/Fonts.

    python docs/huong-dan-dataops/build_manual.py

Ảnh nguồn ở assets/; manifest.json ghi phiên bản và phạm vi kiểm chứng.
