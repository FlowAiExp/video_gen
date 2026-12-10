# video_gen/case · 从 ai_for_ads 迁过来的口播联调用例

5 个 case 都是 `ai_for_ads/cases/<name>` 的同一个商品、同一批图片、同一套创作要求，入参换成了 video_gen 口播链路（`anchor_lean` / lean v20261208）的契约。

| case | 商品 | 图片 | 主播 / 穿搭 / 场地 | 与默认不同的制作参数 |
|---|---|---|---|---|
| [`cushion-1`](cushion-1/case.json) | 连体椅子坐垫（含独立腰枕） | 3 商品 + 1 搭配 | Z001 / C003 / P002 | 是否加字幕=是 |
| [`cushion-2`](cushion-2/case.json) | 椅子坐垫 | 4 商品 | Z001 / C003 / P001 | 是否加字幕=是 |
| [`pants`](pants/case.json) | 长裤 | 4 商品 | Z001 / C002 / P001 | 是否加字幕=是、主播是否穿戴=是 |
| [`shoes`](shoes/case.json) | 鞋子 | 4 商品 | Z001 / C002 / **P002** | 是否加字幕=是、主播是否穿戴=是 |
| [`skirt`](skirt/case.json) | 连衣裙 | 4 商品 + 1 搭配 | Z001 / C002 / P001 | 是否加字幕=是、主播是否穿戴=是 |

「与默认不同」只列真正需要覆写的项；`production_overrides` 里另外几个键（视频用途、口播量、互动强度、字幕形式）与 `PRODUCTION_DEFAULTS` 同值，写出来是为了 5 个 case 能并排对照。

## 怎么跑

每个 case 目录里的 `run_case.py` 只是把目录交给 [`_runner.py`](_runner.py)，逻辑只有一份。

```bash
cd video_gen/case/skirt

python3 run_case.py --dry-run          # 只打印将要提交的请求体，不发任何请求
python3 run_case.py --base-url http://127.0.0.1:8108            # 上传图片 + 提交任务
python3 run_case.py --base-url http://127.0.0.1:8108 --wait     # 提交并轮询到终态
```

也可以用 `python3 case/_runner.py case/skirt --dry-run` 从 `video_gen/` 根目录跑。

**video_gen 没有 case 加载器。** 全仓搜不到读取 `case.json` 的代码，这些目录是「人工可读、可由脚本提交」的输入规格，不会被后端扫到。真正生效的是 `POST /api/v1/tasks` 的请求体，也就是 `case.json` 里的 `task` 字段。

## 适配规则：ai_for_ads `input.json` → video_gen `task`

| ai_for_ads `input.json` | video_gen 字段 | 说明 |
|---|---|---|
| `商品名称` | `task.product_name` | step0/step1 必填，不再拼进 `商品详情` |
| `商品详情` | `task.product_detail` | 原样传，不加前缀；**允许为空**（skirt / pants / shoes 原 case 就是空） |
| `创作要求` | `task.creative_requirements` | |
| `搭配要求` | `task.matching_requirements` | 有才传，只是文字要求 |
| `客户指定主播` | `task.host_id` | 空值回填 Z001（与 ai_for_ads 一致） |
| `客户指定主播基础穿搭` | `task.outfit_id` | 空值回填 C002（一致） |
| `场地名字` | `task.location_id` | **空值回填 P001，ai_for_ads 回填 P002**，见下面第 2 条 |
| `制作参数.视频时长` | `task.params.duration` | 10 / 15 可用，30 秒选项在工作台是关的 |
| `制作参数.清晰度` | `task.params.resolution` | 标准档固定 720p |
| `制作参数.画幅` | `task.params.ratio` | |
| `制作参数.语音语言` | `task.params.language` | 页面下拉的 value 是去掉国旗的「英文」，不是 `en` |
| `制作参数.主播是否穿戴` | `task.production_overrides["主播是否穿戴"]` | 页面没有这个控件，默认「自动」；要「是」必须显式写 |
| `制作参数.是否加字幕` | `task.production_overrides["是否加字幕"]` | 默认「否」，本套全部是「是」 |
| `制作参数.字幕形式/口播量/互动强度/视频用途` | 同名 `production_overrides` | 与默认同值，写上便于对照 |
| `制作参数.是否生成音频` / `主播是否出镜` | — | **不要传**，链路固定为「是」（`FIXED_PRODUCTION_FIELDS`） |
| `制作参数` 其余项 | — | 与 `PRODUCTION_DEFAULTS` 完全一致，不用传 |
| `是否人脸遮盖` | `task.face_mask` | 全部是「否」 |
| `主播 skill` / `场地 skill` / `编剧 skill` / `导演 skill` | — | **不要传**，`skill_loader.py` 固定注入 |
| `images/*.jpg` | `task.image_asset_ids` | 先上传，按 `image_files` 顺序填 `asset_id` |
| — | `task.mode = "avatar"` | 必需，映射到 `anchor_lean` + 「口播带货」 |
| — | `task.engine_tier = "high"` | 走默认模型绑定：step0/3 用 flash，step1/2/4/5 用 pro |
| — | `task.batch_hooks = 1` | 单条生成，不做 3 开头裂变 |

