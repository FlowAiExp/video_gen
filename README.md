# FlowAI Enterprise Cross-Border E-Commerce Video Generation Platform (`video_gen`)

企业级跨境电商 AI 广告视频生产工作台与运营管理中台。

## 核心架构与能力

- **工作台 (`/`)**：支持「🛋️ 沙发爆款视频复刻（6步成品+定制引擎，默认上线，内置 4 套 TikTok 爆款骨架、5 大区域人文库、客厅锁形融图与 3 开头批量裂变）」「🎙️ 口播带货（Lean v2 主链路，纯 Python 无 DSH）」及「🖼️ 场景运镜广告（AI 商业场景融图 → 分镜配音 → Remotion 4 运镜与卖点卡/CTA 合成，无 AI 生视频，零商品变形）」。
- **管理后台 (`/admin`)**：
  - **4.1 基础模型与工具配置**：统一管理文本/多模态 LLM（`gemini-3.1-pro-preview` / `gemini-3.8-flash`，¥0.06/次）、AI 生图（`gpt-image-2.6` / `gemini-3.1-flash-image`，¥0.15/张）、AI 生视频（影跃 AI `yy-v-z02g` / `yy-v-n93c`，¥3.50/次 + 免登录影跃模型广场自动同步；好猫中转 `seedance-2.0-fast` / `seedance-2.5`，可按模型逐个导入）、阿里云 TTS（`cosyvoice-v3-flash`）、本地工具（`rembg` / `Pillow` / `Remotion` / `FFmpeg`），支持中转代理 Base URL、Fernet 加密 API Key、单价与连通性测试。
  - **4.2 链路步骤模型/工具编排**：按流水线与步骤动态绑定主模型、降级模型、辅助工具与 Celery 队列，实时生效无需重启。
  - **模块开关 / 角色权限 / 资产库 / 审计日志**：后台配置实时同步至工作台。
- **PostgreSQL 16 标准化任务步骤契约账本**：
  - 全局 `task_id` 串联所有步骤，`task_steps` 使用原生 `JSONB` + GIN 索引持久化 `input_contract`、`output_contract`、`validation_report`、费用与耗时。
  - **步骤解耦续跑 (2.1)**：任意步骤仅读取数据库上游契约即可独立执行，重试与改版自动复用上游成功契约（零重复计费）。
  - **AI 契约质量诊断与定向重改 (2.2)**：对视频不满意时，AI 自动读取全部步骤契约定位根因步骤并生成修改方案，支持从根因步骤起生成 `v2/v3` 新版本。
- **异步队列底座**：PostgreSQL 16 + Redis 7 + Celery 5 四队列隔离（`llm_queue` / `image_queue` / `video_queue` / `render_queue`）+ Celery Beat 定时同步影跃模型广场与卡死任务自愈。

## 快速部署

```bash
cp .env.example .env
# 编辑 .env 填入生产密钥（中转代理 Key、影跃 Key、DashScope Key、TOS 凭证）
docker compose up -d --build
```

配置宿主机 Nginx 将 `3008` 端口反向代理至 `http://127.0.0.1:8108`（参考 `deploy/nginx-video-gen.conf`）。

## 视频供应商与「指定模型运行」

生视频走统一工厂 `app/providers/video_factory.py`：流水线只认数据库里的工具行（`model_tools`），由 `provider` 字段决定用哪个客户端，因此切换供应商/模型不需要改代码。

| provider | 客户端 | 上传接口 | 说明 |
| --- | --- | --- | --- |
| `yingyue` | `YingyueVideoClient` | `POST /v1/videos`（`{prompt, images[], audios[]}`） | 影跃 AI，模型广场可自动同步 |
| `haomao` | `HaomaoVideoClient` | `POST /api/v3/contents/generations/tasks`（Volc `content[]`） | 好猫中转，模型名即工具编码 |

指定模型有三条路径，都落到同一个 `video_model_id`：

1. **工作台下拉**：`GET /api/v1/config/live` 的 `available_video_models` 同时返回影跃目录与 `provider=haomao` 的工具行，前端选择后写入任务快照的 `video_model_id`。
2. **定向重改**：`POST /api/v1/tasks/{id}/redo` 传 `video_model_id`，只重跑视频步骤（上游契约复用，不重复计费）。
3. **后台绑定**：管理后台 4.2 把 `step_final` 主模型改成好猫工具，之后所有任务默认走它。

好猫模型的接入步骤：

```bash
# 1. .env 填入密钥并重启
HAOMAO_BASE_URL=https://haomao.pro
HAOMAO_API_KEY=sk-...

# 2. 首次启动会播种 seedance-2.0-fast / seedance-2.5 两个工具行；
#    也可在后台 4.1 用 GET /admin/haomao-catalog 拉取实时模型列表，
#    再用 POST /admin/haomao-catalog/import {"models":["seedance-2.5-flash"]} 导入
```

好猫按秒计费，工具行的 `billing_mode` 默认 `per_call` 且单价 0；要准确核算成本，请在 4.1 把它改成 `per_second` 并填写每秒单价。

### 档位 × 供应商的模型/清晰度默认值

同一档位在不同供应商上可以指向不同模型，配置写在 `platform_configs["engines"]` 每行的 `providers` 里（代码持有，启动时同步）：

| 档位 | 影跃（默认） | 好猫 |
| --- | --- | --- |
| 高质标准版 `high` | `yy-v-z02g` · 720p/1080p | `seedance-2.5-flash` · 720p |
| 极速测款版 `fast` | `yy-v-z02g` · 720p | `seedance-2.0` · 480p |

任务创建时按「请求显式指定 → 所选模型所属供应商 → 4.2 绑定的视频步骤 → 档位默认供应商」判定 provider，再把模型、清晰度、模型族写进任务快照，之后改配置不影响在途任务。工作台固定提交 720p，极速档走好猫时会自动落到 480p，并在快照里留下 `resolution_adjusted_from: "720p"`；真正越界（如极速档 + 好猫 + 1080p）仍然直接 400 拒绝。
