# 14. Cấu hình nhiều provider AI

LLM cho RCA và embedding cho Hybrid RAG được chọn độc lập ở cấp instance qua environment.
Ví dụ: Gemini + Voyage, OpenAI + BGE-M3 trên Ollama, hoặc cả hai dùng API cloud.
GitHub Agent tiếp tục gửi event/log/report về Control Plane; không cần đặt cloud API key vào Agent.

## Provider được hỗ trợ

| Giá trị provider | Embedding | LLM RCA | API |
|---|---|---|---|
| `ollama` | Có | Có | `/api/embed`, `/api/chat` |
| `openai` | Có | Có | `/v1/embeddings`, `/v1/chat/completions` |
| `gemini` | Có | Có | `batchEmbedContents`, `generateContent` |
| `voyage` | Có | Không | `/v1/embeddings` |
| `anthropic` | Không | Có | `/v1/messages` |
| `openai_compatible` | Có nếu endpoint cung cấp embeddings | Có | OpenAI-compatible API |
| `deepseek` | Không | Có | `/chat/completions` (JSON mode) |

`openai_compatible` dùng được cho gateway hoặc dịch vụ local như vLLM/LM Studio khi endpoint
và model hỗ trợ operation tương ứng. Độ tương thích được kiểm tra theo contract HTTP, không
khẳng định mọi model/dịch vụ hỗ trợ JSON Schema hoặc mọi tham số OpenAI.
Gemini adapter dùng Gemini Developer API; chưa bao gồm xác thực IAM của Vertex AI.

## Biến môi trường

| Biến | Ý nghĩa |
|---|---|
| `DATAOPS_EMBEDDING_PROVIDER` | Mặc định `ollama` |
| `DATAOPS_EMBEDDING_URL` | Base URL gồm API prefix; để trống để dùng mặc định provider |
| `DATAOPS_EMBEDDING_MODEL` | Model ID; để trống để dùng mặc định provider |
| `DATAOPS_EMBEDDING_API_KEY` | Key riêng cho embedding; bắt buộc với cloud native |
| `DATAOPS_EMBEDDING_DIMENSIONS` | Kích thước vector phải đúng với response/mapping; mặc định 1024 |
| `DATAOPS_EMBEDDING_REQUEST_DIMENSIONS` | `true`: gửi dimension yêu cầu; `false`: cho model dimension cố định |
| `DATAOPS_EMBEDDING_TIMEOUT_SECONDS` | Mặc định 60 giây |
| `DATAOPS_LLM_PROVIDER` | Mặc định `ollama` |
| `DATAOPS_LLM_URL` | Base URL gồm API prefix; để trống để dùng mặc định provider |
| `DATAOPS_LLM_MODEL` | Model ID; để trống để dùng mặc định provider |
| `DATAOPS_LLM_API_KEY` | Key riêng cho LLM; bắt buộc với cloud native |
| `DATAOPS_LLM_MAX_OUTPUT_TOKENS` | Ngân sách output; mặc định 1200, có thể tăng theo model |
| `DATAOPS_LLM_TIMEOUT_SECONDS` | Mặc định 300 giây |
| `DATAOPS_LLM_RESPONSE_FORMAT` | OpenAI/compatible: `json_schema` hoặc `json_object` |
| `DATAOPS_LLM_TOKEN_LIMIT_PARAMETER` | OpenAI/compatible: `max_completion_tokens` hoặc `max_tokens` |
| `DATAOPS_LLM_CONTEXT_TOKENS` | `num_ctx` cho Ollama; không gửi sang cloud |
| `DATAOPS_OLLAMA_URL` | Base URL chung cho hai adapter Ollama khi URL riêng để trống |

API key dùng `SecretStr`, không nằm trong URL và không được đưa vào prompt hay response API.
OpenAI/Voyage dùng Bearer header, Gemini dùng `x-goog-api-key`, Anthropic dùng `x-api-key`.
Key có thể để trống cho Ollama và compatible endpoint không yêu cầu xác thực.
Native provider thiếu key, provider không hỗ trợ hoặc dimension không hợp lệ khiến startup fail
trước khi gửi request. Key cloud không phải GitHub recovery credential.

Default khi URL/model để trống:

| Provider | Base URL | Embedding model | LLM model |
|---|---|---|---|
| Ollama | `http://localhost:11434` hoặc `DATAOPS_OLLAMA_URL` | `bge-m3:567m` | `gemma4:e2b` |
| OpenAI | `https://api.openai.com/v1` | `text-embedding-3-small` | `gpt-4.1-mini` |
| Gemini | `https://generativelanguage.googleapis.com/v1beta` | `gemini-embedding-001` | `gemini-3.8-flash` |
| Voyage | `https://api.voyageai.com/v1` | `voyage-4-lite` | — |
| Anthropic | `https://api.anthropic.com/v1` | — | `claude-sonnet-4-5` |

