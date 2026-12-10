"""Official Lean v20261208 Prompt Engineering loader, production parameter normalizer, and step_final prompt builder.

Loads verbatim PE Markdown files from `prompts/anchor/lean/v20261208/` (kept byte-identical to
`ai_for_ads/prompts/anchor/lean/v20261208/` at its current HEAD), normalizes full `anchor-four-v1`
production settings (4 locked fields + 2 fixed fields + 25 defaults), and builds the
`step_final` Seedance prompt from the four image-pool roles step2 defines.
"""
from __future__ import annotations

import json
import re
from copy import deepcopy
from pathlib import Path
from typing import Any

from app.core.config import get_settings

LEAN_PROMPT_SET = "anchor/lean/v20261208"

PE_FILES: dict[str, str] = {
    "step0": "step0_客户资料整理.md",
    "step1": "step1_商品理解.md",
    "step2": "step2_编剧.md",
    "step3": "step3_编剧快修.md",
    "step4": "step4_导演.md",
    "step5": "step5_导演快修.md",
}

DEFAULT_CLOSING = "请严格遵循系统指令，直接输出本阶段要求的 JSON 对象。"
STEP3_CLOSING = "请按审修指令审核并直接输出修订后的完整合法 JSON 稿件，不要附改动说明、替换列表或 Markdown 代码围栏。"
STEP4_CLOSING = (
    "请严格遵循系统指令第五节「输出要求」，**只输出**包含以下两个键的合法 JSON 对象"
    "（不要附加分析、Markdown 围栏或多余字段）：\n"
    '1. `"详细分镜剧本"`：完整 Markdown 字符串（含 `### 全片设定` 及所有 `### 镜头01｜...` 段落，每镜恰好 `- 画面：`、`- 台词：`、`- 拍摄：` 三项）。\n'
    '2. `"创作资产补充建议"`：数组（沿用编剧稿，无补充建议时输出 `[]`）。'
)
STEP5_CLOSING = (
    "请严格遵循系统指令第五节「输出」，**只输出**包含 `详细分镜剧本` 和 `重做反馈落实情况` 两个键的合法 JSON 对象；"
    "前者是完整自足的 Markdown 字符串，后者按反馈逐条写处理结果，不要附加 Markdown 代码围栏或额外说明。"
)

# ==============================================================================
# Full Normalized Production Settings (`anchor-four-v1`, aligned with ai_for_ads/scripts/production.py)
# ==============================================================================
LOCKED_PRODUCTION_FIELDS = ("视频时长", "清晰度", "画幅", "语音语言")
FIXED_PRODUCTION_FIELDS = {"是否生成音频": "是", "主播是否出镜": "是"}

PRODUCTION_DEFAULTS: dict[str, Any] = {
    "视频用途": "TikTok商品广告",
    "出镜范围": "自动",
    "主播是否穿戴": "自动",
    "主播是否口播": "是",
    "画风": "真人感",
    "全片听感": "现场听感",
    "声画方式": "自动",
    "口播量": "高密度",
    "口播文本": "",
    "台词逐字锁定": "否",
    "声音模式": "正常",
    "整体光影氛围": "阳光明媚、明亮通透",
    "剪辑方式": "多镜自主",
    "互动强度": "剧烈",
    "是否加字幕": "否",
    "字幕形式": "简短卖点",
    "字幕语言": "自动",
    "是否加音乐": "否",
    "是否加环境底声": "否",
    "是否加动作音": "否",
    "是否加独立笑声": "否",
    "说明语言": "中文",
    "商品展示版本": [],
    "行动引导": "自动",
    "拍摄与声音限制": [],
}

PRODUCTION_ENUMS: dict[str, set[str]] = {
    "视频用途": {"TikTok商品广告", "商品详情页宣传"},
    "主播是否穿戴": {"是", "否", "自动"},
    "主播是否口播": {"是", "否"},
    "全片听感": {"现场听感", "广告片听感"},
    "出镜范围": {"自动", "露脸", "半身", "全身", "仅手部", "局部身体"},
    "声画方式": {"自动", "出镜同步", "同主播画外"},
    "口播量": {"高密度", "适中", "少量"},
    "台词逐字锁定": {"是", "否"},
    "声音模式": {"正常", "无语音", "全静音"},
    "剪辑方式": {"多镜自主", "一镜到底", "指定形式"},
    "互动强度": {"剧烈", "适中", "轻柔", "无接触"},
    "字幕形式": {"简短卖点", "逐字口播", "指定形式"},
    "行动引导": {"自动", "不加", "指定内容"},
    "是否加字幕": {"是", "否"},
    "是否加音乐": {"是", "否"},
    "是否加环境底声": {"是", "否"},
    "是否加动作音": {"是", "否"},
    "是否加独立笑声": {"是", "否"},
}

_INTERNAL_CODE_RE = re.compile(r"(?<![A-Za-z0-9-])[CZP]\d{3}(?![0-9-])")


