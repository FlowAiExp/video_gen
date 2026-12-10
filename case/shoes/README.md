# shoes · 鞋子口播联调用例

来自 `ai_for_ads/cases/shoes`，同一个商品、同一批图片、同一套创作要求，入参换成了 video_gen 口播链路的契约。通用的字段映射和适配规则见 [`../README.md`](../README.md)。

## 图片顺序（上传顺序 = 编号 1..N）

| 编号 | 文件 | 资产库分类 | 在这单里的角色 |
|---|---|---|---|
| 1 | `images/商品图1.jpg` | product | 鞋子 |
| 2 | `images/商品图2.jpg` | product | |
| 3 | `images/商品图3.jpg` | product | |
| 4 | `images/商品图4.jpg` | product | |

## 身份与参数

- 主播 `Z001` / 穿搭 `C002` / 场地 `P002`（湖边木栈桥，户外）
- 15 秒 · 720p · 9:16 · 英文 · 标准档 `high` · `batch_hooks=1`
- 与默认不同的两项：`是否加字幕=是`、`主播是否穿戴=是`
- 原 case 没有搭配要求，所以 `task` 里没有 `matching_requirements`

## 这单唯一要特别小心的地方：身份三项

原 case 的 `客户指定主播` / `客户指定主播基础穿搭` / `场地名字` **全是空字符串**。ai_for_ads 的空值回填是 `Z001` / `C002` / **`P002`**（`scripts/production.py` 的 `selection_of`）；video_gen 的空值回填是 `Z001` / `C002` / **`P001`**。

所以这里把三项**显式写死**成 `Z001` / `C002` / `P002`，不能留空——留空不会报错，只会悄悄换成室内客厅。`case.json` 的 `adaptation` 记了这一条。

另外，video_gen 没有「不指定主播」这种语义：空字符串会被 `body.host_id or "Z001"` 兜住，等价于「选了 Z001」，不是让模型自己认。

## 这单要盯什么

1. **「展示多种颜色」要靠多图。** 创作要求只有这五个字，4 张图应该是不同配色；`step_final` 的 `商品补充参考序号` 要把它们都带上，否则模型讲不出「多种颜色」。
2. **`商品详情` 是空的。** 原 case 就没写，step1 只能靠图推鞋型、材质、鞋底结构。
3. **`主播是否穿戴=是` 必须生效。** 忘写会回落成「自动」，主播可能不穿这双鞋。

## 跑

```bash
cd video_gen/case/shoes
python3 run_case.py --dry-run
python3 run_case.py --base-url http://127.0.0.1:8108 --wait
```
