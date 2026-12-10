# Phát hiện bất thường trong kiểm thử dữ liệu

Phần ML của đề tài. Kiểm thử dữ liệu bằng luật cố định (null ≤ 10 %, SKU trùng ≤ 5 %…)
bắt được lỗi rõ ràng nhưng bỏ sót batch **qua hết luật mà vẫn sai**. Mô hình học hình dạng
của các batch import bình thường và chấm điểm mỗi batch mới.

| File | Vai trò |
|---|---|
| `catalog_profile.py` | Hợp đồng đặc trưng: profile số của một batch CSV (cột của `import_csv` banthuocsi) và bộ luật cố định |
| `simulate.py` | Sinh batch mô phỏng có seed: bình thường, 6 lỗi âm thầm, 2 lỗi rõ ràng |
| `evaluate.py` | Train, hiệu chỉnh ngưỡng trên tập validation riêng, so sánh 6 phương pháp, xuất model |
| `colab_train_anomaly.ipynb` | Chạy toàn bộ trên Google Colab, tuỳ chọn train lại trên lịch sử thật |
| `../../scripts/export_dq_profiles.py` | Xuất profile các batch bình thường từ DB Platform để train lại |

## Mô hình

`AnomalyDetector` (`src/dataops_control_plane/services/anomaly_detection.py`) kết hợp:

- **Robust z** theo từng đặc trưng (median và IQR/1,349, có sàn để đặc trưng luôn bằng 0 vẫn phản ứng): bắt lệch đơn biến, đồng thời là phần giải thích hiển thị cho người vận hành và cho agent RCA.
- **Isolation Forest** (học không giám sát trên batch bình thường): lưới an toàn cho batch bất thường theo tổ hợp đặc trưng.

Ngân sách FPR (mặc định 2 %) chia đều cho hai nhánh và hiệu chỉnh trên batch bình thường giữ riêng.

## Kết quả (dữ liệu mô phỏng, seed 1/2/3)

Train 400 batch bình thường, hiệu chỉnh 300, test 480 (200 bình thường, 6 × 40 lỗi âm thầm, 2 × 20 lỗi rõ ràng).

| Phương pháp | Precision | Recall | F1 | FPR | Recall lỗi âm thầm |
|---|---:|---:|---:|---:|---:|
| Luật cố định | 1,000 | 0,143 | 0,250 | 0,000 | 0,000 |
| z-score cổ điển (\|z\|>3) | 0,975 | 0,846 | 0,906 | 0,030 | 0,821 |
| Isolation Forest | 0,974 | 0,543 | 0,697 | 0,020 | 0,525 |
| Robust z | 0,989 | 0,986 | 0,988 | 0,015 | 0,983 |
| **Kết hợp (triển khai)** | 0,982 | 0,989 | 0,986 | 0,025 | 0,988 |

Bảng đầy đủ: [report/summary.md](report/summary.md); số liệu: [report/anomaly-eval.json](report/anomaly-eval.json); hình: `report/figures/`.

![Recall theo từng loại lỗi](report/figures/recall_per_fault.png)

## Tái lập trên Google Colab (10/12/2026)

Notebook `colab_train_anomaly.ipynb` đã chạy trên Colab (Python 3.13.18, numpy 2.4.6,
scikit-learn 1.9.1) từ nhánh `feat/automation-redesign`:

- Toàn bộ bảng metric **trùng khớp** với lần chạy ở máy (Python 3.11.15).
- Ngưỡng giống nhau đến mọi chữ số: Isolation Forest −0,5381770804218631, robust z 3,1481103709248157.
- Checksum trong model card khớp với file model trên Colab.

Kết luận: thí nghiệm tái lập được trên môi trường khác. Khi triển khai, dùng model train bằng
Python 3.11.15, trùng với image Platform (`python:3.11.15-slim`), vì file joblib là pickle và
nên nạp đúng phiên bản đã tạo ra nó.

## Nhận xét trung thực

- Isolation Forest đứng riêng **yếu hơn** robust z trên tập này: mỗi lỗi mô phỏng chỉ làm lệch mạnh một đặc trưng, và IF phải chọn ngẫu nhiên đặc trưng để chia nên tín hiệu bị loãng giữa 15 chiều. IF cũng không phụ thuộc vào cách scale, nên chuẩn hoá không cải thiện được nó.
- IF được giữ trong mô hình kết hợp như lưới an toàn cho lỗi đa biến mà bộ mô phỏng **không có**; trên tập này nó chỉ thêm khoảng 1 điểm recall và khoảng 1 % FPR. Kết luận này cần kiểm chứng lại trên lịch sử thật.
- Dữ liệu là mô phỏng và lỗi do chính tác giả thiết kế, nên kết quả cho thấy cơ chế hoạt động, không phải hiệu năng thực tế. Khi có đủ lịch sử import thật, train lại bằng notebook (mục 3) và báo cáo song song.