def lean_prompt_dir() -> Path:
    return get_settings().root_path / "prompts" / LEAN_PROMPT_SET


def load_lean_pe(stage: str) -> str:
    """Load the exact verbatim v20261208 PE Markdown prompt for a Lean stage (step0..step5)."""
    filename = PE_FILES.get(stage)
    if not filename:
        raise ValueError(f"Unsupported Lean PE stage: {stage}")
    path = lean_prompt_dir() / filename
    if not path.is_file():
        raise FileNotFoundError(f"Missing v20261208 PE prompt file: {path}")
    return path.read_text(encoding="utf-8").strip()


def load_lean_chain_meta() -> dict[str, Any]:
    path = lean_prompt_dir() / "chain.json"
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"mode": "anchor", "stages": ["step0", "step1", "step2", "step4"], "review": ["step2"], "spec": "v2", "redo": "step5"}


def normalize_v2_production(
    params: dict[str, Any] | None,
    overrides: dict[str, Any] | None = None,
    *,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    """Normalize task params into the full `制作参数` package (anchor-four-v1).

    `overrides` comes from the workbench form. Anything it sends that cannot be used is
    appended to `warnings` instead of being dropped silently — a typo in a Chinese enum
    value used to fall back to the default with no trace at all.
    """
    p = params or {}
    duration = int(p.get("duration") or p.get("视频时长") or 15)
    resolution = str(p.get("resolution") or p.get("清晰度") or "720p").strip().lower()
    ratio = str(p.get("ratio") or p.get("画幅") or "9:16").strip()
    language = str(p.get("language") or p.get("语音语言") or "英文").strip() or "英文"

    rejected: list[str] = []

    def _reject(reason: str) -> None:
        rejected.append(reason)
        if warnings is not None:
            warnings.append(reason)

    result = deepcopy(PRODUCTION_DEFAULTS)
    result.update(FIXED_PRODUCTION_FIELDS)
    result["视频时长"] = duration
    result["清晰度"] = resolution
    result["画幅"] = ratio
    result["语音语言"] = language

    # `params` carries the four locked video settings; only `overrides` is user free-form.
    for src, report in ((p, False), (overrides or {}, True)):
        if not isinstance(src, dict):
            if report:
                _reject("production_overrides 不是对象，已忽略")
            continue
        for k, v in src.items():
            if k not in PRODUCTION_DEFAULTS:
                if report:
                    _reject(f"production_overrides 含未知字段「{k}」，已忽略")
                continue
            default = PRODUCTION_DEFAULTS[k]
            if isinstance(default, list):
                if isinstance(v, list) and all(isinstance(x, str) and x.strip() for x in v):
                    result[k] = [x.strip() for x in v]
                elif report:
                    _reject(f"production_overrides「{k}」需为非空字符串数组，已忽略")
            elif isinstance(v, str) and (k == "口播文本" or v.strip()):
                if k not in PRODUCTION_ENUMS or v in PRODUCTION_ENUMS[k]:
                    result[k] = v
                elif report:
                    _reject(f"production_overrides「{k}={v}」不在允许枚举内，已忽略")
            elif report:
                _reject(f"production_overrides「{k}」需为非空文本，已忽略")

    # Re-assert fixed/locked fields
    result.update(FIXED_PRODUCTION_FIELDS)
    result["视频时长"] = duration
    result["清晰度"] = resolution
    result["画幅"] = ratio
    result["语音语言"] = language
    return result


def apply_production_adjustments(
    base_production: dict[str, Any], changes: Any
) -> tuple[dict[str, Any], list[str]]:
    """Apply step2's permitted non-locked `制作参数调整` and return (effective, warnings)."""
    effective = deepcopy(base_production)
    warnings: list[str] = []
    if not changes:
        return effective, warnings
    if not isinstance(changes, dict):
        warnings.append("step2 制作参数调整不是对象，已忽略")
        return effective, warnings

    protected = set(LOCKED_PRODUCTION_FIELDS) | set(FIXED_PRODUCTION_FIELDS)
    for key, val in changes.items():
        if key in protected:
            warnings.append(f"制作参数调整试图修改锁定/固定项「{key}」，已拒绝并保持原值")
            continue
        if key not in PRODUCTION_DEFAULTS:
            warnings.append(f"制作参数调整包含未知字段「{key}」，已忽略")
            continue
        default = PRODUCTION_DEFAULTS[key]
        if isinstance(default, list):
            if not isinstance(val, list) or any(not isinstance(x, str) or not x.strip() for x in val):
                warnings.append(f"制作参数调整「{key}」需为非空字符串数组，已忽略")
                continue
            effective[key] = [x.strip() for x in val]
        else:
            if not isinstance(val, str) or (key != "口播文本" and not val.strip()):
                warnings.append(f"制作参数调整「{key}」需为非空文本，已忽略")
                continue
            if key in PRODUCTION_ENUMS and val not in PRODUCTION_ENUMS[key]:
                warnings.append(f"制作参数调整「{key}={val}」不在允许枚举内，已忽略")
                continue
            effective[key] = val

    # Sound consistency guard
    if effective.get("主播是否口播") == "是" and effective.get("声音模式") in {"无语音", "全静音"}:
        effective["声音模式"] = "正常"
        warnings.append("制作参数调整导致口播与声音模式冲突，已恢复声音模式=正常")
    return effective, warnings


def unescape_text(text: str) -> str:
    raw = str(text or "")
    if "\\n" in raw and "\n" not in raw:
        raw = raw.replace("\\n", "\n")
    return raw


EMPTY_BRACKET_RE = re.compile(r"[（(][\s、，,；;·/|]*[)）]")


_INTERNAL_NOTE_RE = re.compile(r"\s*受限：[^。]*。?")


def strip_internal_codes(text: str) -> str:
    cleaned = _INTERNAL_NOTE_RE.sub("", unescape_text(text))
    # "鹿鹿（Z001）" would otherwise leave "鹿鹿（）" behind once the code is removed.
    cleaned = EMPTY_BRACKET_RE.sub("", cleaned)
    # Tidy the gaps the removal leaves behind, matching ai_for_ads `public_reference_text`.
    cleaned = re.sub(r"(?<=[\u4e00-\u9fff])[ \t]+(?=[：，。；、！？）])", "", cleaned)
    cleaned = re.sub(r"(?<=[\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])", "", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _marks(rows: list[dict[str, Any]]) -> str:
    return "、".join(f"@图片{row['number']}" for row in sorted(rows, key=lambda r: r["number"]))


def _pool_lines(references: list[dict[str, Any]]) -> list[str]:
    """Match ai_for_ads: one line per product view, with no repeated operation script."""
    pool = [r for r in references if r["role"] == "pool"]
    lines = []
    for row in pool:
        roles = set(row.get("roles") or [])
        if not roles & {"primary", "supplement", "matching"}:
            continue
        notes = []
        if roles & {"primary", "supplement"}:
            notes.append("商品主参考" if "primary" in roles else "商品补充参考")
            description = str(row.get("product_note") or row.get("usage") or "").strip().rstrip("。； ")
            if description:
                notes.append(description)
        if "matching" in roles:
            subject = str(row.get("note") or "指定搭配物")
            if "参考对象：" in subject:
                subject = subject.split("参考对象：", 1)[1]
            subject = re.sub(r"（[^）]*）", "", subject.split("。")[0]).strip(" ，、")
            notes.append("图里的" + (subject or "指定搭配物") + "是本片搭配物")
        lines.append(f"- @图片{row['number']} ：{'；'.join(notes)}。")
    others = [r for r in pool if "other" in (r.get("roles") or [])]
    if others:
        lines.append(f"- {_marks(others)} ：环境参考，不作为商品或搭配依据。")
    return lines


def build_step_final_prompt(
    *,
    director_script: str,
    references: list[dict[str, Any]],
) -> str:
    """
    Assemble the final Seedance prompt per lean/v20261208 step2's documented grouping.

    `references` carries one entry per uploaded medium, numbered in request order:
    - {"number": N, "role": "host" | "room" | "voice", ...}
    - {"number": N, "role": "pool", "index": pool_index,
       "roles": ["primary"|"supplement"|"matching"|"other"], "note", "product_note", "usage"}

    Every pool image ships exactly once; its line states the role step1/step2 gave it.
    """
    hosts = [r for r in references if r["role"] == "host"]
    rooms = [r for r in references if r["role"] == "room"]
    voices = [r for r in references if r["role"] == "voice"]

    # Emitted in @图片N order: pool first (its index is the upload index), then host, room.
    lines: list[str] = _pool_lines(references)
    if hosts:
        lines.append(
            f"- {_marks(hosts)} ：主播身份与基础造型参考；"
            "只参考身份、脸型、肤色、发型与体态，服装和表演按导演稿执行。"
        )
    if rooms:
        lines.append(
            f"- {_marks(rooms)} ：拍摄场地参考；只参考结构、材质、自然光，不带入图中没有的人物或道具。"
        )
    if voices:
        lines.append(f"- @音频{voices[0]['number']} ：主播音色参考；只参考音色、吐字，表演按导演稿执行。")

    clean_director = re.sub(r"\n{2,}", "\n", strip_internal_codes(director_script))
    ref_block = "\n".join(lines)
    tpl_path = get_settings().root_path / "prompts" / "common" / "step_final_视频生成.md"
    if tpl_path.is_file():
        tpl = tpl_path.read_text(encoding="utf-8").strip()
        ref_section = tpl.replace("{参考素材清单}", ref_block)
    else:
        ref_section = f"# 本次参考素材\n\n{ref_block}"
    return f"{clean_director}\n\n{ref_section}\n"
