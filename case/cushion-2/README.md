# cushion-2 · 口播带货联调用例

从 `ai_for_ads/cases/cushion-2` 迁过来的同一个商品与同一套创作要求，但**入参格式换成了 video_gen 的口播链路契约**。

本目录是最早的一份，其余四个 case（`cushion-1` / `pants` / `shoes` / `skirt`）照它的格式补齐，通用字段映射与适配规则统一写在 [`../README.md`](../README.md)。

## 先说三件容易误会的事

1. **video_gen 没有 case 加载器。** 全仓库搜不到 `case.json` / `input.json` 的读取代码。这个目录是一份**人工可读、可由脚本提交**的输入规格，不是被后端扫到的配置。
2. **`input.json` 在 video_gen 里不存在。** ai_for_ads 的 `input.json` 是它 CLI 的 run 输入（`run_pipeline.py init --case`），video_gen 的入口是 `POST /api/v1/tasks`，body 结构由 `TaskCreate`（`backend/app/api/v1/tasks.py:58`）定义，落库后变成 `tasks.input_snapshot`（JSONB）。
3. **图片必须先上传拿 `asset_id`。** 页面是先把图丢给 `POST /api/v1/uploads`，拿到 `asset_id` 再提交任务；`case.json` 里用 `{{upload:...}}` 占位标出这一步，不能直接当请求体发。

## 目录

```
case/cushion-2/
├── case.json       # 提交规格：upload 协议 + image_files + task(=POST /api/v1/tasks 的 body)
├── run_case.py     # 把本目录交给 ../_runner.py（上传、预检、提交；默认只提交，--wait 才轮询）
├── README.md
└── images/
    ├── 商品图1.jpg  1254×1254
    ├── 商品图2.jpg  1700×1700
    ├── 商品图3.jpg  1700×1700
    └── 商品图4.jpg  1700×1700
```

## 图片进系统前后

上传时对图片做一次规范化，且只做一次：去掉 EXIF/ICC 和尾部垃圾字节，**不改分辨率**。干净的图原样入库（`meta.image_normalized` 不出现）；脏图转成清洁 JPEG，文件名后缀同步改掉。因此资产库里存的就是最终送给视频模型的字节，同一张脏图重复上传会命中同一个 `asset_id`。

`>19MB` 的图片在上传接口就被拒绝，因为后续不再重编码兜底。

## 字段映射：ai_for_ads input.json → video_gen

| ai_for_ads `input.json` | video_gen 字段 | 说明 |
|---|---|---|
| `商品名称` | `task.product_name` | v20261208 step0/step1 的**必填入参**，不再拼进 `商品详情` |
| `商品详情` | `task.product_detail` | 原样传，不加 `商品名称：` 前缀 |
| `创作要求` | `task.creative_requirements` | |
| `搭配要求` | `task.matching_requirements` | v2 混合图池下，搭配物由 step1 从图里自己认，这一项只是文字要求 |
| `客户指定主播` = Z001 | `task.host_id` | |
| `客户指定主播基础穿搭` = C003 | `task.outfit_id` | |
| `场地名字` = P001 | `task.location_id` | |
| `制作参数.视频时长` = 15 | `task.params.duration` | 页面当前只放行 10 / 15（30 秒选项是关的），本单 15 有效 |
| `制作参数.清晰度` = 720p | `task.params.resolution` | |
| `制作参数.画幅` = 9:16 | `task.params.ratio` | |
| `制作参数.语音语言` = 英文 | `task.params.language` | 页面下拉的 value 就是「英文」，不是 `en` |
| `制作参数.是否加字幕` = 是 | `task.production_overrides["是否加字幕"]` | 唯一与默认值不同的项（默认「否」） |
| `制作参数.字幕形式` = 简短卖点 | `task.production_overrides["字幕形式"]` | 与默认同值，写上便于对照 |
| `制作参数.口播量` = 高密度 | `task.production_overrides["口播量"]` | 与默认同值 |
| `制作参数.互动强度` = 剧烈 | `task.production_overrides["互动强度"]` | 与默认同值 |
| `制作参数.视频用途` | `task.production_overrides["视频用途"]` | 与默认同值 |
| `制作参数.是否生成音频` / `主播是否出镜` | — | **不要传**，链路固定为「是」 |
| `制作参数` 其余 18 项 | — | 与 `PRODUCTION_DEFAULTS` 完全一致，不需要传 |
| `是否人脸遮盖` = 否 | `task.face_mask = false` | |
| `主播 skill` / `场地 skill` / `编剧 skill` / `导演 skill` | — | **不要传**，video_gen 内置固定注入（`skill_loader.py`） |
| `images/*.jpg` | `task.image_asset_ids` | 先上传，按 `image_files` 顺序填 `asset_id` || — | `task.mode = "avatar"` | 必需，映射到 `anchor_lean` + 「口播带货」 |
| — | `task.engine_tier = "high"` | 走默认模型绑定：step0/3 用 flash，step1/2/4/5 用 pro |
| — | `task.batch_hooks = 1` | 单条生成，不做 3 开头裂变 |