## 六个容易踩的差异

1. **搭配图不再是一个单独的池。** ai_for_ads 有 `matching_images` / `matching/` 机制，但这 5 个 case 都没用它——`搭配图1.jpg` 就写在 `case.json` 的 `images` 里。video_gen 的图片池是扁平的 `image_asset_ids`，角色由 step1 大模型看图判断（`商品参考图` / `搭配参考` / `其他`）。所以照原顺序全部上传即可，**文件名保留「搭配图1.jpg」**，step0 会把它作为 `原始图片编号与文件名` 交给模型，认图更容易。资产库分类用 `upload.categories` 把搭配图标成 `matching`，只是给人看的，不影响链路。
2. **空场地的回填值不同。** `ai_for_ads/scripts/production.py` 里空场地回填 **P002**，video_gen 的 `create_task` 回填 **P001**。`shoes` 原 case 三项身份全空，这里显式写 `P002` 才能复现原行为，不能留空。`case/README.md` 的表格和 `case.json` 的 `adaptation` 都标了这一点。
3. **video_gen 没有「不指定主播」这种语义。** 空字符串在 `create_task` 里会被 `body.host_id or "Z001"` 兜住，等价于「选了 Z001」，不是「让模型自己认」。`shoes` 原 case 留空，这里写死同一套回填值。
4. **「主播是否穿戴」最容易漏。** 工作台不发这个字段，`normalize_v2_production` 就用默认「自动」。skirt / pants / shoes 要「是」——漏了不会报错，只是成片里主播不穿商品。`case/check_derived.py` 会把这一项与 `derived_production` 对齐核对。
5. **商品详情可以为空。** `create_task` 不拒收空 `product_detail`，step0/step1 只能靠图片和创作要求推商品事实。`run_case.py` 会打一行提示，但不会中止。
6. **ai_for_ads 的 `--product-index` 没有了。** 主参考由 step2 的 `本片设定.主参考图片序号` 决定，不再由调用方指定。

## 提交前后各自核对什么

```bash
# 提交前，离线：derived_production 与后端归一化逻辑是否一致、图片是否齐全、占位符顺序是否对上
python3 case/check_derived.py

# 提交前，离线：只看某个 case 会发什么
cd case/shoes && python3 run_case.py --dry-run
```

`run_case.py` 在真正上传前会打一次 `GET /api/v1/config/live`，下面这些不符就直接退出、不上传、不消耗模型调用：

- `engine_tier` 是否在可用档位里
- `duration` / `resolution` / `ratio` 是否在页面 `on` 的可选项里
- `language` 是否能被页面下拉选出来
- `production_overrides` 有没有未知键（**后端对未知键和写错的枚举值都是静默回落，不报错**）

跑完看什么，见 [`cushion-2/README.md`](cushion-2/README.md) 的「跑完该看什么」——那份表对所有口播 case 都一样。
