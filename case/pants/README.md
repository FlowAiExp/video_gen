# pants · 长裤口播联调用例

来自 `ai_for_ads/cases/pants`，同一个商品、同一批图片、同一套创作要求，入参换成了 video_gen 口播链路的契约。通用的字段映射和适配规则见 [`../README.md`](../README.md)。

## 图片顺序（上传顺序 = 编号 1..N）

| 编号 | 文件 | 资产库分类 | 在这单里的角色 |
|---|---|---|---|
| 1 | `images/商品图1.jpg` | product | 长裤 |
| 2 | `images/商品图2.jpg` | product | |
| 3 | `images/商品图3.jpg` | product | |
| 4 | `images/商品图4.jpg` | product | |

## 身份与参数

- 主播 `Z001` / 穿搭 `C002` / 场地 `P001`（室内美式客厅）
- 15 秒 · 720p · 9:16 · 英文 · 标准档 `high` · `batch_hooks=1`
- 与默认不同的两项：`是否加字幕=是`、`主播是否穿戴=是`
- 原 case 没有搭配要求，所以 `task` 里没有 `matching_requirements`

## 这单要盯什么

1. **`商品详情` 是空的。** ai_for_ads 原 case 就没写，这里保持为空；step1 只能靠 4 张图推款型、面料、结构。
2. **`主播是否穿戴=是` 必须生效。** 工作台不发这个字段，忘写就回落成「自动」，成片里主播可能不穿这条裤子。
3. **颜色由 step2 自己定。** 创作要求只写「展示修身效果、好的材质质感」，没指定颜色；4 张图若是不同颜色，`本片设定.主参考图片序号` 决定本片用哪一条，`step_final` 的补充参考序号再带上其余图。

## 跑

```bash
cd video_gen/case/pants
python3 run_case.py --dry-run
python3 run_case.py --base-url http://127.0.0.1:8108 --wait
```