Model có thể thay theo account và vòng đời provider. Cấu hình explicit model ID để pin lựa chọn.
Default Gemini dùng 3.8 Flash: [Google giới hạn Gemini 2.5 với account đã từng sử dụng](https://ai.google.dev/gemini-api/docs/deprecations),
nên không dùng 2.5 làm mặc định cho cài đặt mới. Account có quyền vẫn có thể cấu hình 2.5 explicit.
Compatible endpoint luôn cần URL và model explicit. Base URL không chứa username/password,
query API key hoặc fragment. Prefix như `/proxy/v1` được giữ khi nối đường dẫn API.

## Ví dụ: Gemini LLM + Voyage embedding

Thay các placeholder key bằng giá trị trong secret store hoặc environment riêng:

```env
DATAOPS_LLM_PROVIDER=gemini
DATAOPS_LLM_URL=https://generativelanguage.googleapis.com/v1beta
DATAOPS_LLM_MODEL=gemini-3.8-flash
DATAOPS_LLM_API_KEY=replace-with-gemini-key
DATAOPS_LLM_MAX_OUTPUT_TOKENS=4096

DATAOPS_EMBEDDING_PROVIDER=voyage
DATAOPS_EMBEDDING_URL=https://api.voyageai.com/v1
DATAOPS_EMBEDDING_MODEL=voyage-4-lite
DATAOPS_EMBEDDING_API_KEY=replace-with-voyage-key
DATAOPS_EMBEDDING_DIMENSIONS=1024
```

## Ví dụ: OpenAI LLM + OpenAI embedding

```env
DATAOPS_LLM_PROVIDER=openai
DATAOPS_LLM_URL=https://api.openai.com/v1
DATAOPS_LLM_MODEL=gpt-4.1-mini
DATAOPS_LLM_API_KEY=replace-with-openai-key
DATAOPS_LLM_MAX_OUTPUT_TOKENS=4096

DATAOPS_EMBEDDING_PROVIDER=openai
DATAOPS_EMBEDDING_URL=https://api.openai.com/v1
DATAOPS_EMBEDDING_MODEL=text-embedding-3-small
DATAOPS_EMBEDDING_API_KEY=replace-with-openai-key
DATAOPS_EMBEDDING_DIMENSIONS=1024
```

Dimension request của OpenAI dùng trường `dimensions`; model cũ không hỗ trợ trường này thì
đặt `DATAOPS_EMBEDDING_REQUEST_DIMENSIONS=false` và khai báo đúng dimension tự nhiên của model.
Tương tự, Voyage dùng `output_dimension`; chọn `false` cho model không hỗ trợ rút gọn vector.

## Ví dụ: GPT-6 Luna làm LLM và decision model

```dotenv
DATAOPS_LLM_PROVIDER=openai
DATAOPS_LLM_MODEL=gpt-6-luna
DATAOPS_LLM_API_KEY=<OpenAI key>
DATAOPS_LLM_REASONING_EFFORT=none
DATAOPS_DECISION_PROVIDER=openai
# DATAOPS_DECISION_MODEL mặc định gpt-6-luna, DATAOPS_DECISION_URL mặc định https://api.openai.com/v1
# DATAOPS_DECISION_API_KEY mặc định dùng lại DATAOPS_LLM_API_KEY khi LLM là openai
```

Decision model gọi `POST /v1/decisions` với một câu hỏi dạng choice trên các loại incident
(SCHEMA_DRIFT, MISSING_VALUES, …) và nhận xác suất cho từng loại. Agent RCA thêm bước `triage`
giữa `retrieve` và `generate`: xác suất được đưa cho LLM như một gợi ý (không phải evidence, không
được trích dẫn) và ghi vào graph trace (`triage:<loại>:<xác suất>`). Decision model lỗi hay trả lời
sai định dạng thì RCA vẫn chạy tiếp, chỉ không có gợi ý (`triage_unavailable`). Policy không đọc
gợi ý này: hành động vẫn do RCA đã kiểm tra schema và policy 3 mức quyết định.

`DATAOPS_LLM_REASONING_EFFORT` chỉ được gửi tới API kiểu OpenAI (`openai`, `openai_compatible`).

## Ví dụ: Anthropic LLM + Gemini embedding

```env
DATAOPS_LLM_PROVIDER=anthropic
DATAOPS_LLM_URL=https://api.anthropic.com/v1
DATAOPS_LLM_MODEL=claude-sonnet-4-5
DATAOPS_LLM_API_KEY=replace-with-anthropic-key
DATAOPS_LLM_MAX_OUTPUT_TOKENS=4096

DATAOPS_EMBEDDING_PROVIDER=gemini
DATAOPS_EMBEDDING_URL=https://generativelanguage.googleapis.com/v1beta
DATAOPS_EMBEDDING_MODEL=gemini-embedding-001
DATAOPS_EMBEDDING_API_KEY=replace-with-gemini-key
DATAOPS_EMBEDDING_DIMENSIONS=1024
```

Gemini Embeddings 1 gửi `RETRIEVAL_DOCUMENT` khi index và `RETRIEVAL_QUERY` khi search.
Với `gemini-embedding-2`, adapter dùng task prefix cho text; không gửi trường `taskType`
không được model này hỗ trợ. Mỗi text là một request con trong batch, không gộp nhiều text thành
một vector. Voyage cũng phân biệt `input_type=document/query`.

## Ví dụ: endpoint tương thích OpenAI

```env
DATAOPS_LLM_PROVIDER=openai_compatible
DATAOPS_LLM_URL=http://host.docker.internal:1234/v1
DATAOPS_LLM_MODEL=your-local-llm
DATAOPS_LLM_API_KEY=
DATAOPS_LLM_RESPONSE_FORMAT=json_object
DATAOPS_LLM_TOKEN_LIMIT_PARAMETER=max_tokens
DATAOPS_LLM_MAX_OUTPUT_TOKENS=4096

DATAOPS_EMBEDDING_PROVIDER=openai_compatible
DATAOPS_EMBEDDING_URL=http://host.docker.internal:1234/v1
DATAOPS_EMBEDDING_MODEL=your-local-embedding-model
DATAOPS_EMBEDDING_API_KEY=
DATAOPS_EMBEDDING_DIMENSIONS=1024
DATAOPS_EMBEDDING_REQUEST_DIMENSIONS=false
```

Nếu endpoint hỗ trợ strict JSON Schema, dùng `json_schema`. Với `json_object`, model vẫn nhận
schema trong prompt nhưng adapter chỉ yêu cầu JSON mode; Pydantic/citation/approval validation
phía Control Plane tiếp tục bắt buộc. Không tự fallback sang provider khác hoặc retry trả phí.
Các cloud adapter không áp đặt `temperature`, để không gửi tham số không tương thích reasoning model.

## Ví dụ: DeepSeek

```env
DATAOPS_LLM_PROVIDER=deepseek
DATAOPS_LLM_API_KEY=<DeepSeek API key>
# URL mặc định https://api.deepseek.com, model mặc định deepseek-chat
```

DeepSeek chỉ có JSON mode, không có JSON Schema. Vì vậy với provider này Platform luôn gửi
`response_format={"type":"json_object"}` và `max_tokens`, bỏ qua `DATAOPS_LLM_RESPONSE_FORMAT`
và `DATAOPS_LLM_TOKEN_LIMIT_PARAMETER`. Schema đầu ra vẫn nằm trong system prompt và kết quả
vẫn được kiểm tra như mọi provider khác.

## Biến của thiết kế provider đầu tiên

Thiết kế đầu (PR #2, #3) đặt biến riêng cho từng provider. Các biến này vẫn được đọc. Khi có giá
trị, chúng cấu hình đúng provider đó và được ưu tiên hơn biến chung:

| Biến cũ | Dùng khi | Tương đương |
|---|---|---|
| `DATAOPS_DEEPSEEK_API_KEY`, `_BASE_URL`, `_LLM_MODEL` | `DATAOPS_LLM_PROVIDER=deepseek` | `DATAOPS_LLM_API_KEY`, `_URL`, `_MODEL` |
| `DATAOPS_GEMINI_API_KEY`, `_BASE_URL`, `_LLM_MODEL` | `DATAOPS_LLM_PROVIDER=gemini` | `DATAOPS_LLM_API_KEY`, `_URL`, `_MODEL` |
| `DATAOPS_GEMINI_API_KEY`, `_BASE_URL`, `_EMBEDDING_MODEL`, `_EMBEDDING_DIMENSIONS` | `DATAOPS_EMBEDDING_PROVIDER=gemini` | `DATAOPS_EMBEDDING_API_KEY`, `_URL`, `_MODEL`, `_DIMENSIONS` |

`DATAOPS_GEMINI_BASE_URL` cũ chỉ chứa host; Platform tự thêm `/v1beta`. Cài đặt mới nên dùng biến
chung. Tên index tri thức được tính theo provider, URL, model và số chiều, nên một cài đặt từng
dùng embedding Gemini của thiết kế cũ cần nạp lại runbook và incident vào index mới.

## Vector space và chuyển provider

Không dùng vector của model A để tìm trên vector của model B, kể cả khi cùng 1024 chiều.
`ElasticsearchKnowledgeStore.from_settings` tự tạo suffix hash từ provider, URL, model và dimension:

```text
knowledge-dataops-v1-<hash>  (index)
knowledge-dataops-<hash>     (alias)
dataops-knowledge-v1-<hash>  (template)
```

Riêng Ollama `bge-m3:567m` 1024 chiều giữ tên cũ để deployment hiện tại vẫn đọc knowledge đã có.
Đổi provider/model/dimension tạo không gian mới; index cũ được giữ. Sau khi đổi, nạp lại runbook
qua `POST /api/v1/retrieval/documents` và index lại incident qua `.../index-knowledge`.
Không có migration/re-embedding tự động toàn bộ lịch sử trong thay đổi này.

RCA cache checksum bao gồm embedding identity (provider/model/dimension/endpoint) và LLM identity
(provider/model/endpoint, ngân sách output và response format). Đổi provider/endpoint không trả lại
báo cáo đã sinh bằng cấu hình cũ; API key không tham gia identity. Cloud model identity lưu dạng `provider/model`;
Ollama giữ model identity cũ. Thay đổi checksum có thể tạo một RCA version mới ở lần analyze
đầu tiên sau upgrade, sau đó idempotency tiếp tục hoạt động.

## Structured output và an toàn RCA

Adapter cloud chuyển schema sang subset chung: object đóng, mọi field có mặt, constraint chi tiết
được giữ dưới dạng mô tả và được enforce bằng `RCAOutput` sau response.
`recommended_action.parameters` là arbitrary JSON object, không thể đưa nguyên dạng này vào
strict schema OpenAI. Vì vậy chỉ ở wire format, field này được mã hóa thành chuỗi JSON object;
adapter giải mã thành dict trước validation. Không bỏ mất partition, image tag hoặc tham số rollback.
Schema gốc và contract API/PostgreSQL không bị thay đổi.

Native request dùng OpenAI `response_format.json_schema`, Gemini `responseJsonSchema`,
Anthropic `output_config.format`. Kiểm tra finish/stop reason trước khi parse; phản hồi bị cắt ngắn,
refusal hoặc malformed envelope được phân loại invalid output. Gemini thought block không đi vào
JSON cuối. Metrics token được normalize từ từng API; cloud duration đo elapsed HTTP + parse.

Transport/HTTP failure trả lỗi service unavailable đã giới hạn; body chứa key/detail upstream không
được đưa ra API. Không có RCA report được lưu nếu validation/citation/approval rule thất bại.
Thêm provider không tự sửa tình trạng incident mắc `ANALYZING` sau validation lỗi ở phiên bản cũ;
việc RCA repair/failure state là task tiếp theo.

## Docker và tương thích deployment

`compose.yaml` truyền đủ biến provider/key/model/URL vào API container và dùng
`DATAOPS_OLLAMA_URL=http://host.docker.internal:11434` khi dùng Ollama. Build/run từ source mới:

```bash
docker compose --env-file .env config --quiet
docker compose --env-file .env up -d --build api
```

Environment thay đổi có hiệu lực sau khi recreate API. Khi đổi provider từ cấu hình cũ, thay cả
provider, URL và model; URL/model Ollama explicit không tự bị ghi đè bởi mặc định cloud.
Đặt URL/model trống để dùng defaults chỉ áp dụng với source/image có tính năng này.

Template VPS có các biến mới nhưng vẫn pin image release cũ và giữ defaults Qwen/Ollama.
Muốn chạy cloud trên VPS, cần build/publish rồi đổi sang image mới và đặt URL/model cloud explicit.
Không rollout hay gọi API cloud thật trong quá trình kiểm thử thay đổi này.

## Kiểm thử

```bash
uv run pytest tests/test_ai_providers.py tests/test_retrieval.py tests/test_rca_agent.py
uv run ruff check .
uv run ruff format --check .
```

Test dùng `httpx.MockTransport` tại HTTP boundary, chạy adapter/factory/RAG/RCA thật với response
fixture: auth, base path, batch order, invalid index/dimension/numeric values, query/document,
strict schema, parameters round-trip, refusal/truncation, error redaction, config validation,
Ollama compatibility, vector-space isolation và RCA cache khi đổi embedding.
Cloud live smoke test cần key của account và model được cấp quyền; contract test chưa chứng minh
độ chính xác RCA, quota, latency hoặc billing của model thật.

## Tài liệu API chính thức đã đối chiếu

- [OpenAI embeddings](https://developers.openai.com/api/docs/guides/embeddings).
- [OpenAI structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs).
- [Gemini embeddings và task types](https://ai.google.dev/gemini-api/docs/embeddings).
- [Gemini generateContent/GenerationConfig](https://ai.google.dev/api/generate-content).
- [Voyage embedding API](https://docs.voyageai.com/reference/embeddings-api).
- [Anthropic structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs).
