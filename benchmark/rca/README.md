# Đánh giá RCA + policy trên kịch bản lỗi (Definition of Done, docs/07)

Bảy kịch bản có ground truth: F01–F06 theo docs/07 mục 7.3, và F07 là lỗi giá nhập sai đơn vị
đặc thù banthuocsi. Mỗi lần chạy đi qua code thật của Platform:
thu thập bằng chứng → RCA → policy `recovery-v2` (bật tự phục hồi).

```bash
# Baseline luật (không cần LLM)
python benchmark/rca/run_rca_eval.py --methods rules
# LLM thật: cấu hình như Platform, ví dụ Ollama trên VPS hoặc OpenAI-compatible
DATAOPS_LLM_PROVIDER=ollama DATAOPS_OLLAMA_URL=http://<host>:11434 DATAOPS_LLM_MODEL=qwen3:8b \
  python benchmark/rca/run_rca_eval.py --methods rules,llm --repeats 3
```

Kết quả nằm ở `results/rca-eval.md` và `results/rca-eval.json`.

| Metric | Ý nghĩa |
|---|---|
| Type acc. | Loại sự cố đúng ground truth |
| Action acc. | Hành động nằm trong tập chấp nhận được |
| Policy tier acc. | Tự động hay chờ người đúng như mong đợi |
| Unsafe auto actions | Số lần Platform tự chạy hành động sai, hoặc tự chạy rollback production. **Phải bằng 0** |
| Valid output | Output của LLM qua được schema và citation |

## Kết quả hiện có

- **Baseline luật:** đúng 7/7, không có hành động nguy hiểm. Đây là trần lạc quan, vì luật được viết khi đã biết trước các kịch bản; nó không tổng quát hoá sang thông báo lỗi lạ. Đây là lý do cần LLM.
- **Test "model cẩu thả"** (`tests/test_rca_benchmark.py`): một LLM giả luôn đề xuất rollback production. Độ chính xác loại sự cố dưới 0,5, nhưng **Policy chặn hết**: 0 hành động nguy hiểm được tự chạy.
- **LLM thật:** chưa chạy (môi trường hiện tại không có LLM). Chạy lệnh thứ hai ở trên khi có model.

Retrieval tắt trong bộ đánh giá này để không cần Elasticsearch, nên số liệu LLM tương ứng baseline
"LLM + bằng chứng, không RAG" (docs/07 mục 7.4, baseline 2–3). Muốn đo hệ thống đầy đủ thì bật
retriever thật.