`case.json` 里的 `derived_production` 是记录，不是提交字段：它由 `params + production_overrides` 经 `normalize_v2_production` 推出来，已逐项核对与 ai_for_ads 的 `制作参数` 无差异（31 项）。

## 本地跑

前提：`docker compose up -d --build` 已起好，API 在 `127.0.0.1:8108`（若已配宿主机 nginx，换成 `http://<host>:3008` 等价）。

```bash
cd video_gen/case/cushion-2

# 只看将要提交什么，不真发
python3 run_case.py --dry-run

# 上传 4 张图并提交任务，打印 task_id
python3 run_case.py --base-url http://127.0.0.1:8108

# 提交并轮询到终态
python3 run_case.py --base-url http://127.0.0.1:8108 --wait
```

脚本只用标准库（`urllib`），不需要装 `httpx`/`requests`。提交后会打印 `task_id`，轮询走 `GET /api/v1/tasks/{id}`，终态时把 7 个步骤的状态和 `validation_report.warnings` 一起打出来。

提交前会先打一次 `GET /api/v1/config/live` 自检，任何一项不符就直接退出、不上传、不消耗模型调用：

- `engine_tier` 是否在可用档位里
- `duration` / `resolution` / `ratio` 是否在页面 `on` 的可选项里
- `language` 是否是页面下拉能选出的值（页面 value 是去掉国旗后的「英文」，不是 `en`）
- `production_overrides` 有没有未知键（**后端 `normalize_v2_production` 对未知键是静默忽略的，写错不会报错**）

> 顺带一个已知行为：`production_overrides` 里如果枚举值写错（比如「是否加字幕」写成「是/否」以外的值），`normalize_v2_production` 同样是静默回落到默认值，不产生 warning。这个洞目前没堵，case 里请逐字对照 `derived_production`。

## 跑完该看什么

| 位置 | 看什么 | 期望 |
|---|---|---|
| `step0` input_contract | `商品名称`、`原始图片编号与文件名` | 与 `task.product_name` 一字不差；4 条编号对应上传顺序 |
| `step0` output_contract | 有没有 `matching_images` | 不应该有；有就说明模型没按新 PE 走 |
| `step1` output_contract | `图片角色.商品参考图` / `搭配参考` / `其他` | 4 张图都要被分类，不能漏 |
| `step2` output_contract | `本片设定.主参考图片序号` | 必填，且要在 `商品参考图` 里 |
| `step3` input_contract | `稿件文本` 是字符串、带 `图片角色` | |
| `step_final` input_contract | `商品主参考序号` / `商品补充参考序号` / `搭配参考序号` / `其他参考序号` | 四类之和应等于 4 张图（每张至少落一类） |
| `step_final` output_contract | `最终提示词全文` 指向的 .txt | 逐张 `@图片N` 有角色说明；`@图片N` 编号与上传顺序对得上；没有 `Z001/C003/P001` 泄漏 |
| `step4` 导演稿 | `- 台词：` 行里的「字幕：」 | `是否加字幕=是` 时字幕内容写在 `其他声画` 里，随导演稿进视频提示词；链路没有后期烧录 |

## 与 ai_for_ads 的差异（这单会体现出来）

- **不再有 `--product-index`。** 主参考由 step2 的 `主参考图片序号` 决定，不再由调用方指定。
- **4 张图全发。** 不再按「主色 + 附加结构图」裁剪，也不再受 9 图上限约束（本单共 6 图：4 商品 + 主播 + 场地）。
- **`搭配要求` 只是文字。** 「椅子就用商品图里的椅子」这句话要靠 step1 把含椅子的那张图判成 `商品主体` 或 `搭配参考`，链路不再读 `matching/` 目录。
- **step5 会被跳过。** 首次生产没有重做反馈，`step5` 直接 `skipped`，`step_final` 读 step4 的导演稿。
